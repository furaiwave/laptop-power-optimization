from __future__ import annotations

import joblib
import numpy as np
import logging
from pathlib import Path
from typing import Any

import lightgbm as lgb
from sklearn.model_selection import train_test_split
from sklearn.metrics import mean_absolute_error, r2_score

from power_opt.storage import Storage
from power_opt.types import EpisodeLog
from power_opt.models.predictor import PowerPredictor
from power_opt.config import CONFIG

logger = logging.getLogger(__name__)


class ModelTrainer:
    def __init__(self, storage: Storage, model_dir: str | Path = "models"):
        self.storage = storage
        self.model_dir = Path(model_dir)
        self.model_dir.mkdir(parents=True, exist_ok=True)

    def train(self, min_episodes: int | None = None) -> bool:
        min_episodes = min_episodes or CONFIG.ml.min_episodes_for_training
        episodes = self.storage.get_episodes_for_training()

        if len(episodes) < min_episodes:
            logger.warning(f"Not enough episodes: {len(episodes)} < {min_episodes}")
            return False

        logger.info(f"Training on {len(episodes)} episodes")

        X, y_power, y_perf, y_temp = self._prepare_data(episodes)

        if len(X) < 10:
            logger.warning("Too few samples after preparation")
            return False

        X_train, X_val, y_p_train, y_p_val = train_test_split(X, y_power, test_size=0.2, random_state=42)
        _, _, y_f_train, y_f_val = train_test_split(X, y_perf, test_size=0.2, random_state=42)
        _, _, y_t_train, y_t_val = train_test_split(X, y_temp, test_size=0.2, random_state=42)

        params = {
            "objective": "regression",
            "metric": "mae",
            "boosting_type": "gbdt",
            "num_leaves": 31,
            "learning_rate": 0.05,
            "feature_fraction": 0.8,
            "bagging_fraction": 0.8,
            "bagging_freq": 5,
            "verbose": -1,
            "n_estimators": 200,
            "early_stopping_rounds": 20,
        }

        logger.info("Training power model...")
        model_power = self._train_model(params, X_train, y_p_train, X_val, y_p_val)

        logger.info("Training performance model...")
        model_perf = self._train_model(params, X_train, y_f_train, X_val, y_f_val)

        logger.info("Training temperature model...")
        model_temp = self._train_model(params, X_train, y_t_train, X_val, y_t_val)

        feature_names = self._get_feature_names(episodes[0])

        predictor = PowerPredictor(self.model_dir)
        predictor.model_power = model_power
        predictor.model_perf = model_perf
        predictor.model_temp = model_temp
        predictor.feature_names = feature_names
        predictor._is_ready = True
        predictor.save()

        self._log_metrics(model_power, X_val, y_p_val, "power")
        self._log_metrics(model_perf, X_val, y_f_val, "perf")
        self._log_metrics(model_temp, X_val, y_t_val, "temp")

        logger.info("Training complete")
        return True

    def _prepare_data(self, episodes: list[EpisodeLog]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        X_list = []
        y_power_list = []
        y_perf_list = []
        y_temp_list = []

        for ep in episodes:
            try:
                context_features = ep.context_features
                profile = ep.profile
                outcomes = ep.outcomes

                profile_vec = self._encode_profile(profile)
                context_vec = np.array([context_features.get(k, 0.0) for k in sorted(context_features.keys())])

                full_vec = np.concatenate([context_vec, profile_vec])

                X_list.append(full_vec)
                y_power_list.append(outcomes.get("avg_power_w", 0.0))
                y_perf_list.append(outcomes.get("performance_score", 0.5))
                y_temp_list.append(outcomes.get("avg_cpu_temp", 50.0))
            except Exception as e:
                logger.warning(f"Skipping episode: {e}")
                continue

        return (
            np.array(X_list, dtype=np.float32),
            np.array(y_power_list, dtype=np.float32),
            np.array(y_perf_list, dtype=np.float32),
            np.array(y_temp_list, dtype=np.float32),
        )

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

    def _get_feature_names(self, episode: EpisodeLog) -> list[str]:
        context_names = sorted(episode.context_features.keys())
        profile_names = [
            "profile_governor", "profile_epp", "profile_min_freq",
            "profile_max_freq", "profile_no_turbo", "profile_gpu_limit",
            "profile_gpu_offset", "profile_brightness", "profile_refresh"
        ]
        return context_names + profile_names

    def _train_model(
        self,
        params: dict,
        X_train: np.ndarray,
        y_train: np.ndarray,
        X_val: np.ndarray,
        y_val: np.ndarray,
    ) -> lgb.Booster:
        train_data = lgb.Dataset(X_train, label=y_train)
        val_data = lgb.Dataset(X_val, label=y_val, reference=train_data)

        model = lgb.train(
            params,
            train_data,
            valid_sets=[val_data],
            callbacks=[lgb.early_stopping(20), lgb.log_evaluation(0)],
        )
        return model

    def _log_metrics(self, model: lgb.Booster, X_val: np.ndarray, y_val: np.ndarray, name: str) -> None:
        y_pred = model.predict(X_val, num_iteration=model.best_iteration)
        mae = mean_absolute_error(y_val, y_pred)
        r2 = r2_score(y_val, y_pred)
        logger.info(f"{name} model: MAE={mae:.4f}, R2={r2:.4f}")

    def retrain_incremental(self, predictor: PowerPredictor) -> bool:
        episodes = self.storage.get_episodes_for_training(limit=CONFIG.ml.min_episodes_for_training * 2)
        if len(episodes) < CONFIG.ml.min_episodes_for_training:
            return False

        X, y_power, y_perf, y_temp = self._prepare_data(episodes)

        if predictor.model_power is None:
            return self.train()

        try:
            predictor.model_power = lgb.train(
                {"objective": "regression", "metric": "mae", "verbose": -1},
                lgb.Dataset(X, label=y_power),
                init_model=predictor.model_power,
            )
            predictor.model_perf = lgb.train(
                {"objective": "regression", "metric": "mae", "verbose": -1},
                lgb.Dataset(X, label=y_perf),
                init_model=predictor.model_perf,
            )
            predictor.model_temp = lgb.train(
                {"objective": "regression", "metric": "mae", "verbose": -1},
                lgb.Dataset(X, label=y_temp),
                init_model=predictor.model_temp,
            )
            predictor.save()
            logger.info("Incremental retrain complete")
            return True
        except Exception as e:
            logger.error(f"Incremental retrain failed: {e}")
            return False