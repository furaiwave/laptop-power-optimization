from __future__ import annotations

import time
import threading
import logging
from typing import Callable
from dataclasses import dataclass

from power_opt.platform import get_platform_interface
from power_opt.types import TelemetrySample, Platform, PowerSource
from power_opt.storage import Storage

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class CollectorConfig:
    interval_sec: float = 3.0
    max_samples_buffer: int = 1000


class TelemetryCollector:
    def __init__(self, storage: Storage, config: CollectorConfig | None = None):
        self.storage = storage
        self.config = config or CollectorConfig()
        self.platform = get_platform_interface()
        self._running = False
        self._thread: threading.Thread | None = None
        self._callbacks: list[Callable[[TelemetrySample], None]] = []
        self._last_battery_time = 0.0
        self._last_battery_pct = 100.0

    def add_callback(self, callback: Callable[[TelemetrySample], None]) -> None:
        self._callbacks.append(callback)

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="TelemetryCollector")
        self._thread.start()
        logger.info("Telemetry collector started")

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=5.0)
        logger.info("Telemetry collector stopped")

    def _run_loop(self) -> None:
        while self._running:
            start = time.time()
            try:
                sample = self._collect_sample()
                self.storage.insert_telemetry(sample)
                for cb in self._callbacks:
                    try:
                        cb(sample)
                    except Exception as e:
                        logger.warning(f"Callback error: {e}")
            except Exception as e:
                logger.error(f"Collection error: {e}")

            elapsed = time.time() - start
            sleep_time = max(0.1, self.config.interval_sec - elapsed)
            time.sleep(sleep_time)

    def _collect_sample(self) -> TelemetrySample:
        cpu = self.platform.get_cpu_info()
        gpu = self.platform.get_gpu_info()
        battery = self.platform.get_battery_info()
        display = self.platform.get_display_info()
        top_procs = self.platform.get_top_processes(5)

        now = time.time()
        battery_power = 0.0
        if self._last_battery_time > 0:
            dt = now - self._last_battery_time
            if dt > 0:
                battery_power = (self._last_battery_pct - battery.percent) / dt * battery.capacity_wh * 3600
        self._last_battery_time = now
        self._last_battery_pct = battery.percent

        return TelemetrySample(
            timestamp=now,
            cpu_freq_current_mhz=cpu.current_freq_mhz,
            cpu_freq_min_mhz=cpu.min_freq_mhz,
            cpu_freq_max_mhz=cpu.max_freq_mhz,
            cpu_load_pct=cpu.load_pct if hasattr(cpu, 'load_pct') else psutil_cpu_load(),
            cpu_temp_c=cpu.temp_c,
            cpu_package_power_w=cpu.package_power_w,
            gpu_load_pct=gpu.load_pct,
            gpu_mem_used_mb=gpu.mem_used_mb,
            gpu_temp_c=gpu.temp_c,
            gpu_power_w=gpu.power_w,
            battery_pct=battery.percent,
            battery_power_w=battery_power if battery_power != 0 else battery.power_w,
            battery_capacity_wh=battery.capacity_wh,
            ram_used_pct=self.platform.get_ram_usage_pct(),
            disk_io_mbps=self.platform.get_disk_io_mbps(),
            net_io_mbps=self.platform.get_net_io_mbps(),
            top_processes=top_procs,
            brightness_pct=display.brightness_pct,
            refresh_rate=display.refresh_rate,
            platform=self.platform.platform,
            power_source=PowerSource.AC if battery.charging else PowerSource.BATTERY,
        )


def psutil_cpu_load() -> float:
    import psutil
    return psutil.cpu_percent(interval=0.05)


def create_collector(storage: Storage, interval_sec: float = 3.0) -> TelemetryCollector:
    config = CollectorConfig(interval_sec=interval_sec)
    return TelemetryCollector(storage, config)