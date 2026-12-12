import pytest
from unittest.mock import Mock, MagicMock, patch
import time

from power_opt.actuator import Actuator
from power_opt.types import PowerProfile, ApplyResult, ApplyStatus, SystemSnapshot, CpuGovernor
from power_opt.config import SafetyConfig


class MockPlatform:
    def __init__(self):
        self.apply_calls = []
        self.snapshots = []
        self.rollback_called = False
        self.validate_result = (True, None)

    def capture_snapshot(self) -> SystemSnapshot:
        snap = SystemSnapshot(
            timestamp=time.time(),
            cpu_governor="balanced",
            cpu_min_freq_mhz=800,
            cpu_max_freq_mhz=3200,
            cpu_epp=50,
            gpu_power_limit_pct=80,
            brightness_pct=70,
            fan_curve=[],
            enabled_services=[],
        )
        self.snapshots.append(snap)
        return snap

    def apply_cpu_governor(self, governor: CpuGovernor) -> bool:
        self.apply_calls.append(("cpu_governor", governor))
        return True

    def apply_cpu_freq_limits(self, min_ratio: float, max_ratio: float) -> bool:
        self.apply_calls.append(("cpu_freq_limits", (min_ratio, max_ratio)))
        return True

    def apply_cpu_epp(self, epp: int) -> bool:
        self.apply_calls.append(("cpu_epp", epp))
        return True

    def apply_cpu_no_turbo(self, enabled: bool) -> bool:
        self.apply_calls.append(("cpu_no_turbo", enabled))
        return True

    def apply_gpu_power_limit(self, limit_pct: int) -> bool:
        self.apply_calls.append(("gpu_power_limit", limit_pct))
        return True

    def apply_gpu_clock_offset(self, offset_mhz: int) -> bool:
        self.apply_calls.append(("gpu_clock_offset", offset_mhz))
        return True

    def apply_display_brightness(self, brightness_pct: int) -> bool:
        self.apply_calls.append(("display_brightness", brightness_pct))
        return True

    def apply_display_refresh_rate(self, rate: int) -> bool:
        self.apply_calls.append(("display_refresh_rate", rate))
        return True

    def apply_fan_curve(self, curve: list[tuple[int, int]]) -> bool:
        self.apply_calls.append(("fan_curve", curve))
        return True

    def manage_background_services(self, disable: list[str]) -> bool:
        self.apply_calls.append(("background_services", disable))
        return True

    def validate_stability(self, snapshot: SystemSnapshot) -> tuple[bool, str | None]:
        return self.validate_result

    def rollback(self, snapshot: SystemSnapshot) -> bool:
        self.rollback_called = True
        return True


@pytest.fixture
def mock_platform():
    return MockPlatform()


@pytest.fixture
def actuator(mock_platform):
    with patch("power_opt.actuator.get_platform_interface", return_value=mock_platform):
        safety = SafetyConfig(min_profile_duration_sec=0)
        act = Actuator(safety)
        yield act


def test_successful_apply(actuator, mock_platform):
    profile = PowerProfile(
        governor=CpuGovernor.PERFORMANCE,
        epp=0,
        gpu_power_limit_pct=100,
        brightness_pct=100,
    )

    result = actuator.apply(profile)

    assert result.success is True
    assert result.status == ApplyStatus.SUCCESS
    assert result.rolled_back is False
    assert len(mock_platform.apply_calls) > 0
    assert not mock_platform.rollback_called


def test_rollback_on_validation_failure(actuator, mock_platform):
    mock_platform.validate_result = (False, "Temperature too high")

    profile = PowerProfile(
        governor=CpuGovernor.PERFORMANCE,
        epp=0,
        gpu_power_limit_pct=100,
        brightness_pct=100,
    )

    result = actuator.apply(profile)

    assert result.success is False
    assert result.status == ApplyStatus.ROLLED_BACK
    assert result.rolled_back is True
    assert mock_platform.rollback_called


def test_rollback_on_apply_failure(actuator, mock_platform):
    def fail_gpu_limit(limit):
        return False

    mock_platform.apply_gpu_power_limit = fail_gpu_limit

    profile = PowerProfile(
        governor=CpuGovernor.PERFORMANCE,
        epp=0,
        gpu_power_limit_pct=100,
        brightness_pct=100,
    )

    result = actuator.apply(profile)

    assert result.success is False
    assert result.status == ApplyStatus.FAILED
    assert result.rolled_back is True
    assert mock_platform.rollback_called


def test_skip_unchanged_profile(actuator, mock_platform):
    profile = PowerProfile(
        governor=CpuGovernor.BALANCED,
        epp=50,
        gpu_power_limit_pct=80,
        brightness_pct=70,
    )

    result1 = actuator.apply(profile)
    assert result1.success is True

    result2 = actuator.apply(profile)
    assert result2.success is True
    assert result2.status == ApplyStatus.SKIPPED


def test_skip_too_soon(actuator, mock_platform):
    safety = SafetyConfig(min_profile_duration_sec=60)
    with patch("power_opt.actuator.get_platform_interface", return_value=mock_platform):
        act = Actuator(safety)

    profile = PowerProfile(
        governor=CpuGovernor.PERFORMANCE,
        epp=0,
        gpu_power_limit_pct=100,
        brightness_pct=100,
    )

    result1 = act.apply(profile)
    assert result1.success is True

    result2 = act.apply(profile)
    assert result2.status == ApplyStatus.SKIPPED


def test_force_rollback(actuator, mock_platform):
    profile = PowerProfile(
        governor=CpuGovernor.PERFORMANCE,
        epp=0,
        gpu_power_limit_pct=100,
        brightness_pct=100,
    )

    actuator.apply(profile)
    mock_platform.rollback_called = False

    result = actuator.force_rollback()

    assert result is True
    assert mock_platform.rollback_called


def test_consecutive_failures_tracking(actuator, mock_platform):
    mock_platform.validate_result = (False, "Failed")

    profile = PowerProfile(
        governor=CpuGovernor.PERFORMANCE,
        epp=0,
        gpu_power_limit_pct=100,
        brightness_pct=100,
    )

    for _ in range(3):
        actuator.apply(profile)

    assert actuator.consecutive_failures == 3


def test_snapshot_capture(actuator, mock_platform):
    profile = PowerProfile(
        governor=CpuGovernor.PERFORMANCE,
        epp=0,
        gpu_power_limit_pct=100,
        brightness_pct=100,
    )

    result = actuator.apply(profile)

    assert result.snapshot is not None
    assert "cpu_governor" in result.snapshot
    assert len(mock_platform.snapshots) == 1