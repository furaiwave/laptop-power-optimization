from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any
from pydantic import BaseModel, Field, ConfigDict


class Platform(str, Enum):
    WINDOWS = "windows"
    LINUX = "linux"


class PowerSource(str, Enum):
    AC = "ac"
    BATTERY = "battery"


class AppClass(str, Enum):
    IDLE = "idle"
    OFFICE = "office"
    VIDEO = "video"
    COMPILE = "compile"
    GAME = "game"
    UNKNOWN = "unknown"


class CpuGovernor(str, Enum):
    POWERSAVE = "powersave"
    BALANCED = "balanced"
    PERFORMANCE = "performance"


class ApplyStatus(str, Enum):
    SUCCESS = "success"
    ROLLED_BACK = "rolled_back"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass(slots=True)
class TelemetrySample:
    timestamp: float = field(default_factory=time.time)

    # CPU
    cpu_freq_current_mhz: float = 0.0
    cpu_freq_min_mhz: float = 0.0
    cpu_freq_max_mhz: float = 0.0
    cpu_load_pct: float = 0.0
    cpu_temp_c: float = 0.0
    cpu_package_power_w: float = 0.0

    # GPU
    gpu_load_pct: float = 0.0
    gpu_mem_used_mb: float = 0.0
    gpu_temp_c: float = 0.0
    gpu_power_w: float = 0.0

    # Battery
    battery_pct: float = 0.0
    battery_power_w: float = 0.0
    battery_capacity_wh: float = 0.0

    # System
    ram_used_pct: float = 0.0
    disk_io_mbps: float = 0.0
    net_io_mbps: float = 0.0

    # Processes
    top_processes: list[dict[str, Any]] = field(default_factory=list)

    # Display
    brightness_pct: float = 0.0
    refresh_rate: int = 60

    # Platform
    platform: Platform = Platform.LINUX
    power_source: PowerSource = PowerSource.AC

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "cpu_freq_current_mhz": self.cpu_freq_current_mhz,
            "cpu_freq_min_mhz": self.cpu_freq_min_mhz,
            "cpu_freq_max_mhz": self.cpu_freq_max_mhz,
            "cpu_load_pct": self.cpu_load_pct,
            "cpu_temp_c": self.cpu_temp_c,
            "cpu_package_power_w": self.cpu_package_power_w,
            "gpu_load_pct": self.gpu_load_pct,
            "gpu_mem_used_mb": self.gpu_mem_used_mb,
            "gpu_temp_c": self.gpu_temp_c,
            "gpu_power_w": self.gpu_power_w,
            "battery_pct": self.battery_pct,
            "battery_power_w": self.battery_power_w,
            "battery_capacity_wh": self.battery_capacity_wh,
            "ram_used_pct": self.ram_used_pct,
            "disk_io_mbps": self.disk_io_mbps,
            "net_io_mbps": self.net_io_mbps,
            "top_processes": self.top_processes,
            "brightness_pct": self.brightness_pct,
            "refresh_rate": self.refresh_rate,
            "platform": self.platform.value,
            "power_source": self.power_source.value,
        }


class PowerProfile(BaseModel):
    model_config = ConfigDict(frozen=True)

    # CPU
    governor: CpuGovernor = CpuGovernor.BALANCED
    epp: int = Field(default=50, ge=0, le=100)
    min_freq_ratio: float = Field(default=0.3, ge=0.1, le=1.0)
    max_freq_ratio: float = Field(default=1.0, ge=0.1, le=1.0)
    no_turbo: bool = False

    # GPU
    gpu_power_limit_pct: int = Field(default=80, ge=30, le=100)
    gpu_clock_offset_mhz: int = Field(default=0, ge=-200, le=200)

    # Display
    brightness_pct: int = Field(default=70, ge=10, le=100)
    refresh_rate: int = Field(default=60, ge=30, le=240)

    # Thermal
    fan_curve: list[tuple[int, int]] = Field(default_factory=list)

    # Background
    disable_services: list[str] = Field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "governor": self.governor.value,
            "epp": self.epp,
            "min_freq_ratio": self.min_freq_ratio,
            "max_freq_ratio": self.max_freq_ratio,
            "no_turbo": self.no_turbo,
            "gpu_power_limit_pct": self.gpu_power_limit_pct,
            "gpu_clock_offset_mhz": self.gpu_clock_offset_mhz,
            "brightness_pct": self.brightness_pct,
            "refresh_rate": self.refresh_rate,
            "fan_curve": self.fan_curve,
            "disable_services": self.disable_services,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PowerProfile:
        data = data.copy()
        if "governor" in data and isinstance(data["governor"], str):
            data["governor"] = CpuGovernor(data["governor"])
        return cls(**data)


@dataclass(slots=True)
class EpisodeLog:
    profile: PowerProfile
    context_features: dict[str, float]
    outcomes: dict[str, float]
    timestamp: float = field(default_factory=time.time)
    duration_sec: float = 0.0
    stability_ok: bool = True


@dataclass(slots=True)
class ApplyResult:
    success: bool
    status: ApplyStatus
    snapshot: dict[str, Any] | None = None
    error: str | None = None
    rolled_back: bool = False


@dataclass(slots=True)
class SystemSnapshot:
    timestamp: float
    cpu_governor: str
    cpu_min_freq_mhz: int
    cpu_max_freq_mhz: int
    cpu_epp: int
    gpu_power_limit_pct: int
    brightness_pct: int
    fan_curve: list[tuple[int, int]]
    enabled_services: list[str]
    # raw values the platform needs to restore the exact previous settings
    platform_state: dict[str, Any] = field(default_factory=dict)