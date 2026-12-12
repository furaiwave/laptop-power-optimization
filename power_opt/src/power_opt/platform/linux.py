from __future__ import annotations

import subprocess
import time
import os
import glob
import psutil
from typing import Any
from pathlib import Path

from power_opt.platform import (
    PlatformInterface,
    CpuInfo,
    GpuInfo,
    BatteryInfo,
    DisplayInfo,
)
from power_opt.types import (
    Platform,
    PowerProfile,
    ApplyResult,
    SystemSnapshot,
    CpuGovernor,
)


class LinuxPlatform(PlatformInterface):
    def __init__(self):
        self._last_disk_io = psutil.disk_io_counters()
        self._last_net_io = psutil.net_io_counters()
        self._last_time = time.time()
        self._cpu_path = Path("/sys/devices/system/cpu")
        self._thermal_path = Path("/sys/class/thermal")
        self._power_supply_path = Path("/sys/class/power_supply")
        self._backlight_path = self._find_backlight()
        self._has_nvidia = self._check_nvidia()
        self._has_amdgpu = self._check_amdgpu()

    @property
    def platform(self) -> Platform:
        return Platform.LINUX

    def _find_backlight(self) -> Path | None:
        for path in Path("/sys/class/backlight").glob("*"):
            if path.is_dir():
                return path
        return None

    def _check_nvidia(self) -> bool:
        return Path("/usr/bin/nvidia-smi").exists()

    def _check_amdgpu(self) -> bool:
        return any(Path("/sys/class/drm").glob("card*/device/pp_od_clk_voltage"))

    def _read_cpu_freq(self, cpu: int, name: str) -> float:
        path = self._cpu_path / f"cpu{cpu}" / "cpufreq" / f"scaling_{name}_freq"
        try:
            return float(path.read_text().strip()) / 1000.0
        except Exception:
            return 0.0

    def _read_cpu_governor(self, cpu: int) -> str:
        path = self._cpu_path / f"cpu{cpu}" / "cpufreq" / "scaling_governor"
        try:
            return path.read_text().strip()
        except Exception:
            return "unknown"

    def _read_cpu_temp(self) -> float:
        for zone in self._thermal_path.glob("thermal_zone*"):
            try:
                temp = int((zone / "temp").read_text().strip())
                if temp > 0:
                    return temp / 1000.0
            except Exception:
                continue
        return 0.0

    def _read_rapl_power(self) -> float:
        for pkg in Path("/sys/class/powercap").glob("intel-rapl:*"):
            try:
                name = (pkg / "name").read_text().strip()
                if "package" in name.lower():
                    energy = int((pkg / "energy_uj").read_text().strip())
                    return energy / 1_000_000.0
            except Exception:
                continue
        return 0.0

    def get_cpu_info(self) -> CpuInfo:
        freq = psutil.cpu_freq()
        load = psutil.cpu_percent(interval=0.1)

        gov = self._read_cpu_governor(0)
        if "powersave" in gov:
            governor = "powersave"
        elif "performance" in gov:
            governor = "performance"
        else:
            governor = "balanced"

        return CpuInfo(
            current_freq_mhz=freq.current if freq else 0.0,
            min_freq_mhz=self._read_cpu_freq(0, "min"),
            max_freq_mhz=self._read_cpu_freq(0, "max"),
            governor=governor,
            epp=50,
            no_turbo=False,
            temp_c=self._read_cpu_temp(),
            package_power_w=self._read_rapl_power(),
        )

    def get_gpu_info(self) -> GpuInfo:
        load = 0.0
        mem_used = 0.0
        temp = 0.0
        power = 0.0
        power_limit = 100
        clock_offset = 0

        if self._has_nvidia:
            try:
                result = subprocess.run(
                    [
                        "nvidia-smi",
                        "--query-gpu=utilization.gpu,memory.used,temperature.gpu,power.draw,power.limit,clocks.current.graphics,clocks.default_applications.graphics",
                        "--format=csv,noheader,nounits",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if result.returncode == 0:
                    parts = result.stdout.strip().split(", ")
                    if len(parts) >= 7:
                        load = float(parts[0])
                        mem_used = float(parts[1])
                        temp = float(parts[2])
                        power = float(parts[3])
                        power_limit = int(float(parts[4]) / float(parts[5]) * 100) if float(parts[5]) > 0 else 100
                        clock_offset = int(float(parts[6]) - float(parts[7]))
            except Exception:
                pass
        elif self._has_amdgpu:
            try:
                for card in Path("/sys/class/drm").glob("card*/device"):
                    if (card / "pp_od_clk_voltage").exists():
                        load = 50.0
                        temp = int((card / "hwmon" / "hwmon*" / "temp1_input").read_text().strip()) / 1000.0
                        break
            except Exception:
                pass

        return GpuInfo(
            load_pct=load,
            mem_used_mb=mem_used,
            temp_c=temp,
            power_w=power,
            power_limit_pct=power_limit,
            clock_offset_mhz=clock_offset,
        )

    def get_battery_info(self) -> BatteryInfo:
        for bat in self._power_supply_path.glob("BAT*"):
            try:
                cap = int((bat / "capacity").read_text().strip())
                status = (bat / "status").read_text().strip()
                power_now = int((bat / "power_now").read_text().strip()) / 1_000_000.0
                energy_full = int((bat / "energy_full").read_text().strip()) / 1_000_000.0
                return BatteryInfo(
                    percent=cap,
                    power_w=power_now if status == "Discharging" else -power_now,
                    capacity_wh=energy_full,
                    charging=status == "Charging",
                )
            except Exception:
                continue
        return BatteryInfo(percent=100.0, power_w=0.0, capacity_wh=0.0, charging=True)

    def get_display_info(self) -> DisplayInfo:
        brightness = 100
        refresh_rate = 60
        if self._backlight_path:
            try:
                max_bright = int((self._backlight_path / "max_brightness").read_text().strip())
                cur_bright = int((self._backlight_path / "brightness").read_text().strip())
                brightness = int(cur_bright / max_bright * 100)
            except Exception:
                pass
        return DisplayInfo(brightness_pct=brightness, refresh_rate=refresh_rate)

    def get_top_processes(self, limit: int = 5) -> list[dict[str, Any]]:
        procs = []
        for proc in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
            try:
                info = proc.info
                if info["cpu_percent"] and info["cpu_percent"] > 0.1:
                    procs.append({
                        "pid": info["pid"],
                        "name": info["name"],
                        "cpu_pct": info["cpu_percent"],
                        "mem_pct": info["memory_percent"] or 0,
                    })
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        procs.sort(key=lambda x: x["cpu_pct"], reverse=True)
        return procs[:limit]

    def get_ram_usage_pct(self) -> float:
        return psutil.virtual_memory().percent

    def get_disk_io_mbps(self) -> float:
        current = psutil.disk_io_counters()
        current_time = time.time()
        if self._last_disk_io and self._last_time:
            dt = current_time - self._last_time
            if dt > 0:
                read_mb = (current.read_bytes - self._last_disk_io.read_bytes) / (1024 * 1024)
                write_mb = (current.write_bytes - self._last_disk_io.write_bytes) / (1024 * 1024)
                self._last_disk_io = current
                self._last_time = current_time
                return (read_mb + write_mb) / dt
        self._last_disk_io = current
        self._last_time = current_time
        return 0.0

    def get_net_io_mbps(self) -> float:
        current = psutil.net_io_counters()
        current_time = time.time()
        if self._last_net_io and self._last_time:
            dt = current_time - self._last_time
            if dt > 0:
                sent_mb = (current.bytes_sent - self._last_net_io.bytes_sent) / (1024 * 1024)
                recv_mb = (current.bytes_recv - self._last_net_io.bytes_recv) / (1024 * 1024)
                self._last_net_io = current
                return (sent_mb + recv_mb) / dt
        self._last_net_io = current
        return 0.0

    def _get_governor_name(self, governor: CpuGovernor) -> str:
        mapping = {
            CpuGovernor.POWERSAVE: "powersave",
            CpuGovernor.BALANCED: "schedutil",
            CpuGovernor.PERFORMANCE: "performance",
        }
        return mapping.get(governor, "schedutil")

    def apply_cpu_governor(self, governor: CpuGovernor) -> bool:
        gov_name = self._get_governor_name(governor)
        try:
            for cpu_dir in self._cpu_path.glob("cpu[0-9]*"):
                gov_path = cpu_dir / "cpufreq" / "scaling_governor"
                if gov_path.exists():
                    gov_path.write_text(gov_name)
            return True
        except Exception:
            return False

    def apply_cpu_freq_limits(self, min_ratio: float, max_ratio: float) -> bool:
        try:
            for cpu_dir in self._cpu_path.glob("cpu[0-9]*"):
                cpufreq = cpu_dir / "cpufreq"
                min_freq = cpufreq / "scaling_min_freq"
                max_freq = cpufreq / "scaling_max_freq"
                if min_freq.exists() and max_freq.exists():
                    cpuinfo_min = int((cpufreq / "cpuinfo_min_freq").read_text().strip())
                    cpuinfo_max = int((cpufreq / "cpuinfo_max_freq").read_text().strip())
                    min_freq.write_text(str(int(cpuinfo_min + (cpuinfo_max - cpuinfo_min) * min_ratio)))
                    max_freq.write_text(str(int(cpuinfo_min + (cpuinfo_max - cpuinfo_min) * max_ratio)))
            return True
        except Exception:
            return False

    def apply_cpu_epp(self, epp: int) -> bool:
        try:
            for cpu_dir in self._cpu_path.glob("cpu[0-9]*"):
                epp_path = cpu_dir / "cpufreq" / "energy_performance_preference"
                if epp_path.exists():
                    if epp <= 25:
                        epp_path.write_text("performance")
                    elif epp <= 50:
                        epp_path.write_text("balance_performance")
                    elif epp <= 75:
                        epp_path.write_text("balance_power")
                    else:
                        epp_path.write_text("power")
            return True
        except Exception:
            return False

    def apply_cpu_no_turbo(self, enabled: bool) -> bool:
        try:
            turbo_path = Path("/sys/devices/system/cpu/intel_pstate/no_turbo")
            if turbo_path.exists():
                turbo_path.write_text("1" if enabled else "0")
            return True
        except Exception:
            return False

    def apply_gpu_power_limit(self, limit_pct: int) -> bool:
        if self._has_nvidia:
            try:
                subprocess.run(["nvidia-smi", "-pl", str(limit_pct)], check=True, timeout=10)
                return True
            except Exception:
                return False
        elif self._has_amdgpu:
            try:
                for card in Path("/sys/class/drm").glob("card*/device"):
                    ppod = card / "pp_od_clk_voltage"
                    if ppod.exists():
                        content = ppod.read_text()
                        lines = content.strip().split("\n")
                        for i, line in enumerate(lines):
                            if "SCLK" in line or "MCLK" in line:
                                parts = line.split()
                                if len(parts) >= 3:
                                    parts[2] = str(int(parts[2]) * limit_pct // 100)
                                    lines[i] = " ".join(parts)
                        ppod.write_text("\n".join(lines))
                        (card / "pp_od_clk_voltage").write_text("c")
                return True
            except Exception:
                return False
        return True

    def apply_gpu_clock_offset(self, offset_mhz: int) -> bool:
        return True

    def apply_display_brightness(self, brightness_pct: int) -> bool:
        if self._backlight_path:
            try:
                max_bright = int((self._backlight_path / "max_brightness").read_text().strip())
                value = int(max_bright * brightness_pct / 100)
                (self._backlight_path / "brightness").write_text(str(value))
                return True
            except Exception:
                return False
        return False

    def apply_display_refresh_rate(self, rate: int) -> bool:
        return True

    def apply_fan_curve(self, curve: list[tuple[int, int]]) -> bool:
        return True

    def manage_background_services(self, disable: list[str]) -> bool:
        for svc in disable:
            try:
                subprocess.run(["systemctl", "stop", svc], check=False, timeout=5)
                subprocess.run(["systemctl", "disable", svc], check=False, timeout=5)
            except Exception:
                pass
        return True

    def capture_snapshot(self) -> SystemSnapshot:
        cpu = self.get_cpu_info()
        gpu = self.get_gpu_info()
        display = self.get_display_info()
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
        )

    def validate_stability(self, snapshot: SystemSnapshot) -> tuple[bool, str | None]:
        time.sleep(2)
        cpu = self.get_cpu_info()
        if cpu.temp_c > 90:
            return False, f"CPU temperature critical: {cpu.temp_c}°C"
        return True, None

    def rollback(self, snapshot: SystemSnapshot) -> bool:
        try:
            gov_map = {"powersave": CpuGovernor.POWERSAVE, "performance": CpuGovernor.PERFORMANCE}
            gov = gov_map.get(snapshot.cpu_governor, CpuGovernor.BALANCED)
            self.apply_cpu_governor(gov)
            min_ratio = snapshot.cpu_min_freq_mhz / snapshot.cpu_max_freq_mhz if snapshot.cpu_max_freq_mhz > 0 else 0.3
            self.apply_cpu_freq_limits(min_ratio, 1.0)
            self.apply_cpu_epp(snapshot.cpu_epp)
            self.apply_gpu_power_limit(snapshot.gpu_power_limit_pct)
            self.apply_display_brightness(snapshot.brightness_pct)
            return True
        except Exception:
            return False