import pytest
from unittest.mock import Mock, MagicMock, patch
import numpy as np

from power_opt.decision import DecisionEngine
from power_opt.features import FeatureWindow
from power_opt.types import TelemetrySample, PowerProfile, AppClass, CpuGovernor, PowerSource, Platform
from power_opt.models.predictor import PowerPredictor, PredictionResult
from power_opt.config import CONFIG


class MockPredictor:
    def __init__(self):
        self.is_ready = True

    def predict(self, features, feature_names, profile):
        return PredictionResult(
            power_w=15.0,
            perf_score=0.8,
            temp_c=50.0,
            confidence=0.9,
        )


@pytest.fixture
def sample_telemetry():
    return TelemetrySample(
        timestamp=time.time(),
        cpu_freq_current_mhz=2000.0,
        cpu_freq_min_mhz=800.0,
        cpu_freq_max_mhz=3200.0,
        cpu_load_pct=30.0,
        cpu_temp_c=45.0,
        cpu_package_power_w=15.0,
        gpu_load_pct=10.0,
        gpu_mem_used_mb=512.0,
        gpu_temp_c=40.0,
        gpu_power_w=5.0,
        battery_pct=80.0,
        battery_power_w=-10.0,
        battery_capacity_wh=50.0,
        ram_used_pct=45.0,
        disk_io_mbps=2.0,
        net_io_mbps=1.0,
        top_processes=[{"pid": 1234, "name": "chrome.exe", "cpu_percent": 15.0, "mem_pct": 5.0}],
        brightness_pct=70.0,
        refresh_rate=60,
        platform=Platform.LINUX,
        power_source=PowerSource.BATTERY,
    )


import time


@pytest.fixture
def decision_engine():
    predictor = MockPredictor()
    engine = DecisionEngine(predictor)
    return engine


def test_feature_window_accumulation(decision_engine, sample_telemetry):
    for _ in range(CONFIG.ml.feature_window_size):
        decision_engine.update(sample_telemetry)

    assert decision_engine.feature_window.is_ready()
    features = decision_engine.feature_window.get_features()

    assert "cpu_load" in features
    assert "cpu_temp" in features
    assert "battery_pct" in features
    assert "app_class_office" in features
    assert features["cpu_load"] == 30.0


def test_heuristic_decide_battery_low(decision_engine, sample_telemetry):
    sample_telemetry.battery_pct = 15.0
    sample_telemetry.power_source = PowerSource.BATTERY

    for _ in range(CONFIG.ml.feature_window_size):
        decision_engine.update(sample_telemetry)

    profile = decision_engine._heuristic_decide()
    assert profile.governor == CpuGovernor.POWERSAVE
    assert profile.epp == 100


def test_heuristic_decide_high_temp(decision_engine, sample_telemetry):
    sample_telemetry.cpu_temp_c = 85.0

    for _ in range(CONFIG.ml.feature_window_size):
        decision_engine.update(sample_telemetry)

    profile = decision_engine._heuristic_decide()
    assert profile.governor == CpuGovernor.POWERSAVE


def test_heuristic_decide_game(decision_engine, sample_telemetry):
    sample_telemetry.top_processes = [{"pid": 1234, "name": "cs2.exe", "cpu_percent": 80.0, "mem_pct": 10.0}]
    sample_telemetry.cpu_load_pct = 80.0
    sample_telemetry.gpu_load_pct = 90.0

    for _ in range(CONFIG.ml.feature_window_size):
        decision_engine.update(sample_telemetry)

    profile = decision_engine._heuristic_decide()
    assert profile.governor == CpuGovernor.PERFORMANCE


def test_heuristic_decide_video(decision_engine, sample_telemetry):
    sample_telemetry.top_processes = [{"pid": 1234, "name": "mpv.exe", "cpu_percent": 20.0, "mem_pct": 5.0}]
    sample_telemetry.gpu_load_pct = 40.0

    for _ in range(CONFIG.ml.feature_window_size):
        decision_engine.update(sample_telemetry)

    profile = decision_engine._heuristic_decide()
    assert profile.gpu_power_limit_pct == 70


def test_ml_decide_uses_predictor(decision_engine, sample_telemetry):
    for _ in range(CONFIG.ml.feature_window_size):
        decision_engine.update(sample_telemetry)

    profile = decision_engine.decide("balanced")
    assert profile is not None
    assert profile.governor in [CpuGovernor.POWERSAVE, CpuGovernor.BALANCED, CpuGovernor.PERFORMANCE]


def test_should_decide_timing(decision_engine, sample_telemetry):
    for _ in range(CONFIG.ml.feature_window_size):
        decision_engine.update(sample_telemetry)

    assert decision_engine.should_decide() is True

    decision_engine._last_decision_time = time.time()
    assert decision_engine.should_decide() is False


def test_exploration_rate(decision_engine, sample_telemetry):
    decision_engine.set_exploration_rate(1.0)
    assert decision_engine.get_exploration_rate() == 1.0

    decision_engine.set_exploration_rate(0.0)
    assert decision_engine.get_exploration_rate() == 0.0


def test_pareto_filter(decision_engine):
    from power_opt.decision import CandidateProfile

    candidates = [
        CandidateProfile(PowerProfile(governor=CpuGovernor.POWERSAVE), 10.0, 0.5, 40.0, 0.9),
        CandidateProfile(PowerProfile(governor=CpuGovernor.BALANCED), 15.0, 0.7, 50.0, 0.9),
        CandidateProfile(PowerProfile(governor=CpuGovernor.PERFORMANCE), 25.0, 0.9, 70.0, 0.9),
        CandidateProfile(PowerProfile(governor=CpuGovernor.PERFORMANCE), 30.0, 0.8, 75.0, 0.9),
    ]

    pareto = decision_engine._pareto_filter(candidates)
    assert len(pareto) == 3
    assert pareto[-1].predicted_power == 30.0


def test_safety_check(decision_engine, sample_telemetry):
    sample_telemetry.cpu_temp_c = 85.0

    for _ in range(CONFIG.ml.feature_window_size):
        decision_engine.update(sample_telemetry)

    unsafe_profile = PowerProfile(governor=CpuGovernor.PERFORMANCE, max_freq_ratio=1.0)
    assert decision_engine._is_safe(unsafe_profile) is False

    safe_profile = PowerProfile(governor=CpuGovernor.POWERSAVE, max_freq_ratio=0.5)
    assert decision_engine._is_safe(safe_profile) is True