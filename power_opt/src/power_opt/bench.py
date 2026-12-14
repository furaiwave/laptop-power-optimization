from __future__ import annotations

import time
import subprocess
import threading
import logging
from dataclasses import dataclass

from power_opt.config import Config
from power_opt.actuator import Actuator
from power_opt.platform import get_platform_interface

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class BenchmarkScenario:
    name: str
    command: list[str] | None = None
    duration_sec: float = 60.0
    setup: str | None = None
    teardown: str | None = None


SCENARIOS = {
    "idle": BenchmarkScenario(
        name="idle",
        command=None,
        duration_sec=60.0,
    ),
    "office": BenchmarkScenario(
        name="office",
        command=None,
        duration_sec=120.0,
    ),
    "video": BenchmarkScenario(
        name="video",
        command=None,
        duration_sec=120.0,
    ),
    "compile": BenchmarkScenario(
        name="compile",
        command=["make", "-j"],
        duration_sec=180.0,
    ),
}


@dataclass(slots=True)
class BenchmarkMetrics:
    avg_power_w: float = 0.0
    avg_temp_c: float = 0.0
    max_temp_c: float = 0.0
    perf_score: float = 0.0
    duration_sec: float = 0.0
    samples_count: int = 0


class BenchmarkRunner:
    def __init__(self, config: Config):
        self.config = config
        self.platform = get_platform_interface()
        self.actuator = Actuator(config.safety)
        self._running = False
        self._samples: list[dict] = []
        self._sample_thread: threading.Thread | None = None

    def run_all(self, scenarios: list[str], duration: int) -> dict[str, dict[str, float]]:
        results = {}
        for scenario_name in scenarios:
            if scenario_name in SCENARIOS:
                scenario = SCENARIOS[scenario_name]
                scenario.duration_sec = duration
                console_print(f"Running {scenario_name}...")
                metrics = self.run_scenario(scenario)
                results[scenario_name] = {
                    "avg_power_w": metrics.avg_power_w,
                    "avg_temp_c": metrics.avg_temp_c,
                    "max_temp_c": metrics.max_temp_c,
                    "perf_score": metrics.perf_score,
                    "duration_sec": metrics.duration_sec,
                }
        return results

    def run_scenario(self, scenario: BenchmarkScenario) -> BenchmarkMetrics:
        self._samples = []
        self._running = True

        self._sample_thread = threading.Thread(target=self._sample_loop, daemon=True)
        self._sample_thread.start()

        if scenario.setup:
            subprocess.run(scenario.setup, shell=True, check=False)

        start_time = time.time()
        if scenario.command:
            try:
                proc = subprocess.Popen(scenario.command)
            except OSError as error:
                self._running = False
                logger.error(f"Cannot run {scenario.command[0]}: {error}")
                return BenchmarkMetrics()
            while time.time() - start_time < scenario.duration_sec:
                if proc.poll() is not None:
                    break
                time.sleep(1.0)
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        else:
            time.sleep(scenario.duration_sec)

        if scenario.teardown:
            subprocess.run(scenario.teardown, shell=True, check=False)

        self._running = False
        if self._sample_thread:
            self._sample_thread.join(timeout=2.0)

        return self._compute_metrics()

    def _sample_loop(self) -> None:
        while self._running:
            try:
                cpu = self.platform.get_cpu_info()
                gpu = self.platform.get_gpu_info()

                self._samples.append({
                    "timestamp": time.time(),
                    "cpu_power": cpu.package_power_w,
                    "gpu_power": gpu.power_w,
                    "cpu_temp": cpu.temp_c,
                    "cpu_load": cpu.load_pct,
                    "gpu_load": gpu.load_pct,
                })
            except Exception as e:
                logger.warning(f"Benchmark sample error: {e}")
            time.sleep(1.0)

    def _compute_metrics(self) -> BenchmarkMetrics:
        if not self._samples:
            return BenchmarkMetrics()

        total_power = sum(s["cpu_power"] + s["gpu_power"] for s in self._samples)
        avg_power = total_power / len(self._samples)
        avg_temp = sum(s["cpu_temp"] for s in self._samples) / len(self._samples)
        max_temp = max(s["cpu_temp"] for s in self._samples)
        avg_load = sum(s["cpu_load"] for s in self._samples) / len(self._samples)

        perf_score = min(1.0, avg_load / 100.0)

        return BenchmarkMetrics(
            avg_power_w=avg_power,
            avg_temp_c=avg_temp,
            max_temp_c=max_temp,
            perf_score=perf_score,
            duration_sec=self._samples[-1]["timestamp"] - self._samples[0]["timestamp"] if len(self._samples) > 1 else 0,
            samples_count=len(self._samples),
        )


def console_print(msg: str) -> None:
    print(f"[BENCH] {msg}")