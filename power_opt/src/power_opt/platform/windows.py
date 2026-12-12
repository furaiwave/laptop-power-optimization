from __future__ import annotations

import subprocess
import time
import wmi
import psutil
import pythoncom
from typing import Any
from dataclasses import dataclass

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


class WindowsPlatform(PlatformInterface):
    def __init__(self):
        pythoncom.CoInitialize()
        self._wmi = wmi.WMI()
        self._wmi_root = wmi.WMI(namespace="root\\WMI")
        self._last_disk_io = psutil.disk_io_counters()
        self._last_net_io = psutil.net_io_counters()
        self._last_time = time.time()

    @property
    def platform(self) -> Platform:
        return Platform.WINDOWS

    def get_cpu_info(self) -> CpuInfo:
        freq = psutil.cpu_freq()
        load = psutil.cpu_percent(interval=0.1)

        temp_c = 0.0
        try:
            thermal = self._wmi_root.MSAcpi_ThermalZoneTemperature()
            if thermal:
                temp_c = (thermal[0].CurrentTemperature / 10.0) - 273.15
        except Exception:
            pass

        package_power = 0.0
        try:
            power = self._wmi_root.WmiMonitorBrightness()
        except Exception:
            pass

        governor = "balanced"
        epp = 50
        no_turbo = False
        try:
            plan = subprocess.run(
                ["powercfg", "/getactivescheme"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if "Balanced" in plan.stdout:
                governor = "balanced"
            elif "Power Saver" in plan.stdout:
                governor = "powersave"
            elif "High Performance" in plan.stdout:
                governor = "performance"
        except Exception:
            pass

        return CpuInfo(
            current_freq_mhz=freq.current if freq else 0.0,
            min_freq_mhz=freq.min if freq else 0.0,
            max_freq_mhz=freq.max if freq else 0.0,
            governor=governor,
            epp=epp,
            no_turbo=no_turbo,
            temp_c=temp_c,
            package_power_w=package_power,
        )

    def get_gpu_info(self) -> GpuInfo:
        load = 0.0
        mem_used = 0.0
        temp = 0.0
        power = 0.0
        power_limit = 100
        clock_offset = 0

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

        return GpuInfo(
            load_pct=load,
            mem_used_mb=mem_used,
            temp_c=temp,
            power_w=power,
            power_limit_pct=power_limit,
            clock_offset_mhz=clock_offset,
        )

    def get_battery_info(self) -> BatteryInfo:
        battery = psutil.sensors_battery()
        if battery:
            return BatteryInfo(
                percent=battery.percent,
                power_w=0.0,
                capacity_wh=0.0,
                charging=battery.power_plugged,
            )

        try:
            bat = self._wmi.Win32_Battery()[0]
            return BatteryInfo(
                percent=(bat.EstimatedChargeRemaining or 0),
                power_w=0.0,
                capacity_wh=(bat.DesignCapacity or 0) / 1000.0,
                charging=(bat.BatteryStatus == 2),
            )
        except Exception:
            return BatteryInfo(percent=100.0, power_w=0.0, capacity_wh=0.0, charging=True)

    def get_display_info(self) -> DisplayInfo:
        brightness = 100
        refresh_rate = 60
        try:
            wmi_brightness = self._wmi_root.WmiMonitorBrightness()
            if wmi_brightness:
                brightness = wmi_brightness[0].CurrentBrightness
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

    def apply_cpu_governor(self, governor: CpuGovernor) -> bool:
        scheme_map = {
            CpuGovernor.POWERSAVE: "a1841308-3541-4fab-bc81-f71556f20b4a",
            CpuGovernor.BALANCED: "381b4222-f694-41f0-9685-ff5bb260df2e",
            CpuGovernor.PERFORMANCE: "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c",
        }
        guid = scheme_map.get(governor)
        if not guid:
            return False
        try:
            subprocess.run(["powercfg", "/setactive", guid], check=True, timeout=10)
            return True
        except Exception:
            return False

    def apply_cpu_freq_limits(self, min_ratio: float, max_ratio: float) -> bool:
        try:
            subprocess.run(
                ["powercfg", "/setacvalueindex", "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCTHROTTLEMIN", str(int(min_ratio * 100))],
                check=True, timeout=5
            )
            subprocess.run(
                ["powercfg", "/setacvalueindex", "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCTHROTTLEMAX", str(int(max_ratio * 100))],
                check=True, timeout=5
            )
            subprocess.run(["powercfg", "/setactive", "SCHEME_CURRENT"], check=True, timeout=5)
            return True
        except Exception:
            return False

    def apply_cpu_epp(self, epp: int) -> bool:
        try:
            subprocess.run(
                ["powercfg", "/setacvalueindex", "SCHEME_CURRENT", "SUB_PROCESSOR", "PERFBOOSTMODE", str(1 if epp < 50 else 0)],
                check=True, timeout=5
            )
            subprocess.run(["powercfg", "/setactive", "SCHEME_CURRENT"], check=True, timeout=5)
            return True
        except Exception:
            return False

    def apply_cpu_no_turbo(self, enabled: bool) -> bool:
        return True

    def apply_gpu_power_limit(self, limit_pct: int) -> bool:
        try:
            subprocess.run(
                ["nvidia-smi", "-pl", str(limit_pct)],
                check=True, timeout=10
            )
            return True
        except Exception:
            return False

    def apply_gpu_clock_offset(self, offset_mhz: int) -> bool:
        return True

    def apply_display_brightness(self, brightness_pct: int) -> bool:
        try:
            wmi_monitor = self._wmi_root.WmiMonitorBrightnessMethods()[0]
            wmi_monitor.WmiSetBrightness(brightness_pct, 0)
            return True
        except Exception:
            return False

    def apply_display_refresh_rate(self, rate: int) -> bool:
        return True

    def apply_fan_curve(self, curve: list[tuple[int, int]]) -> bool:
        return True

    def manage_background_services(self, disable: list[str]) -> bool:
        for svc in disable:
            try:
                subprocess.run(["sc", "config", svc, "start=", "disabled"], check=False, timeout=5)
                subprocess.run(["sc", "stop", svc], check=False, timeout=5)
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
            gov = CpuGovernor(snapshot.cpu_governor) if snapshot.cpu_governor in [g.value for g in CpuGovernor] else CpuGovernor.BALANCED
            self.apply_cpu_governor(gov)
            min_ratio = snapshot.cpu_min_freq_mhz / snapshot.cpu_max_freq_mhz if snapshot.cpu_max_freq_mhz > 0 else 0.3
            self.apply_cpu_freq_limits(min_ratio, 1.0)
            self.apply_cpu_epp(snapshot.cpu_epp)
            self.apply_gpu_power_limit(snapshot.gpu_power_limit_pct)
            self.apply_display_brightness(snapshot.brightness_pct)
            return True
        except Exception:
            return False