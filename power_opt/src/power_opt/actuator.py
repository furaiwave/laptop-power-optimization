from __future__ import annotations

import time
import logging
from dataclasses import dataclass
from typing import Any

from power_opt.platform import get_platform_interface
from power_opt.types import (
    PowerProfile,
    ApplyResult,
    ApplyStatus,
    SystemSnapshot,
    CpuGovernor,
)
from power_opt.config import SafetyConfig

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class Transaction:
    operations: list[tuple[str, bool]] = None

    def __post_init__(self):
        self.operations = []

    def add(self, name: str, success: bool) -> None:
        self.operations.append((name, success))

    def all_success(self) -> bool:
        return all(success for _, success in self.operations)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        pass


class Actuator:
    def __init__(self, safety: SafetyConfig | None = None):
        self.platform = get_platform_interface()
        self.safety = safety or SafetyConfig()
        self._last_applied_profile: PowerProfile | None = None
        self._last_apply_time = 0.0
        self._consecutive_failures = 0

    def apply(self, profile: PowerProfile) -> ApplyResult:
        now = time.time()

        if self._last_applied_profile and self._profiles_equal(profile, self._last_applied_profile):
            return ApplyResult(
                success=True,
                status=ApplyStatus.SKIPPED,
                error="Profile unchanged",
            )

        if now - self._last_apply_time < self.safety.min_profile_duration_sec:
            return ApplyResult(
                success=False,
                status=ApplyStatus.SKIPPED,
                error=f"Too soon since last apply ({now - self._last_apply_time:.1f}s)",
            )

        snapshot = self.platform.capture_snapshot()

        with Transaction() as tx:
            tx.add("cpu_governor", self.platform.apply_cpu_governor(profile.governor))
            tx.add("cpu_freq_limits", self.platform.apply_cpu_freq_limits(
                profile.min_freq_ratio, profile.max_freq_ratio
            ))
            tx.add("cpu_epp", self.platform.apply_cpu_epp(profile.epp))
            tx.add("cpu_no_turbo", self.platform.apply_cpu_no_turbo(profile.no_turbo))
            tx.add("gpu_power_limit", self.platform.apply_gpu_power_limit(profile.gpu_power_limit_pct))
            tx.add("gpu_clock_offset", self.platform.apply_gpu_clock_offset(profile.gpu_clock_offset_mhz))
            tx.add("display_brightness", self.platform.apply_display_brightness(profile.brightness_pct))
            tx.add("display_refresh_rate", self.platform.apply_display_refresh_rate(profile.refresh_rate))
            tx.add("fan_curve", self.platform.apply_fan_curve(profile.fan_curve))
            tx.add("background_services", self.platform.manage_background_services(profile.disable_services))

        if not tx.all_success():
            failed = [name for name, ok in tx.operations if not ok]
            logger.warning(f"Some operations failed: {failed}")
            self.platform.rollback(snapshot)
            self._consecutive_failures += 1
            return ApplyResult(
                success=False,
                status=ApplyStatus.FAILED,
                error=f"Failed operations: {failed}",
                snapshot=snapshot.__dict__,
                rolled_back=True,
            )

        time.sleep(self.safety.validation_duration_sec)

        valid, error = self.platform.validate_stability(snapshot)
        if not valid:
            logger.warning(f"Validation failed: {error}, rolling back")
            self.platform.rollback(snapshot)
            self._consecutive_failures += 1
            return ApplyResult(
                success=False,
                status=ApplyStatus.ROLLED_BACK,
                error=error,
                snapshot=snapshot.__dict__,
                rolled_back=True,
            )

        self._last_applied_profile = profile
        self._last_apply_time = now
        self._consecutive_failures = 0
        logger.info(f"Applied profile: {profile.governor.value}, epp={profile.epp}, gpu_limit={profile.gpu_power_limit_pct}%")

        return ApplyResult(
            success=True,
            status=ApplyStatus.SUCCESS,
            snapshot=snapshot.__dict__,
        )

    def _profiles_equal(self, a: PowerProfile, b: PowerProfile) -> bool:
        return (
            a.governor == b.governor and
            a.epp == b.epp and
            abs(a.min_freq_ratio - b.min_freq_ratio) < 0.01 and
            abs(a.max_freq_ratio - b.max_freq_ratio) < 0.01 and
            a.no_turbo == b.no_turbo and
            a.gpu_power_limit_pct == b.gpu_power_limit_pct and
            a.gpu_clock_offset_mhz == b.gpu_clock_offset_mhz and
            a.brightness_pct == b.brightness_pct and
            a.refresh_rate == b.refresh_rate
        )

    def force_rollback(self) -> bool:
        if self._last_applied_profile:
            snapshot = self.platform.capture_snapshot()
            return self.platform.rollback(snapshot)
        return False

    @property
    def consecutive_failures(self) -> int:
        return self._consecutive_failures

    @property
    def last_profile(self) -> PowerProfile | None:
        return self._last_applied_profile