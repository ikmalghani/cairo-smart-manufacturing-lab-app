"""SQLite persistence for station settings, SKUs, samples, and telemetry."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
DB_PATH = Path(os.environ.get("STATION_DB", DATA_DIR / "station.db"))

DEFAULTS: dict[str, object] = {
    "station_mode": "ui",
    "pi_host": "10.20.21.18",
    "pi_port": 8090,
    "pi_token": "",
    "mqtt_host": "10.20.21.15",
    "mqtt_port": 1883,
    "mqtt_username": "asm-service",
    "mqtt_password": "",
    "identify_delay": 2.0,
    "topic_identify": "ASM/wms/barcode/identify",
    "topic_ack": "ASM/wms/barcode/identify/ack",
    "topic_master": "WMS/asm/master/barcode",
    "topic_control": "WMS/vision/identify/control",
    "topic_status": "WMS/vision/identify/status",
    "trainserver_url": "http://10.20.21.15:7861",
    "inference_url": "http://10.20.21.15:8095",
    "inference_model_name": "detector",
    "inference_conf": 0.40,
    "inference_timeout_ms": 2500,
    "mqtt_log_enabled": True,
    "mqtt_log_retain_days": 30,
    "mqtt_log_max_rows": 500000,
    "mqtt_log_client_suffix": "",
    "wave_client_suffix": "",
    "wave_warehouse_id": "WH01",
    "wms_base_url": "http://10.20.21.15:5000",
    "wms_username": "",
    "wms_password": "",
}

_lock = threading.RLock()
_init_lock = threading.Lock()
_local = threading.local()
_inited = False


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "samples").mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def get_conn() -> sqlite3.Connection:
    global _inited
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = connect()
        _local.conn = conn
    with _init_lock:
        if not _inited:
            init(conn)
            _inited = True
    return conn


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS skus (
            id INTEGER PRIMARY KEY,
            sku TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            barcode TEXT NOT NULL,
            uom TEXT NOT NULL DEFAULT 'EA',
            model_status TEXT NOT NULL DEFAULT 'untrained',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS samples (
            id INTEGER PRIMARY KEY,
            sku_id INTEGER NOT NULL REFERENCES skus(id) ON DELETE CASCADE,
            image_path TEXT NOT NULL,
            bbox TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS telemetry (
            id INTEGER PRIMARY KEY,
            ts TEXT NOT NULL,
            temp_c REAL NOT NULL,
            humidity REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS trials (
            id INTEGER PRIMARY KEY,
            ts TEXT NOT NULL,
            request TEXT NOT NULL,
            response TEXT NOT NULL,
            latency_ms REAL
        );
        CREATE TABLE IF NOT EXISTS train_jobs (
            id INTEGER PRIMARY KEY,
            status TEXT NOT NULL,
            progress REAL NOT NULL DEFAULT 0,
            log TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL DEFAULT '',
            started_at TEXT NOT NULL,
            finished_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_telemetry_ts ON telemetry(ts);
        CREATE INDEX IF NOT EXISTS idx_samples_sku ON samples(sku_id);
        CREATE TABLE IF NOT EXISTS mqtt_log (
            id INTEGER PRIMARY KEY,
            received_at TEXT NOT NULL,
            topic TEXT NOT NULL,
            qos INTEGER NOT NULL,
            retain INTEGER NOT NULL,
            payload_size INTEGER NOT NULL,
            payload_text TEXT NOT NULL,
            payload_base64 INTEGER NOT NULL,
            truncated INTEGER NOT NULL,
            correlation_id TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_mqtt_log_received ON mqtt_log(received_at);
        CREATE INDEX IF NOT EXISTS idx_mqtt_log_topic ON mqtt_log(topic);
        CREATE INDEX IF NOT EXISTS idx_mqtt_log_corr ON mqtt_log(correlation_id);
        CREATE TABLE IF NOT EXISTS waves (
            id INTEGER PRIMARY KEY,
            wave_no TEXT NOT NULL,
            warehouse_id TEXT NOT NULL,
            request TEXT NOT NULL,
            payload TEXT NOT NULL,
            sent_at TEXT NOT NULL,
            ack TEXT,
            status TEXT NOT NULL,
            message TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_waves_no ON waves(wave_no);
        CREATE INDEX IF NOT EXISTS idx_waves_sent ON waves(sent_at);
        CREATE TABLE IF NOT EXISTS wave_events (
            id INTEGER PRIMARY KEY,
            wave_id INTEGER NOT NULL REFERENCES waves(id) ON DELETE CASCADE,
            received_at TEXT NOT NULL,
            topic TEXT NOT NULL,
            payload TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_wave_events_wave ON wave_events(wave_id);
        """
    )
    _add_column(conn, "skus", "asm_sku", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "skus", "asm_description", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "skus", "wms_entity_id", "INTEGER")
    _add_column(conn, "skus", "wms_created_at", "TEXT")
    # Dataset upload and grow: content hash for dedupe, and copies made by Grow dataset point to their source frame.
    _add_column(conn, "samples", "content_hash", "TEXT")
    _add_column(conn, "samples", "source_id", "INTEGER")
    _add_column(conn, "samples", "origin", "TEXT NOT NULL DEFAULT 'capture'")
    _drop_synthetic_column(conn, "telemetry")
    _drop_synthetic_column(conn, "trials")
    conn.execute(
        "DELETE FROM settings WHERE key IN ('inference_mode', 'inference_model', 'inference_fallback')"
    )
    conn.commit()


def _add_column(conn: sqlite3.Connection, table: str, name: str, typedef: str) -> None:
    cols = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
    if name not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typedef}")


def _drop_synthetic_column(conn: sqlite3.Connection, table: str) -> None:
    """Drop the legacy integer flag column and delete the rows it marked as not measured."""
    cols = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
    if "simulated" not in cols:
        return
    conn.execute(f"DELETE FROM {table} WHERE simulated = 1")
    conn.execute(f"ALTER TABLE {table} DROP COLUMN simulated")


def get_settings() -> dict:
    with _lock:
        conn = get_conn()
        stored = {
            row["key"]: json.loads(row["value"])
            for row in conn.execute("SELECT key, value FROM settings")
        }
    out = dict(DEFAULTS)
    for key, value in stored.items():
        if key in DEFAULTS:
            out[key] = value
    return out


def update_settings(patch: dict) -> dict:
    with _lock:
        conn = get_conn()
        for key, value in patch.items():
            if key not in DEFAULTS:
                continue
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )
        conn.commit()
    return get_settings()


def public_settings(settings: dict | None = None) -> dict:
    src = dict(settings or get_settings())
    password = src.pop("mqtt_password", "")
    token = src.pop("pi_token", "")
    src["wms_password_set"] = bool(src.pop("wms_password", ""))
    src["mqtt_password_set"] = bool(password)
    src["pi_token_set"] = bool(token)
    return src


