from __future__ import annotations

import logging
import subprocess
import time
from pathlib import Path

import psutil

from power_opt.platform import (
    BatteryInfo,
    CpuInfo,
    DisplayInfo,
    GpuInfo,
    PlatformInterface,
)
from power_opt.types import CpuGovernor, Platform, SystemSnapshot

logger = logging.getLogger(__name__)

# the first one the driver offers is used; intel_pstate only has powersave and performance
GOVERNORS = {
    CpuGovernor.POWERSAVE: ("powersave", "conservative", "schedutil"),
    CpuGovernor.BALANCED: ("schedutil", "ondemand", "powersave"),
    CpuGovernor.PERFORMANCE: ("performance",),
}
# cpufreq files a snapshot restores, in an order the kernel accepts
CPU_FILES = (
    "scaling_governor",
    "scaling_max_freq",
    "scaling_min_freq",
    "energy_performance_preference",
)


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _read_int(path: Path) -> int | None:
    value = _read(path)
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


class LinuxPlatform(PlatformInterface):
    def __init__(self, sys_root: str | Path = "/sys"):
        super().__init__()
        sys_path = Path(sys_root)
        self._cpu_path = sys_path / "devices/system/cpu"
        self._thermal_path = sys_path / "class/thermal"
        self._power_supply_path = sys_path / "class/power_supply"
        self._powercap_path = sys_path / "class/powercap"
        self._drm_path = sys_path / "class/drm"
        self._backlight_path = next(iter(sorted((sys_path / "class/backlight").glob("*"))), None)
        self._last_energy: tuple[float, int] | None = None
        self._stopped_services: list[str] = []

    @property
    def platform(self) -> Platform:
        return Platform.LINUX

    def _policies(self) -> list[Path]:
        return [
            path / "cpufreq"
            for path in sorted(self._cpu_path.glob("cpu[0-9]*"))
            if (path / "cpufreq").is_dir()
        ]

    def _cpu_temp(self) -> float:
        fallback = 0.0
        for zone in sorted(self._thermal_path.glob("thermal_zone*")):
            temp = _read_int(zone / "temp")
            if temp is None or temp <= 0:
                continue
            kind = _read(zone / "type") or ""
            if any(name in kind for name in ("x86_pkg_temp", "coretemp", "k10temp", "cpu")):
                return temp / 1000.0
            fallback = fallback or temp / 1000.0
        return fallback

    def _package_power(self) -> float:
        """RAPL reports consumed energy, so power is its change over time."""
        for package in sorted(self._powercap_path.glob("intel-rapl:*")):
            if "package" not in (_read(package / "name") or ""):
                continue
            energy = _read_int(package / "energy_uj")
            if energy is None:
                continue
            now = time.monotonic()
            previous, self._last_energy = self._last_energy, (now, energy)
            if previous and now > previous[0] and energy >= previous[1]:
                return (energy - previous[1]) / 1_000_000.0 / (now - previous[0])
        return 0.0

    def get_cpu_info(self) -> CpuInfo:
        freq = psutil.cpu_freq()
        load = psutil.cpu_percent(interval=0.1)
        cpufreq = self._cpu_path / "cpu0/cpufreq"

        gov = _read(cpufreq / "scaling_governor") or ""
        governor = gov if gov in ("powersave", "performance") else "balanced"

        return CpuInfo(
            current_freq_mhz=freq.current if freq else 0.0,
            min_freq_mhz=(_read_int(cpufreq / "scaling_min_freq") or 0) / 1000.0,
            max_freq_mhz=(_read_int(cpufreq / "cpuinfo_max_freq") or 0) / 1000.0,
            governor=governor,
            epp=50,
            no_turbo=False,
            temp_c=self._cpu_temp(),
            package_power_w=self._package_power(),
            load_pct=load,
        )

    def _amd_hwmon(self) -> Path | None:
        for path in sorted(self._drm_path.glob("card*/device/hwmon/hwmon*")):
            if (path / "power1_cap").exists():
                return path
        return None

    def get_gpu_info(self) -> GpuInfo:
        hwmon = self._amd_hwmon()
        if hwmon is None:
            return super().get_gpu_info()

        cap = _read_int(hwmon / "power1_cap")
        default = _read_int(hwmon / "power1_cap_default")
        return GpuInfo(
            load_pct=float(_read_int(hwmon.parent.parent / "gpu_busy_percent") or 0),
            mem_used_mb=(_read_int(hwmon.parent.parent / "mem_info_vram_used") or 0) / 2**20,
            temp_c=(_read_int(hwmon / "temp1_input") or 0) / 1000.0,
            power_w=(_read_int(hwmon / "power1_average") or 0) / 1_000_000.0,
            power_limit_pct=round(cap / default * 100) if cap and default else 100,
            clock_offset_mhz=0,
        )

    def apply_gpu_power_limit(self, limit_pct: int) -> bool:
        hwmon = self._amd_hwmon()
        if hwmon is None:
            return super().apply_gpu_power_limit(limit_pct)

        default = _read_int(hwmon / "power1_cap_default")
        if not default:
            return True
        lowest = _read_int(hwmon / "power1_cap_min") or 0
        highest = _read_int(hwmon / "power1_cap_max") or default
        value = min(highest, max(lowest, default * limit_pct // 100))
        return self._write(hwmon / "power1_cap", value)

    def get_battery_info(self) -> BatteryInfo:
        for bat in sorted(self._power_supply_path.glob("BAT*")):
            capacity = _read_int(bat / "capacity")
            status = _read(bat / "status")
            if capacity is None or status is None:
                continue

            # batteries report either energy/power or charge/current with a voltage
            voltage = (_read_int(bat / "voltage_now") or 0) / 1_000_000.0
            power = _read_int(bat / "power_now")
            if power is not None:
                power_w = power / 1_000_000.0
            else:
                power_w = (_read_int(bat / "current_now") or 0) / 1_000_000.0 * voltage
            energy = _read_int(bat / "energy_full")
            if energy is not None:
                capacity_wh = energy / 1_000_000.0
            else:
                capacity_wh = (_read_int(bat / "charge_full") or 0) / 1_000_000.0 * voltage

            # "Full" and "Not charging" also mean the charger is connected
            plugged = status != "Discharging"
            return BatteryInfo(
                percent=capacity,
                power_w=-abs(power_w) if plugged else abs(power_w),
                capacity_wh=capacity_wh,
                charging=plugged,
            )
        return BatteryInfo(percent=100.0, power_w=0.0, capacity_wh=0.0, charging=True)

    def get_display_info(self) -> DisplayInfo:
        brightness = 100
        if self._backlight_path:
            highest = _read_int(self._backlight_path / "max_brightness")
            current = _read_int(self._backlight_path / "brightness")
            if highest and current is not None:
                brightness = round(current / highest * 100)
        return DisplayInfo(brightness_pct=brightness, refresh_rate=60)

    def _write(self, path: Path, value: object) -> bool:
        try:
            path.write_text(str(value))
            return True
        except OSError as error:
            logger.warning(f"Cannot write {path}: {error}")
            return False

    def apply_cpu_governor(self, governor: CpuGovernor) -> bool:
        ok = True
        for cpufreq in self._policies():
            path = cpufreq / "scaling_governor"
            if not path.exists():
                continue
            available = (_read(cpufreq / "scaling_available_governors") or "").split()
            name = next((g for g in GOVERNORS[governor] if g in available), None)
            if name:
                ok = self._write(path, name) and ok
        return ok

    def apply_cpu_freq_limits(self, min_ratio: float, max_ratio: float) -> bool:
        ok = True
        for cpufreq in self._policies():
            lowest = _read_int(cpufreq / "cpuinfo_min_freq")
            highest = _read_int(cpufreq / "cpuinfo_max_freq")
            current_min = _read_int(cpufreq / "scaling_min_freq")
            if lowest is None or highest is None or current_min is None:
                continue
            new_min = int(lowest + (highest - lowest) * min_ratio)
            new_max = int(lowest + (highest - lowest) * max_ratio)
            # the kernel rejects a maximum below the current minimum and the other way round
            writes = [("scaling_max_freq", new_max), ("scaling_min_freq", new_min)]
            if new_max < current_min:
                writes.reverse()
            for name, value in writes:
                ok = self._write(cpufreq / name, value) and ok
        return ok

    def apply_cpu_epp(self, epp: int) -> bool:
        if epp <= 25:
            preference = "performance"
        elif epp <= 50:
            preference = "balance_performance"
        elif epp <= 75:
            preference = "balance_power"
        else:
            preference = "power"

        ok = True
        for cpufreq in self._policies():
            path = cpufreq / "energy_performance_preference"
            # under the performance governor the kernel locks this file
            if path.exists() and _read(cpufreq / "scaling_governor") != "performance":
                ok = self._write(path, preference) and ok
        return ok

    def apply_cpu_no_turbo(self, enabled: bool) -> bool:
        intel = self._cpu_path / "intel_pstate/no_turbo"
        if intel.exists():
            return self._write(intel, int(enabled))
        boost = self._cpu_path / "cpufreq/boost"
        if boost.exists():
            return self._write(boost, int(not enabled))
        return True

    def apply_display_brightness(self, brightness_pct: int) -> bool:
        if not self._backlight_path:
            return True
        highest = _read_int(self._backlight_path / "max_brightness")
        if highest is None:
            return False
        value = round(highest * brightness_pct / 100)
        return self._write(self._backlight_path / "brightness", value)

    def manage_background_services(self, disable: list[str]) -> bool:
        # services are only stopped, never disabled: a reboot brings everything back
        for name in disable:
            try:
                active = subprocess.run(["systemctl", "is-active", "--quiet", name], timeout=5)
                if active.returncode != 0:
                    continue
                stopped = subprocess.run(["systemctl", "stop", name], timeout=10)
                if stopped.returncode == 0:
                    self._stopped_services.append(name)
            except (OSError, subprocess.SubprocessError):
                continue
        return True

    def _snapshot_files(self) -> list[Path]:
        files = [cpufreq / name for cpufreq in self._policies() for name in CPU_FILES]
        files += [self._cpu_path / "intel_pstate/no_turbo", self._cpu_path / "cpufreq/boost"]
        hwmon = self._amd_hwmon()
        if hwmon:
            files.append(hwmon / "power1_cap")
        if self._backlight_path:
            files.append(self._backlight_path / "brightness")
        return files

    def capture_snapshot(self) -> SystemSnapshot:
        cpu = self.get_cpu_info()
        gpu = self.get_gpu_info()
        display = self.get_display_info()
        values = {str(path): _read(path) for path in self._snapshot_files()}
        return SystemSnapshot(
            timestamp=time.time(),
            cpu_governor=cpu.governor,
            cpu_min_freq_mhz=int(cpu.min_freq_mhz),
            cpu_max_freq_mhz=int(cpu.max_freq_mhz),
            cpu_epp=cpu.epp,
            gpu_power_limit_pct=gpu.power_limit_pct,
            brightness_pct=int(display.brightness_pct),
            fan_curve=[],
            enabled_services=[],
            platform_state={"files": {k: v for k, v in values.items() if v is not None}},
        )

    def rollback(self, snapshot: SystemSnapshot) -> bool:
        """Puts back the exact values that were read, without converting them."""
        ok = True
        for name, value in snapshot.platform_state.get("files", {}).items():
            path = Path(name)
            if _read(path) != value:
                ok = self._write(path, value) and ok
        if self._amd_hwmon() is None:
            ok = super().apply_gpu_power_limit(snapshot.gpu_power_limit_pct) and ok
        for service in self._stopped_services:
            subprocess.run(["systemctl", "start", service], timeout=10, check=False)
        self._stopped_services.clear()
        return ok
