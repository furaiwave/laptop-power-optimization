import random

import numpy as np

from power_opt.config import load_config
from power_opt.decision import DecisionEngine, profile_from_config
from power_opt.models.predictor import PowerPredictor
from power_opt.models.trainer import ModelTrainer
from power_opt.storage import Storage
from power_opt.types import EpisodeLog


def test_trained_model_is_loaded_and_confident(tmp_path):
    rng = random.Random(1)
    storage = Storage(tmp_path / "db.sqlite")
    engine = DecisionEngine()
    candidates = engine._all_candidates()
    for _ in range(600):
        profile = rng.choice(candidates)
        load = rng.uniform(0, 100)
        storage.insert_episode(
            EpisodeLog(
                profile=profile,
                context_features={"cpu_load": load, "cpu_temp": 50.0},
                outcomes={
                    "avg_power_w": 5 + 0.2 * profile.brightness_pct + 0.1 * load,
                    "performance_score": load / 100,
                    "avg_cpu_temp": 40 + load / 4,
                },
            )
        )

    predictor = PowerPredictor(tmp_path / "models")
    trainer = ModelTrainer(storage, tmp_path / "models")
    assert trainer.retrain_incremental(predictor)
    storage.close()

    assert predictor.is_ready
    assert predictor.confidence > 0.6
    result = predictor.predict(np.array([50.0, 50.0], dtype=np.float32), [], candidates[0])
    assert result.power_w > 0


def test_config_file_and_built_in_profiles_agree(tmp_path):
    missing = load_config(tmp_path / "nothing.toml")
    shipped = load_config("config.toml")

    assert missing.profiles.power_saver == shipped.profiles.power_saver
    assert missing.profiles.cool == shipped.profiles.cool
    assert shipped.safety.min_profile_duration_sec == 30
    assert profile_from_config("performance").brightness_pct == 100
