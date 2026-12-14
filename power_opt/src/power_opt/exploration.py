from __future__ import annotations

import random
import time
import logging
from dataclasses import dataclass

from power_opt.types import PowerProfile, EpisodeLog, TelemetrySample
from power_opt.config import CONFIG
from power_opt.decision import DecisionEngine
from power_opt.storage import Storage

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ExplorationConfig:
    rate: float = 0.3
    min_duration_sec: float = 60.0
    max_duration_sec: float = 300.0


class ExplorationPolicy:
    def __init__(self, decision_engine: DecisionEngine, config: ExplorationConfig | None = None):
        self.decision_engine = decision_engine
        self.config = config or ExplorationConfig()
        self._current_profile: PowerProfile | None = None
        self._profile_start_time = 0.0
        self._episode_samples: list[TelemetrySample] = []
        self._in_episode = False
        self._context: dict[str, float] = {}

    def select_profile(self) -> PowerProfile:
        if random.random() < self.config.rate:
            return self._random_profile()
        else:
            return self.decision_engine._heuristic_decide()

    def _random_profile(self) -> PowerProfile:
        gov = random.choice(CONFIG.cpu.governors)
        epp = random.choice(CONFIG.cpu.epp_values)
        gpu_limit = random.choice(CONFIG.gpu.power_limit_pcts)
        brightness = random.choice(CONFIG.display.brightness_levels)
        refresh = random.choice(CONFIG.display.refresh_rates)

        return PowerProfile(
            governor=gov,
            epp=epp,
            min_freq_ratio=CONFIG.cpu.min_freq_ratio,
            max_freq_ratio=CONFIG.cpu.max_freq_ratio,
            no_turbo=random.choice(CONFIG.cpu.no_turbo_options),
            gpu_power_limit_pct=gpu_limit,
            gpu_clock_offset_mhz=random.choice(CONFIG.gpu.clock_offsets_mhz),
            brightness_pct=brightness,
            refresh_rate=refresh,
        )

    def start_episode(self, profile: PowerProfile) -> None:
        self._current_profile = profile
        self._profile_start_time = time.time()
        self._episode_samples = []
        self._in_episode = True
        # the situation the profile was chosen in, not the one it produced
        self._context = self.decision_engine.feature_window.get_features()
        logger.info(f"Started exploration episode with profile: {profile.governor.value}")

    def add_sample(self, sample: TelemetrySample) -> None:
        if self._in_episode:
            self._episode_samples.append(sample)

    def should_end_episode(self) -> bool:
        if not self._in_episode or not self._current_profile:
            return False

        elapsed = time.time() - self._profile_start_time
        return elapsed >= self.config.min_duration_sec

    def end_episode(self) -> EpisodeLog | None:
        if not self._in_episode or not self._current_profile or not self._episode_samples:
            self._in_episode = False
            return None

        elapsed = time.time() - self._profile_start_time
        if elapsed < self.config.min_duration_sec:
            self._in_episode = False
            return None

        outcomes = self._compute_outcomes()

        episode = EpisodeLog(
            profile=self._current_profile,
            context_features=self._context,
            outcomes=outcomes,
            timestamp=self._profile_start_time,
            duration_sec=elapsed,
            stability_ok=True,
        )

        self._in_episode = False
        self._current_profile = None
        self._episode_samples = []

        logger.info(f"Episode ended: power={outcomes['avg_power_w']:.1f}W, "
                   f"perf={outcomes['performance_score']:.2f}, temp={outcomes['avg_cpu_temp']:.1f}C")
        return episode

    def _compute_outcomes(self) -> dict[str, float]:
        if not self._episode_samples:
            return {"avg_power_w": 0.0, "performance_score": 0.5, "avg_cpu_temp": 50.0, "max_cpu_temp": 50.0}

        samples = self._episode_samples
        # on battery the discharge rate measures the whole machine; Windows has no CPU counter
        if all(s.power_source.value == "battery" and s.battery_power_w > 0 for s in samples):
            avg_power = sum(s.battery_power_w for s in samples) / len(samples)
        else:
            avg_power = sum(s.cpu_package_power_w + s.gpu_power_w for s in samples) / len(samples)
        avg_temp = sum(s.cpu_temp_c for s in samples) / len(samples)
        max_temp = max(s.cpu_temp_c for s in samples)

        perf_score = self._estimate_performance(samples)

        return {
            "avg_power_w": avg_power,
            "performance_score": perf_score,
            "avg_cpu_temp": avg_temp,
            "max_cpu_temp": max_temp,
        }

    def _estimate_performance(self, samples: list[TelemetrySample]) -> float:
        if not samples:
            return 0.5

        cpu_loads = [s.cpu_load_pct for s in samples]
        avg_load = sum(cpu_loads) / len(cpu_loads)

        freq_ratios = [
            s.cpu_freq_current_mhz / s.cpu_freq_max_mhz
            for s in samples if s.cpu_freq_max_mhz > 0
        ]
        avg_freq_ratio = sum(freq_ratios) / len(freq_ratios) if freq_ratios else 0.5

        return min(1.0, (avg_load / 100.0) * 0.5 + avg_freq_ratio * 0.5)


class EpisodeLogger:
    def __init__(self, storage: Storage):
        self.storage = storage

    def log_episode(self, episode: EpisodeLog) -> int:
        return self.storage.insert_episode(episode)