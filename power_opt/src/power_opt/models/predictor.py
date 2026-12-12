from __future__ import annotations

import joblib
import numpy as np
import logging
from pathlib import Path
from dataclasses import dataclass
from typing import Any

import lightgbm as lgb

from power_opt.types import PowerProfile
from power_opt.config import CONFIG

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class PredictionResult:
    power_w: float
    perf_score: float
    temp_c: float
    confidence: float


class PowerPredictor:
    def __init__(self, model_dir: str | Path = "models"):
        self.model_dir = Path(model_dir)
        self.model_dir.mkdir(parents=True, exist_ok=True)

        self.model_power: lgb.Booster | None = None
        self.model_perf: lgb.Booster | None = None
        self.model_temp: lgb.Booster | None = None
        self.feature_names: list[str] = []
        self._is_ready = False

    def load(self) -> bool:
        try:
            power_path = self.model_dir / "model_power.txt"
            perf_path = self.model_dir / "model_perf.txt"
            temp_path = self.model_dir / "model_temp.txt"
            names_path = self.model_dir / "feature_names.joblib"

            if not all(p.exists() for p in [power_path, perf_path, temp_path, names_path]):
                logger.info("Model files not found")
                return False

            self.model_power = lgb.Booster(model_file=str(power_path))
            self.model_perf = lgb.Booster(model_file=str(perf_path))
            self.model_temp = lgb.Booster(model_file=str(temp_path))
            self.feature_names = joblib.load(names_path)
            self._is_ready = True
            logger.info(f"Models loaded: {len(self.feature_names)} features")
            return True
        except Exception as e:
            logger.error(f"Failed to load models: {e}")
            return False

    def save(self) -> None:
        if not all([self.model_power, self.model_perf, self.model_temp]):
            return
        self.model_power.save_model(str(self.model_dir / "model_power.txt"))
        self.model_perf.save_model(str(self.model_dir / "model_perf.txt"))
        self.model_temp.save_model(str(self.model_dir / "model_temp.txt"))
        import joblib
        joblib.dump(self.feature_names, self.model_dir / "feature_names.joblib")
        logger.info("Models saved")

    @property
    def is_ready(self) -> bool:
        return self._is_ready

    def predict(
        self,
        features: np.ndarray,
        feature_names: list[str],
        profile: PowerProfile,
    ) -> PredictionResult:
        if not self._is_ready:
            return PredictionResult(0.0, 0.5, 50.0, 0.0)

        try:
            profile_features = self._encode_profile(profile)
            full_features = np.concatenate([features, profile_features])
            full_features = full_features.reshape(1, -1)

            power = float(self.model_power.predict(full_features)[0])
            perf = float(self.model_perf.predict(full_features)[0])
            temp = float(self.model_temp.predict(full_features)[0])

            power = max(0.0, power)
            perf = max(0.0, min(1.0, perf))
            temp = max(0.0, temp)

            confidence = self._estimate_confidence(full_features)

            return PredictionResult(
                power_w=power,
                perf_score=perf,
                temp_c=temp,
                confidence=confidence,
            )
        except Exception as e:
            logger.error(f"Prediction error: {e}")
            return PredictionResult(0.0, 0.5, 50.0, 0.0)

    def _encode_profile(self, profile: PowerProfile) -> np.ndarray:
        gov_map = {"powersave": 0, "balanced": 1, "performance": 2}
        return np.array([
            gov_map.get(profile.governor.value, 1),
            profile.epp / 100.0,
            profile.min_freq_ratio,
            profile.max_freq_ratio,
            1.0 if profile.no_turbo else 0.0,
            profile.gpu_power_limit_pct / 100.0,
            profile.gpu_clock_offset_mhz / 200.0,
            profile.brightness_pct / 100.0,
            profile.refresh_rate / 144.0,
        ], dtype=np.float32)

    def _estimate_confidence(self, features: np.ndarray) -> float:
        try:
            if hasattr(self.model_power, "predict_contrib"):
                contrib = self.model_power.predict_contrib(features)
                variance = np.var(contrib)
                return float(1.0 / (1.0 + variance))
        except Exception:
            pass
        return 0.5

    def get_feature_importance(self) -> dict[str, float]:
        if not self._is_ready:
            return {}
        try:
            importance = self.model_power.feature_importance(importance_type="gain")
            all_names = self.feature_names + [
                "profile_governor", "profile_epp", "profile_min_freq",
                "profile_max_freq", "profile_no_turbo", "profile_gpu_limit",
                "profile_gpu_offset", "profile_brightness", "profile_refresh"
            ]
            return dict(zip(all_names, importance.tolist()))
        except Exception:
            return {}