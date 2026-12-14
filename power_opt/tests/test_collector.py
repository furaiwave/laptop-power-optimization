import pytest
from unittest.mock import Mock, patch
import time

from power_opt.collector import TelemetryCollector, CollectorConfig
from power_opt.storage import Storage
from power_opt.types import TelemetrySample, Platform, PowerSource


class MockPlatform:
    platform = Platform.LINUX

    def get_cpu_info(self):
        mock_cpu = Mock()
        mock_cpu.current_freq_mhz = 2000.0
        mock_cpu.min_freq_mhz = 800.0
        mock_cpu.max_freq_mhz = 3200.0
        mock_cpu.load_pct = 25.0
        mock_cpu.temp_c = 45.0
        mock_cpu.package_power_w = 15.0
        return mock_cpu

    def get_gpu_info(self):
        mock_gpu = Mock()
        mock_gpu.load_pct = 10.0
        mock_gpu.mem_used_mb = 512.0
        mock_gpu.temp_c = 40.0
        mock_gpu.power_w = 5.0
        mock_gpu.power_limit_pct = 80
        mock_gpu.clock_offset_mhz = 0
        return mock_gpu

    def get_battery_info(self):
        mock_bat = Mock()
        mock_bat.percent = 80.0
        mock_bat.power_w = -10.0
        mock_bat.capacity_wh = 50.0
        mock_bat.charging = False
        return mock_bat

    def get_display_info(self):
        mock_disp = Mock()
        mock_disp.brightness_pct = 70.0
        mock_disp.refresh_rate = 60
        return mock_disp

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


@pytest.fixture
def mock_storage():
    storage = Mock(spec=Storage)
    storage.insert_telemetry = Mock(return_value=1)
    return storage


@pytest.fixture
def collector(mock_storage):
    with patch("power_opt.collector.get_platform_interface", return_value=MockPlatform()):
        config = CollectorConfig(interval_sec=0.1, max_samples_buffer=10)
        coll = TelemetryCollector(mock_storage, config)
        yield coll


def test_collector_start_stop(collector):
    assert not collector._running
    collector.start()
    assert collector._running
    assert collector._thread is not None
    assert collector._thread.is_alive()

    time.sleep(0.3)

    collector.stop()
    assert not collector._running


def test_collector_callback(collector, mock_storage):
    received_samples = []

    def callback(sample: TelemetrySample):
        received_samples.append(sample)

    collector.add_callback(callback)
    collector.start()

    time.sleep(0.3)

    collector.stop()

    assert len(received_samples) >= 2
    sample = received_samples[0]
    assert isinstance(sample, TelemetrySample)
    assert sample.cpu_freq_current_mhz == 2000.0
    assert sample.cpu_load_pct == 25.0
    assert sample.platform == Platform.LINUX
    assert sample.power_source == PowerSource.BATTERY


def test_collector_storage_insert(collector, mock_storage):
    collector.start()
    time.sleep(0.3)
    collector.stop()

    assert mock_storage.insert_telemetry.call_count >= 2


def test_sample_structure(collector, mock_storage):
    sample = None

    def capture(s):
        nonlocal sample
        sample = s

    collector.add_callback(capture)
    collector.start()
    time.sleep(0.2)
    collector.stop()

    assert sample is not None
    assert sample.timestamp > 0
    assert sample.cpu_freq_current_mhz >= 0
    assert sample.cpu_freq_min_mhz >= 0
    assert sample.cpu_freq_max_mhz > 0
    assert 0 <= sample.cpu_load_pct <= 100
    assert sample.cpu_temp_c >= 0
    assert sample.gpu_load_pct >= 0
    assert sample.gpu_temp_c >= 0
    assert 0 <= sample.battery_pct <= 100
    assert 0 <= sample.ram_used_pct <= 100
    assert len(sample.top_processes) <= 5
    assert 0 <= sample.brightness_pct <= 100
    assert sample.refresh_rate > 0