from __future__ import annotations

import time
import signal
import logging
import threading
from pathlib import Path
from typing import Any

from power_opt.config import load_config, use_config
from power_opt.storage import Storage
from power_opt.collector import create_collector
from power_opt.actuator import Actuator
from power_opt.decision import DecisionEngine
from power_opt.exploration import ExplorationPolicy, EpisodeLogger
from power_opt.models.predictor import PowerPredictor
from power_opt.models.trainer import ModelTrainer
from power_opt.types import PowerProfile, ApplyStatus

logger = logging.getLogger(__name__)


def state_path_for(db_path: str) -> Path:
    """Where the settings from before the last change are kept for `power-opt rollback`."""
    return Path(db_path).with_name("previous_settings.json")


class PowerOptDaemon:
    def __init__(self, config_path: str | Path = "config.toml"):
        self.config = load_config(config_path)
        use_config(self.config)
        self._setup_logging()

        self.storage = Storage(self.config.daemon.db_path)
        self.collector = create_collector(self.storage, self.config.daemon.collect_interval_sec)
        self.actuator = Actuator(self.config.safety, state_path_for(self.config.daemon.db_path))
        self.predictor = PowerPredictor(self.config.daemon.model_dir)
        self.predictor.load()

        self.decision_engine = DecisionEngine(self.predictor)
        self.exploration = ExplorationPolicy(self.decision_engine)
        self.episode_logger = EpisodeLogger(self.storage)
        self.trainer = ModelTrainer(self.storage, self.config.daemon.model_dir)

        self._running = False
        self._stop_event = threading.Event()
        self._main_thread: threading.Thread | None = None
        self._trainer_thread: threading.Thread | None = None
        self._last_retrain = 0.0
        self._current_episode_profile: PowerProfile | None = None

        self.collector.add_callback(self._on_telemetry)

    def _setup_logging(self) -> None:
        level = getattr(logging, self.config.daemon.log_level.upper(), logging.INFO)
        logging.basicConfig(
            level=level,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%H:%M:%S",
        )

    def start(self) -> None:
        if self._running:
            return

        self._running = True
        self._stop_event.clear()
        self.collector.start()

        self._main_thread = threading.Thread(target=self._main_loop, daemon=True, name="PowerOptMain")
        self._main_thread.start()

        self._trainer_thread = threading.Thread(target=self._trainer_loop, daemon=True, name="PowerOptTrainer")
        self._trainer_thread.start()

        logger.info("PowerOpt daemon started")

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self._stop_event.set()
        self.collector.stop()

        if self._main_thread:
            self._main_thread.join(timeout=10.0)
        if self._trainer_thread:
            self._trainer_thread.join(timeout=10.0)

        self.storage.close()
        logger.info("PowerOpt daemon stopped")

    def _main_loop(self) -> None:
        while self._running:
            try:
                if self.decision_engine.should_decide():
                    self._make_decision()

                if self.exploration.should_end_episode():
                    episode = self.exploration.end_episode()
                    if episode:
                        self.episode_logger.log_episode(episode)

                self._stop_event.wait(1.0)
            except Exception as e:
                logger.error(f"Main loop error: {e}")
                self._stop_event.wait(5.0)

    def _trainer_loop(self) -> None:
        while self._running:
            try:
                now = time.time()
                if now - self._last_retrain >= self.config.ml.retrain_interval_hours * 3600:
                    if self.trainer.retrain_incremental(self.predictor):
                        self._last_retrain = now
                self._stop_event.wait(300.0)
            except Exception as e:
                logger.error(f"Trainer loop error: {e}")
                self._stop_event.wait(60.0)

    def _on_telemetry(self, sample) -> None:
        self.decision_engine.update(sample)
        self.exploration.add_sample(sample)

    def _make_decision(self) -> None:
        profile = self.decision_engine.decide("balanced")
        if not profile:
            return

        if self.exploration._in_episode and self.exploration.should_end_episode():
            episode = self.exploration.end_episode()
            if episode:
                self.episode_logger.log_episode(episode)

        result = self.actuator.apply(profile)
        if result.status != ApplyStatus.SKIPPED:
            self.storage.insert_applied_profile(
                profile, result.status.value, result.error, result.snapshot
            )

        if result.success:
            # a profile that simply stays in place is worth learning from as well
            changed = result.status == ApplyStatus.SUCCESS
            if changed or not self.exploration._in_episode:
                self.exploration.start_episode(profile)
                self._current_episode_profile = profile
        elif result.rolled_back:
            logger.warning(f"Profile rolled back: {result.error}")

    def get_status(self) -> dict[str, Any]:
        stats = self.storage.get_stats()
        return {
            "running": self._running,
            "collector_alive": self.collector._thread.is_alive() if self.collector._thread else False,
            "last_profile": self.actuator.last_profile.to_dict() if self.actuator.last_profile else None,
            "consecutive_failures": self.actuator.consecutive_failures,
            "exploration_rate": self.decision_engine.get_exploration_rate(),
            "model_ready": self.predictor.is_ready,
            "storage": stats,
        }

    def force_retrain(self) -> bool:
        return self.trainer.train()

    def set_policy(self, policy: str) -> None:
        pass


def run_daemon(config_path: str = "config.toml") -> PowerOptDaemon:
    daemon = PowerOptDaemon(config_path)

    def signal_handler(signum, frame):
        logger.info(f"Received signal {signum}, shutting down...")
        daemon.stop()

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    daemon.start()

    try:
        while daemon._running:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        daemon.stop()

    return daemon