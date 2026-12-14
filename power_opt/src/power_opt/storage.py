from __future__ import annotations

import sqlite3
import json
import time
import threading
from pathlib import Path
from typing import Any
from contextlib import contextmanager

from power_opt.types import TelemetrySample, PowerProfile, EpisodeLog, Platform, PowerSource


SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA cache_size = -32768;
PRAGMA temp_store = MEMORY;

CREATE TABLE IF NOT EXISTS telemetry (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp REAL NOT NULL,
    cpu_freq_current_mhz REAL,
    cpu_freq_min_mhz REAL,
    cpu_freq_max_mhz REAL,
    cpu_load_pct REAL,
    cpu_temp_c REAL,
    cpu_package_power_w REAL,
    gpu_load_pct REAL,
    gpu_mem_used_mb REAL,
    gpu_temp_c REAL,
    gpu_power_w REAL,
    battery_pct REAL,
    battery_power_w REAL,
    battery_capacity_wh REAL,
    ram_used_pct REAL,
    disk_io_mbps REAL,
    net_io_mbps REAL,
    top_processes TEXT,
    brightness_pct REAL,
    refresh_rate INTEGER,
    platform TEXT,
    power_source TEXT
);

CREATE INDEX IF NOT EXISTS idx_telemetry_timestamp ON telemetry(timestamp);

CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp REAL NOT NULL,
    duration_sec REAL,
    profile_json TEXT NOT NULL,
    features_json TEXT NOT NULL,
    outcomes_json TEXT NOT NULL,
    stability_ok INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_episodes_timestamp ON episodes(timestamp);

CREATE TABLE IF NOT EXISTS applied_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp REAL NOT NULL,
    profile_json TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    snapshot_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_applied_timestamp ON applied_profiles(timestamp);

