from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any
from dataclasses import dataclass

from power_opt.types import (
    TelemetrySample,
    PowerProfile,
    ApplyResult,
    SystemSnapshot,
    Platform,
    CpuGovernor,
)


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
    power_w: float
    capacity_wh: float
    charging: bool


@dataclass(slots=True)
class DisplayInfo:
    brightness_pct: float
    refresh_rate: int


class PlatformInterface(ABC):
    @property
    @abstractmethod
    def platform(self) -> Platform:
        pass

    @abstractmethod
    def get_cpu_info(self) -> CpuInfo:
        pass

    @abstractmethod
    def get_gpu_info(self) -> GpuInfo:
        pass

    @abstractmethod
    def get_battery_info(self) -> BatteryInfo:
        pass

    @abstractmethod
    def get_display_info(self) -> DisplayInfo:
        pass

    @abstractmethod
    def get_top_processes(self, limit: int = 5) -> list[dict[str, Any]]:
        pass

    @abstractmethod
    def get_ram_usage_pct(self) -> float:
        pass

    @abstractmethod
    def get_disk_io_mbps(self) -> float:
        pass

    @abstractmethod
    def get_net_io_mbps(self) -> float:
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
    def apply_gpu_power_limit(self, limit_pct: int) -> bool:
        pass

    @abstractmethod
    def apply_gpu_clock_offset(self, offset_mhz: int) -> bool:
        pass

    @abstractmethod
    def apply_display_brightness(self, brightness_pct: int) -> bool:
        pass

    @abstractmethod
    def apply_display_refresh_rate(self, rate: int) -> bool:
        pass

    @abstractmethod
    def apply_fan_curve(self, curve: list[tuple[int, int]]) -> bool:
        pass

    @abstractmethod
    def manage_background_services(self, disable: list[str]) -> bool:
        pass

    @abstractmethod
    def capture_snapshot(self) -> SystemSnapshot:
        pass

    @abstractmethod
    def validate_stability(self, snapshot: SystemSnapshot) -> tuple[bool, str | None]:
        pass

    @abstractmethod
    def rollback(self, snapshot: SystemSnapshot) -> bool:
        pass


def get_platform_interface() -> PlatformInterface:
    import sys
    if sys.platform == "win32":
        from power_opt.platform.windows import WindowsPlatform
        return WindowsPlatform()
    else:
        from power_opt.platform.linux import LinuxPlatform
        return LinuxPlatform()