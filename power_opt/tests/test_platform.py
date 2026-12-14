"""The adapters against a fake system: nothing on the real machine is changed."""

import subprocess
from unittest.mock import patch

import pytest

from power_opt.actuator import Actuator
from power_opt.config import SafetyConfig
from power_opt.platform.linux import LinuxPlatform
from power_opt.types import ApplyStatus, CpuGovernor, PowerProfile


@pytest.fixture
def sysfs(tmp_path):
    files = {
        "devices/system/cpu/cpu0/cpufreq/scaling_governor": "powersave",
        "devices/system/cpu/cpu0/cpufreq/scaling_available_governors": "performance powersave",
        "devices/system/cpu/cpu0/cpufreq/scaling_min_freq": "800000",
        "devices/system/cpu/cpu0/cpufreq/scaling_max_freq": "4000000",
        "devices/system/cpu/cpu0/cpufreq/cpuinfo_min_freq": "400000",
        "devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq": "4400000",
        "devices/system/cpu/cpu0/cpufreq/energy_performance_preference": "balance_power",
        "class/backlight/intel_backlight/max_brightness": "1000",
        "class/backlight/intel_backlight/brightness": "333",
        "class/power_supply/BAT0/capacity": "97",
        "class/power_supply/BAT0/status": "Not charging",
        "class/power_supply/BAT0/current_now": "1500000",
        "class/power_supply/BAT0/voltage_now": "12000000",
        "class/power_supply/BAT0/charge_full": "4000000",
    }
    for name, value in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
    return tmp_path


@pytest.fixture
def linux(sysfs):
    with patch.object(LinuxPlatform, "_nvidia_query", return_value=None):
        yield LinuxPlatform(sys_root=sysfs)


def read(sysfs, name):
    return (sysfs / name).read_text()


def test_linux_rollback_restores_exact_values(linux, sysfs):
    cpufreq = "devices/system/cpu/cpu0/cpufreq/"
    snapshot = linux.capture_snapshot()

    assert linux.apply_cpu_governor(CpuGovernor.BALANCED)
    assert linux.apply_cpu_freq_limits(0.0, 0.5)
    assert linux.apply_cpu_epp(0)
    assert linux.apply_display_brightness(80)
    # intel_pstate has no schedutil: the closest offered governor is used
    assert read(sysfs, cpufreq + "scaling_governor") == "powersave"
    assert read(sysfs, cpufreq + "scaling_max_freq") == "2400000"
    assert read(sysfs, "class/backlight/intel_backlight/brightness") == "800"

    assert linux.rollback(snapshot)
    assert read(sysfs, cpufreq + "scaling_min_freq") == "800000"
    assert read(sysfs, cpufreq + "scaling_max_freq") == "4000000"
    assert read(sysfs, cpufreq + "energy_performance_preference") == "balance_power"
    assert read(sysfs, "class/backlight/intel_backlight/brightness") == "333"


def test_linux_battery_without_power_now(linux):
    battery = linux.get_battery_info()

    assert battery.charging  # "Not charging" means the charger is connected
    assert battery.capacity_wh == pytest.approx(48.0)
    assert battery.power_w == pytest.approx(-18.0)


def test_nvidia_limit_is_converted_to_watts(linux):
    commands = []
    with (
        patch.object(LinuxPlatform, "_nvidia_query", return_value=[80.0, 30.0, 90.0]),
        patch.object(subprocess, "run", side_effect=lambda cmd, **_: commands.append(cmd)),
    ):
        assert linux.apply_gpu_power_limit(50)
        assert linux.apply_gpu_power_limit(100)

    assert commands == [["nvidia-smi", "-pl", "40"], ["nvidia-smi", "-pl", "80"]]


def test_missing_hardware_does_not_fail_a_profile(tmp_path, linux, sysfs):
    state = tmp_path / "state.json"
    safety = SafetyConfig(min_profile_duration_sec=0, validation_duration_sec=0)
    with patch("power_opt.actuator.get_platform_interface", return_value=linux):
        actuator = Actuator(safety, state)
        result = actuator.apply(PowerProfile(brightness_pct=50))
        assert result.status == ApplyStatus.SUCCESS
        assert read(sysfs, "class/backlight/intel_backlight/brightness") == "500"

        # a new process, like `power-opt rollback`
        assert Actuator(safety, state).force_rollback()
    assert read(sysfs, "class/backlight/intel_backlight/brightness") == "333"


def test_stops_after_repeated_failures(linux):
    safety = SafetyConfig(min_profile_duration_sec=0, max_consecutive_failures=2)
    with patch("power_opt.actuator.get_platform_interface", return_value=linux):
        actuator = Actuator(safety)
    linux.apply_cpu_epp = lambda epp: False

    for _ in range(2):
        assert actuator.apply(PowerProfile()).status == ApplyStatus.FAILED
    assert actuator.apply(PowerProfile()).status == ApplyStatus.SKIPPED