CREATE TABLE IF NOT EXISTS model_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class Storage:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._init_db()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self):
        with self._lock:
            if self._conn is None:
                self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
                self._conn.row_factory = sqlite3.Row
            try:
                yield self._conn
            except Exception:
                self._conn.rollback()
                raise

    def insert_telemetry(self, sample: TelemetrySample) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO telemetry (
                    timestamp, cpu_freq_current_mhz, cpu_freq_min_mhz, cpu_freq_max_mhz,
                    cpu_load_pct, cpu_temp_c, cpu_package_power_w,
                    gpu_load_pct, gpu_mem_used_mb, gpu_temp_c, gpu_power_w,
                    battery_pct, battery_power_w, battery_capacity_wh,
                    ram_used_pct, disk_io_mbps, net_io_mbps,
                    top_processes, brightness_pct, refresh_rate,
                    platform, power_source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sample.timestamp,
                    sample.cpu_freq_current_mhz,
                    sample.cpu_freq_min_mhz,
                    sample.cpu_freq_max_mhz,
                    sample.cpu_load_pct,
                    sample.cpu_temp_c,
                    sample.cpu_package_power_w,
                    sample.gpu_load_pct,
                    sample.gpu_mem_used_mb,
                    sample.gpu_temp_c,
                    sample.gpu_power_w,
                    sample.battery_pct,
                    sample.battery_power_w,
                    sample.battery_capacity_wh,
                    sample.ram_used_pct,
                    sample.disk_io_mbps,
                    sample.net_io_mbps,
                    json.dumps(sample.top_processes),
                    sample.brightness_pct,
                    sample.refresh_rate,
                    sample.platform.value,
                    sample.power_source.value,
                ),
            )
            conn.commit()
            return cursor.lastrowid

    def insert_episode(self, episode: EpisodeLog) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO episodes (
                    timestamp, duration_sec, profile_json, features_json, outcomes_json, stability_ok
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    episode.timestamp,
                    episode.duration_sec,
                    json.dumps(episode.profile.to_dict()),
                    json.dumps(episode.context_features),
                    json.dumps(episode.outcomes),
                    1 if episode.stability_ok else 0,
                ),
            )
            conn.commit()
            return cursor.lastrowid

    def insert_applied_profile(
        self,
        profile: PowerProfile,
        status: str,
        error: str | None = None,
        snapshot: dict[str, Any] | None = None,
    ) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO applied_profiles (timestamp, profile_json, status, error, snapshot_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    time.time(),
                    json.dumps(profile.to_dict()),
                    status,
                    error,
                    json.dumps(snapshot) if snapshot else None,
                ),
            )
            conn.commit()
            return cursor.lastrowid

    def get_recent_telemetry(self, limit: int = 100) -> list[TelemetrySample]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM telemetry ORDER BY timestamp DESC LIMIT ?", (limit,)
            ).fetchall()
        samples = []
        for row in reversed(rows):
            sample = TelemetrySample(
                timestamp=row["timestamp"],
                cpu_freq_current_mhz=row["cpu_freq_current_mhz"],
                cpu_freq_min_mhz=row["cpu_freq_min_mhz"],
                cpu_freq_max_mhz=row["cpu_freq_max_mhz"],
                cpu_load_pct=row["cpu_load_pct"],
                cpu_temp_c=row["cpu_temp_c"],
                cpu_package_power_w=row["cpu_package_power_w"],
                gpu_load_pct=row["gpu_load_pct"],
                gpu_mem_used_mb=row["gpu_mem_used_mb"],
                gpu_temp_c=row["gpu_temp_c"],
                gpu_power_w=row["gpu_power_w"],
                battery_pct=row["battery_pct"],
                battery_power_w=row["battery_power_w"],
                battery_capacity_wh=row["battery_capacity_wh"],
                ram_used_pct=row["ram_used_pct"],
                disk_io_mbps=row["disk_io_mbps"],
                net_io_mbps=row["net_io_mbps"],
                top_processes=json.loads(row["top_processes"]),
                brightness_pct=row["brightness_pct"],
                refresh_rate=row["refresh_rate"],
                platform=Platform(row["platform"]),
                power_source=PowerSource(row["power_source"]),
            )
            samples.append(sample)
        return samples

    def get_episodes_for_training(self, limit: int | None = None) -> list[EpisodeLog]:
        with self._connect() as conn:
            query = "SELECT * FROM episodes WHERE stability_ok = 1 ORDER BY timestamp DESC"
            if limit:
                query += f" LIMIT {limit}"
            rows = conn.execute(query).fetchall()
        episodes = []
        for row in rows:
            ep = EpisodeLog(
                profile=PowerProfile.from_dict(json.loads(row["profile_json"])),
                context_features=json.loads(row["features_json"]),
                outcomes=json.loads(row["outcomes_json"]),
                timestamp=row["timestamp"],
                duration_sec=row["duration_sec"],
                stability_ok=bool(row["stability_ok"]),
            )
            episodes.append(ep)
        return episodes

    def get_model_metadata(self, key: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM model_metadata WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else None

    def set_model_metadata(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO model_metadata (key, value) VALUES (?, ?)",
                (key, value),
            )
            conn.commit()

    def get_stats(self) -> dict[str, Any]:
        with self._connect() as conn:
            telemetry_count = conn.execute("SELECT COUNT(*) FROM telemetry").fetchone()[0]
            episodes_count = conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0]
            applied_count = conn.execute("SELECT COUNT(*) FROM applied_profiles").fetchone()[0]
            latest_telemetry = conn.execute("SELECT MAX(timestamp) FROM telemetry").fetchone()[0]
            latest_episode = conn.execute("SELECT MAX(timestamp) FROM episodes").fetchone()[0]
        return {
            "telemetry_samples": telemetry_count,
            "episodes": episodes_count,
            "applied_profiles": applied_count,
            "latest_telemetry": latest_telemetry,
            "latest_episode": latest_episode,
        }

    def close(self) -> None:
        with self._lock:
            if self._conn:
                self._conn.close()
                self._conn = None