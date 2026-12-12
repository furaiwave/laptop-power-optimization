import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import pytest


@pytest.fixture(scope="session")
def mock_platform():
    class MockPlatform:
        def get_cpu_info(self):
            from unittest.mock import Mock
            m = Mock()
            m.current_freq_mhz = 2000.0
            m.min_freq_mhz = 800.0
            m.max_freq_mhz = 3200.0
            m.load_pct = 25.0
            m.temp_c = 45.0
            m.package_power_w = 15.0
            return m

        def get_gpu_info(self):
            from unittest.mock import Mock
            m = Mock()
            m.load_pct = 10.0
            m.mem_used_mb = 512.0
            m.temp_c = 40.0
            m.power_w = 5.0
            m.power_limit_pct = 80
            m.clock_offset_mhz = 0
            return m

        def get_battery_info(self):
            from unittest.mock import Mock
            m = Mock()
            m.percent = 80.0
            m.power_w = -10.0
            m.capacity_wh = 50.0
            m.charging = False
            return m

        def get_display_info(self):
            from unittest.mock import Mock
            m = Mock()
            m.brightness_pct = 70.0
            m.refresh_rate = 60
            return m

        def get_top_processes(self, limit=5):
            return [
                {"pid": 1234, "name": "chrome.exe", "cpu_percent": 15.0, "memory_percent": 5.0},
                {"pid": 5678, "name": "code.exe", "cpu_percent": 10.0, "memory_percent": 8.0},
            ]

        def get_ram_usage_pct(self):
            return 45.0

        def get_disk_io_mbps(self):
            return 2.5

        def get_net_io_mbps(self):
            return 1.2

        def apply_cpu_governor(self, governor):
            return True

        def apply_cpu_freq_limits(self, min_ratio, max_ratio):
            return True

        def apply_cpu_epp(self, epp):
            return True

        def apply_cpu_no_turbo(self, enabled):
            return True

        def apply_gpu_power_limit(self, limit_pct):
            return True

        def apply_gpu_clock_offset(self, offset_mhz):
            return True

        def apply_display_brightness(self, brightness_pct):
            return True

        def apply_display_refresh_rate(self, rate):
            return True

        def apply_fan_curve(self, curve):
            return True

        def manage_background_services(self, disable):
            return True

        def capture_snapshot(self):
            from power_opt.types import SystemSnapshot
            import time
            return SystemSnapshot(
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

        def validate_stability(self, snapshot):
            return True, None

        def rollback(self, snapshot):
            return True

    return MockPlatform()