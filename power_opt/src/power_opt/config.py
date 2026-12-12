from __future__ import annotations

import tomli
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class DaemonConfig:
    collect_interval_sec: float = 3.0
    decision_interval_sec: float = 30.0
    min_profile_duration_sec: float = 30.0
    log_level: str = "INFO"
    db_path: str = "power_opt.db"
    model_dir: str = "models"


@dataclass(slots=True)
class SafetyConfig:
    cpu_temp_max_c: float = 90.0
    cpu_temp_warn_c: float = 80.0
    gpu_temp_max_c: float = 85.0
    gpu_temp_warn_c: float = 75.0
    battery_drain_max_w: float = 30.0
    min_brightness_pct: int = 10
    max_freq_change_ratio: float = 0.3
    validation_duration_sec: float = 2.0
    max_consecutive_failures: int = 3


@dataclass(slots=True)
class CPUConfig:
    governors: list[str] = field(default_factory=lambda: ["powersave", "balanced", "performance"])
    epp_values: list[int] = field(default_factory=lambda: [0, 33, 66, 100])
    min_freq_ratio: float = 0.3
    max_freq_ratio: float = 1.0
    no_turbo_options: list[bool] = field(default_factory=lambda: [True, False])


@dataclass(slots=True)
class GPUConfig:
    power_limit_pcts: list[int] = field(default_factory=lambda: [50, 60, 70, 80, 90, 100])
    clock_offsets_mhz: list[int] = field(default_factory=lambda: [0, -50, -100])


@dataclass(slots=True)
class DisplayConfig:
    brightness_levels: list[int] = field(default_factory=lambda: [20, 30, 40, 50, 60, 70, 80, 100])
    refresh_rates: list[int] = field(default_factory=lambda: [60, 120, 144])


@dataclass(slots=True)
class ThermalConfig:
    fan_curve_points: list[dict[str, int]] = field(default_factory=list)


@dataclass(slots=True)
class BackgroundConfig:
    windows: list[str] = field(default_factory=list)
    linux: list[str] = field(default_factory=list)


@dataclass(slots=True)
class MLConfig:
    retrain_interval_hours: int = 24
    min_episodes_for_training: int = 500
    feature_window_size: int = 10
    exploration_rate: float = 0.3
    confidence_threshold: float = 0.6


@dataclass(slots=True)
class ProfileConfig:
    balanced: dict[str, Any] = field(default_factory=dict)
    power_saver: dict[str, Any] = field(default_factory=dict)
    performance: dict[str, Any] = field(default_factory=dict)
    cool: dict[str, Any] = field(default_factory=dict)
    video: dict[str, Any] = field(default_factory=dict)
    compile: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Config:
    daemon: DaemonConfig = field(default_factory=DaemonConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)
    cpu: CPUConfig = field(default_factory=CPUConfig)
    gpu: GPUConfig = field(default_factory=GPUConfig)
    display: DisplayConfig = field(default_factory=DisplayConfig)
    thermal: ThermalConfig = field(default_factory=ThermalConfig)
    background: BackgroundConfig = field(default_factory=BackgroundConfig)
    ml: MLConfig = field(default_factory=MLConfig)
    profiles: ProfileConfig = field(default_factory=ProfileConfig)


def load_config(path: str | Path = "config.toml") -> Config:
    path = Path(path)
    if not path.exists():
        return Config()

    with open(path, "rb") as f:
        data = tomli.load(f)

    cfg = Config()

    if "daemon" in data:
        cfg.daemon = DaemonConfig(**data["daemon"])
    if "safety" in data:
        cfg.safety = SafetyConfig(**data["safety"])
    if "cpu" in data:
        cfg.cpu = CPUConfig(**data["cpu"])
    if "gpu" in data:
        cfg.gpu = GPUConfig(**data["gpu"])
    if "display" in data:
        cfg.display = DisplayConfig(**data["display"])
    if "thermal" in data:
        cfg.thermal = ThermalConfig(**data["thermal"])
    if "background_services" in data:
        cfg.background = BackgroundConfig(**data["background_services"])
    if "ml" in data:
        cfg.ml = MLConfig(**data["ml"])
    if "profiles" in data:
        cfg.profiles = ProfileConfig(**data["profiles"])

    return cfg


CONFIG = load_config()