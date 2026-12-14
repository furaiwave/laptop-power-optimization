from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict
from pathlib import Path

from power_opt.config import SafetyConfig
from power_opt.platform import get_platform_interface
from power_opt.types import ApplyResult, ApplyStatus, PowerProfile, SystemSnapshot

logger = logging.getLogger(__name__)


class Actuator:
    def __init__(self, safety: SafetyConfig | None = None, state_path: str | Path | None = None):
        """With state_path the previous settings survive a restart, so `rollback` works."""
        self.platform = get_platform_interface()
        self.safety = safety or SafetyConfig()
        self.platform.cpu_temp_max_c = self.safety.cpu_temp_max_c
        self.state_path = Path(state_path) if state_path else None
        self._previous: SystemSnapshot | None = None
        self._last_applied_profile: PowerProfile | None = None
        self._last_apply_time = 0.0
        self._consecutive_failures = 0

    def apply(self, profile: PowerProfile) -> ApplyResult:
        now = time.time()

        if self._last_applied_profile and self._profiles_equal(profile, self._last_applied_profile):
            return ApplyResult(success=True, status=ApplyStatus.SKIPPED, error="Profile unchanged")

        if self._consecutive_failures >= self.safety.max_consecutive_failures:
            return ApplyResult(
                success=False,
                status=ApplyStatus.SKIPPED,
                error=f"Stopped after {self._consecutive_failures} failures in a row; restart "
                "the daemon once the cause is fixed",
            )

        if now - self._last_apply_time < self.safety.min_profile_duration_sec:
            return ApplyResult(
                success=False,
                status=ApplyStatus.SKIPPED,
                error=f"Too soon since last apply ({now - self._last_apply_time:.1f}s)",
            )

        snapshot = self.platform.capture_snapshot()
        # written before anything changes, so that a crash halfway can still be undone
        self._save(snapshot)

        failed = self._apply_all(profile)
        if failed:
            logger.warning(f"Some operations failed: {failed}")
            return self._fail(snapshot, ApplyStatus.FAILED, f"Failed operations: {failed}")

        time.sleep(self.safety.validation_duration_sec)

        valid, error = self.platform.validate_stability(snapshot)
        if not valid:
            logger.warning(f"Validation failed: {error}, rolling back")
            return self._fail(snapshot, ApplyStatus.ROLLED_BACK, error)

        self._previous = snapshot
        self._last_applied_profile = profile
        self._last_apply_time = now
        self._consecutive_failures = 0
        logger.info(
            f"Applied profile: {profile.governor.value}, epp={profile.epp}, "
            f"gpu_limit={profile.gpu_power_limit_pct}%"
        )
        return ApplyResult(success=True, status=ApplyStatus.SUCCESS, snapshot=asdict(snapshot))

    def _apply_all(self, profile: PowerProfile) -> list[str]:
        """Names of the operations that failed."""
        operations = [
            ("cpu_governor", self.platform.apply_cpu_governor, (profile.governor,)),
            (
                "cpu_freq_limits",
                self.platform.apply_cpu_freq_limits,
                (profile.min_freq_ratio, profile.max_freq_ratio),
            ),
            ("cpu_epp", self.platform.apply_cpu_epp, (profile.epp,)),
            ("cpu_no_turbo", self.platform.apply_cpu_no_turbo, (profile.no_turbo,)),
            (
                "gpu_power_limit",
                self.platform.apply_gpu_power_limit,
                (profile.gpu_power_limit_pct,),
            ),
            (
                "gpu_clock_offset",
                self.platform.apply_gpu_clock_offset,
                (profile.gpu_clock_offset_mhz,),
            ),
            (
                "display_brightness",
                self.platform.apply_display_brightness,
                (max(profile.brightness_pct, self.safety.min_brightness_pct),),
            ),
            (
                "display_refresh_rate",
                self.platform.apply_display_refresh_rate,
                (profile.refresh_rate,),
            ),
            ("fan_curve", self.platform.apply_fan_curve, (profile.fan_curve,)),
            (
                "background_services",
                self.platform.manage_background_services,
                (profile.disable_services,),
            ),
        ]
        failed = []
        for name, operation, args in operations:
            try:
                if not operation(*args):
                    failed.append(name)
            except Exception as error:
                logger.warning(f"{name} raised: {error}")
                failed.append(name)
        return failed

    def _fail(self, snapshot: SystemSnapshot, status: ApplyStatus, error: str | None) -> ApplyResult:
        self.platform.rollback(snapshot)
        self._consecutive_failures += 1
        return ApplyResult(
            success=False,
            status=status,
            error=error,
            snapshot=asdict(snapshot),
            rolled_back=True,
        )

    def _save(self, snapshot: SystemSnapshot) -> None:
        if not self.state_path:
            return
        try:
            self.state_path.write_text(json.dumps(asdict(snapshot)), encoding="utf-8")
        except OSError as error:
            logger.warning(f"Cannot save the previous settings: {error}")

    def _load(self) -> SystemSnapshot | None:
        if not self.state_path or not self.state_path.exists():
            return None
        try:
            return SystemSnapshot(**json.loads(self.state_path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError) as error:
            logger.warning(f"Cannot read the previous settings: {error}")
            return None

    def _profiles_equal(self, a: PowerProfile, b: PowerProfile) -> bool:
        return (
            a.governor == b.governor
            and a.epp == b.epp
            and abs(a.min_freq_ratio - b.min_freq_ratio) < 0.01
            and abs(a.max_freq_ratio - b.max_freq_ratio) < 0.01
            and a.no_turbo == b.no_turbo
            and a.gpu_power_limit_pct == b.gpu_power_limit_pct
            and a.gpu_clock_offset_mhz == b.gpu_clock_offset_mhz
            and a.brightness_pct == b.brightness_pct
            and a.refresh_rate == b.refresh_rate
        )

    def force_rollback(self) -> bool:
        """Restore the settings that were in place before the last applied profile."""
        snapshot = self._previous or self._load()
        if snapshot is None or not self.platform.rollback(snapshot):
            return False
        self._previous = None
        self._last_applied_profile = None
        return True

    @property
    def consecutive_failures(self) -> int:
        return self._consecutive_failures

    @property
    def last_profile(self) -> PowerProfile | None:
        return self._last_applied_profile
