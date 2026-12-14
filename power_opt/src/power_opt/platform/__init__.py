from __future__ import annotations

import logging
import os
import subprocess
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import psutil

from power_opt.types import CpuGovernor, Platform, SystemSnapshot

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class CpuInfo:
    current_freq_mhz: float
    min_freq_mhz: float
    max_freq_mhz: float
    governor: str
    epp: int
    no_turbo: bool
    temp_c: float
    package_power_w: float
    load_pct: float = 0.0


@dataclass(slots=True)
class GpuInfo:
    load_pct: float
    mem_used_mb: float
    temp_c: float
    power_w: float
    power_limit_pct: int
    clock_offset_mhz: int


@dataclass(slots=True)
class BatteryInfo:
    percent: float
    power_w: float  # positive while discharging
    capacity_wh: float
    charging: bool  # True whenever external power is connected


@dataclass(slots=True)
class DisplayInfo:
    brightness_pct: float
    refresh_rate: int


def _number(text: str) -> float | None:
    """nvidia-smi prints "[N/A]" for anything the GPU does not support."""
    try:
        return float(text.strip())
    except ValueError:
        return None


class PlatformInterface(ABC):
    """An apply_* method returns True when done *or* when this machine has no such control.

    False means the control exists and changing it failed, which makes the actuator roll back.
    """

    cpu_temp_max_c: float = 90.0

    def __init__(self) -> None:
        self._io_previous: dict[str, tuple[float, int]] = {}
        # first call of cpu_percent only starts the measurement
        psutil.cpu_percent(interval=None)

    @property
    @abstractmethod
    def platform(self) -> Platform:
        pass

    @abstractmethod
    def get_cpu_info(self) -> CpuInfo:
        pass

    @abstractmethod
    def get_battery_info(self) -> BatteryInfo:
        pass

    @abstractmethod
    def get_display_info(self) -> DisplayInfo:
        pass

    @abstractmethod
    def apply_cpu_governor(self, governor: CpuGovernor) -> bool:
        pass

    @abstractmethod
    def apply_cpu_freq_limits(self, min_ratio: float, max_ratio: float) -> bool:
        pass

    @abstractmethod
    def apply_cpu_epp(self, epp: int) -> bool:
        pass

    @abstractmethod
    def apply_cpu_no_turbo(self, enabled: bool) -> bool:
        pass

    @abstractmethod
    def apply_display_brightness(self, brightness_pct: int) -> bool:
        pass

    @abstractmethod
    def manage_background_services(self, disable: list[str]) -> bool:
        pass

    @abstractmethod
    def capture_snapshot(self) -> SystemSnapshot:
        pass

    @abstractmethod
    def rollback(self, snapshot: SystemSnapshot) -> bool:
        pass

    def apply_display_refresh_rate(self, rate: int) -> bool:
        return True  # not implemented

    def apply_fan_curve(self, curve: list[tuple[int, int]]) -> bool:
        return True  # not implemented

    def apply_gpu_clock_offset(self, offset_mhz: int) -> bool:
        return True  # not implemented

    def validate_stability(self, snapshot: SystemSnapshot) -> tuple[bool, str | None]:
        temp = self.get_cpu_info().temp_c
        if temp > self.cpu_temp_max_c:
            return False, f"CPU temperature critical: {temp:.0f}°C"
        return True, None

    # NVIDIA, the same on both systems

    def _nvidia_query(self, fields: str) -> list[float | None] | None:
        try:
            result = subprocess.run(
                ["nvidia-smi", f"--query-gpu={fields}", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode != 0 or not result.stdout.strip():
            return None
        return [_number(part) for part in result.stdout.strip().splitlines()[0].split(",")]

    def get_gpu_info(self) -> GpuInfo:
        values = self._nvidia_query(
            "utilization.gpu,memory.used,temperature.gpu,power.draw,power.limit,power.default_limit"
        )
        if not values or len(values) < 6:
            return GpuInfo(0.0, 0.0, 0.0, 0.0, 100, 0)
        load, mem_used, temp, power, limit, default = values
        return GpuInfo(
            load_pct=load or 0.0,
            mem_used_mb=mem_used or 0.0,
            temp_c=temp or 0.0,
            power_w=power or 0.0,
            power_limit_pct=round(limit / default * 100) if limit and default else 100,
            clock_offset_mhz=0,
        )

    def apply_gpu_power_limit(self, limit_pct: int) -> bool:
        limits = self._nvidia_query("power.default_limit,power.min_limit,power.max_limit")
        if not limits or len(limits) < 3 or any(value is None for value in limits):
            return True  # no NVIDIA GPU, or one with a fixed limit (most laptops)
        default, lowest, highest = limits
        # nvidia-smi -pl takes watts, not percent
        watts = min(highest, max(lowest, default * limit_pct / 100))
        try:
            subprocess.run(
                ["nvidia-smi", "-pl", f"{watts:.0f}"], check=True, timeout=10, capture_output=True
            )
            return True
        except (OSError, subprocess.SubprocessError) as error:
            logger.warning(f"Cannot set the GPU power limit: {error}")
            return False

    # System metrics

    def get_top_processes(self, limit: int = 5) -> list[dict[str, Any]]:
        procs = []
        for proc in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
            info = proc.info
            # PID 0 is "System Idle Process"; our own process would be classified as compiling
            if info["pid"] in (0, os.getpid()):
                continue
            if info["cpu_percent"] and info["cpu_percent"] > 0.1:
                procs.append(
                    {
                        "pid": info["pid"],
                        "name": info["name"] or "",
                        "cpu_pct": info["cpu_percent"],
                        "mem_pct": info["memory_percent"] or 0,
                    }
                )
        procs.sort(key=lambda x: x["cpu_pct"], reverse=True)
        return procs[:limit]

    def get_ram_usage_pct(self) -> float:
        return psutil.virtual_memory().percent

    def _rate_mbps(self, key: str, total_bytes: int) -> float:
        now = time.monotonic()
        previous = self._io_previous.get(key)
        self._io_previous[key] = (now, total_bytes)
        if previous is None or now <= previous[0]:
            return 0.0
        return max(0, total_bytes - previous[1]) / (1024 * 1024) / (now - previous[0])

    def get_disk_io_mbps(self) -> float:
        io = psutil.disk_io_counters()
        return self._rate_mbps("disk", io.read_bytes + io.write_bytes) if io else 0.0

    def get_net_io_mbps(self) -> float:
        io = psutil.net_io_counters()
        return self._rate_mbps("net", io.bytes_sent + io.bytes_recv) if io else 0.0


def get_platform_interface() -> PlatformInterface:
    import sys

    if sys.platform == "win32":
        from power_opt.platform.windows import WindowsPlatform

        return WindowsPlatform()
    from power_opt.platform.linux import LinuxPlatform

    return LinuxPlatform()
