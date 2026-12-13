"""SQLite persistence for station settings, SKUs, samples, and telemetry."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
DB_PATH = Path(os.environ.get("STATION_DB", DATA_DIR / "station.db"))

DEFAULTS: dict[str, object] = {
    "run_mode": "demo",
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
    "inference_mode": "local",
    "inference_url": "http://10.20.21.15:8095",
    "inference_model": "/opt/vision-identify/models/detector.pt",
    "inference_model_name": "yolov8n",
    "inference_conf": 0.40,
    "inference_timeout_ms": 2500,
    "inference_fallback": True,
    "stack_red": False,
    "stack_amber": True,
    "stack_green": False,
    "stack_buzzer": False,
}

SEED_SKUS = [
    ("UTM-MAIL-300", "Mailer carton 300", "9551003000018", "CTN"),
    ("UTM-POLY-A5", "Poly mailer A5", "9551003000025", "EA"),
    ("UTM-TAPE-48", "Packing tape 48 mm", "9551003000032", "RL"),
    ("UTM-VOID-200", "Void fill 200", "9551003000049", "PK"),
]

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
            humidity REAL NOT NULL,
            simulated INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS trials (
            id INTEGER PRIMARY KEY,
            ts TEXT NOT NULL,
            request TEXT NOT NULL,
            response TEXT NOT NULL,
            latency_ms REAL,
            simulated INTEGER NOT NULL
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
        """
    )
    count = conn.execute("SELECT COUNT(*) AS n FROM skus").fetchone()["n"]
    if count == 0:
        ts = now_iso()
        conn.executemany(
            "INSERT INTO skus (sku, name, barcode, uom, model_status, created_at, updated_at) VALUES (?, ?, ?, ?, 'untrained', ?, ?)",
            [(sku, name, barcode, uom, ts, ts) for sku, name, barcode, uom in SEED_SKUS],
        )
    tele = conn.execute("SELECT COUNT(*) AS n FROM telemetry").fetchone()["n"]
    if tele == 0:
        _seed_telemetry(conn)
    conn.commit()


def _seed_telemetry(conn: sqlite3.Connection) -> None:
    start = datetime.now(timezone.utc) - timedelta(minutes=24)
    rows = []
    temp = 24.1
    hum = 48.5
    for i in range(48):
        ts = (start + timedelta(seconds=30 * i)).isoformat(timespec="seconds")
        temp = max(22.4, min(26.2, temp + ((i % 5) - 2) * 0.06))
        hum = max(42.0, min(58.0, hum + ((i % 7) - 3) * 0.15))
        rows.append((ts, round(temp, 2), round(hum, 1), 1))
    conn.executemany(
        "INSERT INTO telemetry (ts, temp_c, humidity, simulated) VALUES (?, ?, ?, ?)",
        rows,
    )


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
    src["mqtt_password_set"] = bool(password)
    src["pi_token_set"] = bool(token)
    return src


def lamps_from(settings: dict) -> dict:
    return {
        "red": bool(settings["stack_red"]),
        "amber": bool(settings["stack_amber"]),
        "green": bool(settings["stack_green"]),
        "buzzer": bool(settings["stack_buzzer"]),
    }
