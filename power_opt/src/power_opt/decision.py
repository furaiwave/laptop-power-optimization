from __future__ import annotations

import random
import time
import logging
from typing import Any
from dataclasses import dataclass


from power_opt.types import (
    PowerProfile,
    TelemetrySample,
    AppClass,
    CpuGovernor,
)
from power_opt.config import CONFIG
from power_opt.features import FeatureWindow, create_feature_vector, get_feature_names
from power_opt.classifier import classify_app_class
from power_opt.models.predictor import PowerPredictor

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class CandidateProfile:
    profile: PowerProfile
    predicted_power: float
    predicted_perf: float
    predicted_temp: float
    confidence: float


PROFILE_NAMES = ("balanced", "power_saver", "performance", "cool", "video", "compile")


def profile_from_config(name: str) -> PowerProfile:
    cfg = getattr(CONFIG.profiles, name, {})
    return PowerProfile(
        governor=CpuGovernor(cfg.get("cpu_governor", "balanced")),
        epp=cfg.get("cpu_epp", 50),
        min_freq_ratio=cfg.get("min_freq_ratio", 0.3),
        max_freq_ratio=cfg.get("max_freq_ratio", 1.0),
        no_turbo=cfg.get("no_turbo", False),
        gpu_power_limit_pct=cfg.get("gpu_power_limit", 80),
        gpu_clock_offset_mhz=cfg.get("gpu_clock_offset", 0),
        brightness_pct=cfg.get("brightness", 70),
        refresh_rate=cfg.get("refresh_rate", 60),
    )


