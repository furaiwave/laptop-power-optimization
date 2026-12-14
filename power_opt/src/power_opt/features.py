from __future__ import annotations

import time
import numpy as np
from collections import deque
from dataclasses import dataclass, field

from power_opt.types import TelemetrySample, AppClass
from power_opt.classifier import classify_app_class
from power_opt.config import CONFIG


@dataclass(slots=True)
class FeatureWindow:
    size: int
    samples: deque = field(default_factory=deque)

    def add(self, sample: TelemetrySample) -> None:
        self.samples.append(sample)
        while len(self.samples) > self.size:
            self.samples.popleft()

    def is_ready(self) -> bool:
        return len(self.samples) >= self.size

    def get_features(self) -> dict[str, float]:
        if not self.samples:
            return {}

        samples = list(self.samples)  # the collector thread keeps adding
        latest = samples[-1]
        features = {}

        features["cpu_load"] = latest.cpu_load_pct
        features["cpu_temp"] = latest.cpu_temp_c
        features["cpu_freq_ratio"] = (
            latest.cpu_freq_current_mhz / latest.cpu_freq_max_mhz
            if latest.cpu_freq_max_mhz > 0 else 0.5
        )
        features["gpu_load"] = latest.gpu_load_pct
        features["gpu_temp"] = latest.gpu_temp_c
        features["battery_pct"] = latest.battery_pct
        features["battery_power"] = latest.battery_power_w
        features["ram_pct"] = latest.ram_used_pct

        features["is_ac"] = 1.0 if latest.power_source.value == "ac" else 0.0
        features["hour_of_day"] = time.localtime(latest.timestamp).tm_hour / 24.0
        features["brightness"] = latest.brightness_pct / 100.0
        features["refresh_rate"] = latest.refresh_rate / 144.0

        if len(samples) >= 3:
            cpu_loads = [s.cpu_load_pct for s in samples]
            cpu_temps = [s.cpu_temp_c for s in samples]
            battery_pcts = [s.battery_pct for s in samples]
            freq_ratios = [
                s.cpu_freq_current_mhz / s.cpu_freq_max_mhz
                for s in samples if s.cpu_freq_max_mhz > 0
            ]

            features["cpu_load_ewma"] = self._ewma(cpu_loads, 0.3)
            features["cpu_temp_slope"] = self._slope(cpu_temps)
            # slope is per sample; turn it into percent per hour
            span = samples[-1].timestamp - samples[0].timestamp
            step = span / (len(samples) - 1)
            if step <= 0:
                step = CONFIG.daemon.collect_interval_sec
            features["battery_drain_rate"] = -self._slope(battery_pcts) / step * 3600
            features["freq_stability"] = 1.0 - np.std(freq_ratios) if freq_ratios else 0.5
        else:
            features["cpu_load_ewma"] = latest.cpu_load_pct
            features["cpu_temp_slope"] = 0.0
            features["battery_drain_rate"] = 0.0
            features["freq_stability"] = 0.5

        app_class = classify_app_class(latest)
        features["app_class_office"] = 1.0 if app_class == AppClass.OFFICE else 0.0
        features["app_class_video"] = 1.0 if app_class == AppClass.VIDEO else 0.0
        features["app_class_compile"] = 1.0 if app_class == AppClass.COMPILE else 0.0
        features["app_class_game"] = 1.0 if app_class == AppClass.GAME else 0.0
        features["app_class_idle"] = 1.0 if app_class == AppClass.IDLE else 0.0

        top_proc = latest.top_processes[0]["name"].lower() if latest.top_processes else "none"
        features["top_proc_is_browser"] = 1.0 if any(b in top_proc for b in ["chrome", "firefox", "edge", "brave"]) else 0.0
        features["top_proc_is_editor"] = 1.0 if any(e in top_proc for e in ["code", "vim", "nvim", "idea", "pycharm"]) else 0.0
        features["top_proc_is_terminal"] = 1.0 if any(t in top_proc for t in ["terminal", "cmd", "powershell", "bash", "zsh"]) else 0.0

        return features

    @staticmethod
    def _ewma(values: list[float], alpha: float) -> float:
        if not values:
            return 0.0
        result = values[0]
        for v in values[1:]:
            result = alpha * v + (1 - alpha) * result
        return result

    @staticmethod
    def _slope(values: list[float]) -> float:
        if len(values) < 2:
            return 0.0
        x = np.arange(len(values))
        y = np.array(values)
        return float(np.polyfit(x, y, 1)[0])


def create_feature_vector(window: FeatureWindow) -> np.ndarray:
    features = window.get_features()
    feature_names = sorted(features.keys())
    return np.array([features[name] for name in feature_names], dtype=np.float32)


def get_feature_names(window: FeatureWindow) -> list[str]:
    features = window.get_features()
    return sorted(features.keys())