class DecisionEngine:
    def __init__(self, predictor: PowerPredictor | None = None):
        self.predictor = predictor
        self.feature_window = FeatureWindow(CONFIG.ml.feature_window_size)
        self._last_decision_time = 0.0
        self._last_profile: PowerProfile | None = None
        self._exploration_rate = CONFIG.ml.exploration_rate
        self._confidence_threshold = CONFIG.ml.confidence_threshold

    def update(self, sample: TelemetrySample) -> None:
        self.feature_window.add(sample)

    def should_decide(self) -> bool:
        now = time.time()
        return (
            self.feature_window.is_ready() and
            now - self._last_decision_time >= CONFIG.daemon.decision_interval_sec
        )

    def decide(self, user_policy: str = "balanced") -> PowerProfile | None:
        if not self.feature_window.is_ready():
            return None

        self._last_decision_time = time.time()

        if self.predictor and self.predictor.is_ready and random.random() > self._exploration_rate:
            profile = self._ml_decide(user_policy)
        elif CONFIG.ml.explore_random and random.random() < self._exploration_rate:
            profile = random.choice(self._all_candidates())
        else:
            profile = self._heuristic_decide()

        if profile and not self._is_safe(profile):
            logger.debug("Selected profile is outside the safety limits, limiting it")
            profile = self._make_safe(profile)

        self._last_profile = profile
        return profile

    def _ml_decide(self, user_policy: str) -> PowerProfile | None:
        features = create_feature_vector(self.feature_window)
        feature_names = get_feature_names(self.feature_window)

        candidates = self._generate_candidates()
        if not candidates:
            return self._heuristic_decide()

        scored = []
        for profile in candidates:
            try:
                pred = self.predictor.predict(features, feature_names, profile)
                if pred.confidence >= self._confidence_threshold:
                    scored.append(CandidateProfile(
                        profile=profile,
                        predicted_power=pred.power_w,
                        predicted_perf=pred.perf_score,
                        predicted_temp=pred.temp_c,
                        confidence=pred.confidence,
                    ))
            except Exception as e:
                logger.warning(f"Prediction failed for profile: {e}")

        if not scored:
            return self._heuristic_decide()

        pareto = self._pareto_filter(scored)
        selected = self._select_by_policy(pareto, user_policy)
        return selected.profile if selected else self._heuristic_decide()

    def _heuristic_decide(self) -> PowerProfile:
        latest = self.feature_window.samples[-1]
        app_class = classify_app_class(latest)
        battery_pct = latest.battery_pct
        is_ac = latest.power_source.value == "ac"
        cpu_temp = latest.cpu_temp_c

        if not is_ac and battery_pct < 20:
            return self._profile_from_config("power_saver")
        if not is_ac and battery_pct < 40:
            return self._profile_from_config("balanced")

        if cpu_temp > 80:
            return self._profile_from_config("cool")

        match app_class:
            case AppClass.GAME:
                return self._profile_from_config("performance")
            case AppClass.VIDEO:
                return self._profile_from_config("video")
            case AppClass.COMPILE:
                return self._profile_from_config("compile")
            case AppClass.OFFICE:
                return self._profile_from_config("balanced")
            case AppClass.IDLE:
                return self._profile_from_config("power_saver")
            case _:
                return self._profile_from_config("balanced")

    def _profile_from_config(self, name: str) -> PowerProfile:
        return profile_from_config(name)

    def _all_candidates(self) -> list[PowerProfile]:
        return [
            PowerProfile(
                governor=CpuGovernor(gov),
                epp=epp,
                min_freq_ratio=CONFIG.cpu.min_freq_ratio,
                max_freq_ratio=CONFIG.cpu.max_freq_ratio,
                no_turbo=False,
                gpu_power_limit_pct=gpu_limit,
                gpu_clock_offset_mhz=0,
                brightness_pct=brightness,
                refresh_rate=refresh,
            )
            for gov in CONFIG.cpu.governors
            for epp in CONFIG.cpu.epp_values
            for gpu_limit in CONFIG.gpu.power_limit_pcts
            for brightness in CONFIG.display.brightness_levels
            for refresh in CONFIG.display.refresh_rates
        ]

    def _generate_candidates(self) -> list[PowerProfile]:
        candidates = self._all_candidates()
        # a random subset: the first hundred would all be the same governor and EPP
        return random.sample(candidates, min(100, len(candidates)))

    def _pareto_filter(self, candidates: list[CandidateProfile]) -> list[CandidateProfile]:
        pareto = []
        for c in candidates:
            dominated = False
            for other in candidates:
                if (other.predicted_power <= c.predicted_power and
                    other.predicted_perf >= c.predicted_perf and
                    other.predicted_temp <= c.predicted_temp and
                    (other.predicted_power < c.predicted_power or
                     other.predicted_perf > c.predicted_perf or
                     other.predicted_temp < c.predicted_temp)):
                    dominated = True
                    break
            if not dominated:
                pareto.append(c)
        return pareto

    def _select_by_policy(self, pareto: list[CandidateProfile], policy: str) -> CandidateProfile | None:
        if not pareto:
            return None

        match policy:
            case "max_battery":
                return min(pareto, key=lambda c: c.predicted_power)
            case "max_perf":
                return max(pareto, key=lambda c: c.predicted_perf)
            case "cool":
                return min(pareto, key=lambda c: c.predicted_temp)
            case _:
                return min(pareto, key=lambda c: c.predicted_power / max(c.predicted_perf, 0.01))

    def _is_safe(self, profile: PowerProfile) -> bool:
        latest = self.feature_window.samples[-1] if self.feature_window.samples else None
        if not latest:
            return True

        if latest.cpu_temp_c > CONFIG.safety.cpu_temp_warn_c:
            if profile.governor == CpuGovernor.PERFORMANCE:
                return False
            if profile.max_freq_ratio > 0.8:
                return False

        if latest.gpu_temp_c > CONFIG.safety.gpu_temp_warn_c:
            if profile.gpu_power_limit_pct > 80:
                return False

        if latest.power_source.value == "battery":
            if profile.brightness_pct > 80:
                return False

        return True

    def _make_safe(self, profile: PowerProfile) -> PowerProfile:
        """Limit only what is unsafe right now and keep the rest of the choice."""
        latest = self.feature_window.samples[-1]
        changes: dict[str, Any] = {}
        if latest.cpu_temp_c > CONFIG.safety.cpu_temp_warn_c:
            if profile.governor == CpuGovernor.PERFORMANCE:
                changes["governor"] = CpuGovernor.BALANCED
            changes["max_freq_ratio"] = min(profile.max_freq_ratio, 0.8)
        if latest.gpu_temp_c > CONFIG.safety.gpu_temp_warn_c:
            changes["gpu_power_limit_pct"] = min(profile.gpu_power_limit_pct, 80)
        if latest.power_source.value == "battery":
            changes["brightness_pct"] = min(profile.brightness_pct, 80)
        return profile.model_copy(update=changes)

    def set_exploration_rate(self, rate: float) -> None:
        self._exploration_rate = max(0.0, min(1.0, rate))

    def get_exploration_rate(self) -> float:
        return self._exploration_rate