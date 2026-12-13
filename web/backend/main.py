"""UTM station web API. Demo simulation and live proxy to the Pi agent."""

from __future__ import annotations

import asyncio
import io
import json
import os
import random
import threading
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

import db
import media

app = FastAPI(title="UTM station", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR = Path(os.environ.get("STATIC_DIR", ""))
if not STATIC_DIR:
    candidate = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    STATIC_DIR = candidate if candidate.exists() else Path()

_blink_lock = threading.Lock()
_blinking = False
_train_lock = threading.Lock()
_live_cache = {"at": 0.0, "pi": None, "error": None}
_detections: list[dict] = []


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SettingsPatch(BaseModel):
    run_mode: str | None = None
    station_mode: str | None = None
    pi_host: str | None = None
    pi_port: int | None = None
    pi_token: str | None = None
    clear_pi_token: bool = False
    mqtt_host: str | None = None
    mqtt_port: int | None = None
    mqtt_username: str | None = None
    mqtt_password: str | None = None
    clear_mqtt_password: bool = False
    identify_delay: float | None = None
    topic_identify: str | None = None
    topic_ack: str | None = None
    topic_master: str | None = None
    topic_control: str | None = None
    topic_status: str | None = None
    trainserver_url: str | None = None
    inference_mode: str | None = None
    inference_url: str | None = None
    inference_model: str | None = None
    inference_model_name: str | None = None
    inference_conf: float | None = None
    inference_timeout_ms: int | None = None
    inference_fallback: bool | None = None


class SkuIn(BaseModel):
    sku: str
    name: str
    barcode: str
    uom: str = "EA"


class BBoxIn(BaseModel):
    bbox: list[float] = Field(min_length=4, max_length=4)


class CaptureIn(BaseModel):
    sku_id: int


class ModeIn(BaseModel):
    mode: str


class LampIn(BaseModel):
    red: bool | None = None
    amber: bool | None = None
    green: bool | None = None
    buzzer: bool | None = None


class RunModeIn(BaseModel):
    run_mode: str


class ConnectIn(BaseModel):
    pi_host: str | None = None
    pi_port: int | None = None
    pi_token: str | None = None
    use_stored_token: bool = True
    mqtt_host: str | None = None
    mqtt_port: int | None = None
    mqtt_username: str | None = None
    mqtt_password: str | None = None
    use_stored_password: bool = True
    identify_delay: float | None = None
    topic_identify: str | None = None
    topic_ack: str | None = None
    topic_master: str | None = None
    topic_control: str | None = None
    topic_status: str | None = None
    trainserver_url: str | None = None


class InferenceIn(BaseModel):
    inference_mode: str | None = None
    inference_url: str | None = None
    inference_model: str | None = None
    inference_model_name: str | None = None
    inference_conf: float | None = None
    inference_timeout_ms: int | None = None
    inference_fallback: bool | None = None


def _validate_settings(patch: dict) -> None:
    if "run_mode" in patch and patch["run_mode"] not in ("demo", "live"):
        raise HTTPException(400, "Run mode must be demo or live")
    if "station_mode" in patch and patch["station_mode"] not in ("ui", "responder"):
        raise HTTPException(400, "Station mode must be ui or responder")
    if "pi_port" in patch and not (1 <= int(patch["pi_port"]) <= 65535):
        raise HTTPException(400, "Pi port is out of range")
    if "mqtt_port" in patch and not (1 <= int(patch["mqtt_port"]) <= 65535):
        raise HTTPException(400, "Broker port is out of range")
    if "identify_delay" in patch and not (0 <= float(patch["identify_delay"]) <= 8):
        raise HTTPException(400, "Identify delay must be between 0 and 8 seconds")
    if "inference_mode" in patch and patch["inference_mode"] not in ("local", "remote"):
        raise HTTPException(400, "Inference mode must be local or remote")
    if "inference_conf" in patch and not (0.05 <= float(patch["inference_conf"]) <= 0.95):
        raise HTTPException(400, "Confidence must be between 0.05 and 0.95")
    if "inference_timeout_ms" in patch and not (200 <= int(patch["inference_timeout_ms"]) <= 4500):
        raise HTTPException(400, "Timeout must stay inside the 5 s NOREAD window")
    for key in ("pi_host", "mqtt_host"):
        if key in patch and not str(patch[key]).strip():
            raise HTTPException(400, "Host is required")


def _apply_mode_lamps(mode: str) -> dict:
    if mode == "responder":
        return {"stack_green": True, "stack_amber": False, "station_mode": mode}
    return {"stack_green": False, "stack_amber": True, "station_mode": mode}


def pi_base(settings: dict) -> str:
    return f"http://{settings['pi_host']}:{int(settings['pi_port'])}"


def pi_headers(settings: dict, token: str | None = None) -> dict:
    value = settings.get("pi_token") if token is None else token
    if value:
        return {"Authorization": f"Bearer {value}"}
    return {}


def _sku_rows(q: str | None = None) -> list[dict]:
    conn = db.get_conn()
    sql = """
        SELECT s.*, (SELECT COUNT(*) FROM samples m WHERE m.sku_id = s.id) AS samples
        FROM skus s
    """
    args: list = []
    if q:
        sql += " WHERE s.sku LIKE ? OR s.name LIKE ? OR s.barcode LIKE ?"
        like = f"%{q.strip()}%"
        args = [like, like, like]
    sql += " ORDER BY s.sku"
    return [dict(row) for row in conn.execute(sql, args)]


import sqlite3 as _sqlite3


def _sample_dict(row) -> dict:
    item = dict(row)
    item["bbox"] = json.loads(item["bbox"]) if item.get("bbox") else None
    item["image_url"] = f"/api/samples/{item['id']}/image"
    return item


def _latest_telemetry(simulated: bool | None) -> dict | None:
    conn = db.get_conn()
    if simulated is None:
        row = conn.execute("SELECT * FROM telemetry ORDER BY id DESC LIMIT 1").fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM telemetry WHERE simulated = ? ORDER BY id DESC LIMIT 1",
            (1 if simulated else 0,),
        ).fetchone()
    return dict(row) if row else None


def _history(simulated: bool, limit: int = 80) -> list[dict]:
    conn = db.get_conn()
    rows = conn.execute(
        "SELECT ts, temp_c, humidity, simulated FROM telemetry WHERE simulated = ? ORDER BY id DESC LIMIT ?",
        (1 if simulated else 0, limit),
    ).fetchall()
    return [dict(r) for r in reversed(rows)]


def _tick_demo_telemetry() -> None:
    settings = db.get_settings()
    if settings["run_mode"] != "demo":
        return
    last = _latest_telemetry(True)
    if last:
        prev = datetime.fromisoformat(last["ts"])
        if prev.tzinfo is None:
            prev = prev.replace(tzinfo=timezone.utc)
        if (datetime.now(timezone.utc) - prev).total_seconds() < 3:
            return
    temp = (last["temp_c"] if last else 24.2) + random.uniform(-0.12, 0.12)
    hum = (last["humidity"] if last else 49.0) + random.uniform(-0.35, 0.35)
    temp = round(max(22.0, min(27.5, temp)), 2)
    hum = round(max(38.0, min(62.0, hum)), 1)
    conn = db.get_conn()
    conn.execute(
        "INSERT INTO telemetry (ts, temp_c, humidity, simulated) VALUES (?, ?, ?, 1)",
        (iso_now(), temp, hum),
    )
    conn.execute("DELETE FROM telemetry WHERE id NOT IN (SELECT id FROM telemetry ORDER BY id DESC LIMIT 500)")
    conn.commit()


def _pull_live_telemetry(settings: dict) -> dict | None:
    try:
        response = httpx.get(
            f"{pi_base(settings)}/api/telemetry",
            headers=pi_headers(settings),
            timeout=2.5,
        )
        response.raise_for_status()
        payload = response.json()
        temp = float(payload["temp_c"])
        hum = float(payload["humidity"])
        simulated = 1 if payload.get("simulated") else 0
        conn = db.get_conn()
        conn.execute(
            "INSERT INTO telemetry (ts, temp_c, humidity, simulated) VALUES (?, ?, ?, ?)",
            (iso_now(), round(temp, 2), round(hum, 1), simulated),
        )
        conn.commit()
        _live_cache["error"] = None
        return payload
    except Exception as exc:  # noqa: BLE001 — surface the Pi error to the operator
        _live_cache["error"] = str(exc)
        return None


def _demo_detection(settings: dict | None = None) -> dict:
    bbox = media.current_bbox()
    conn = db.get_conn()
    row = conn.execute("SELECT sku FROM skus ORDER BY sku LIMIT 1").fetchone()
    label = row["sku"] if row else "parcel"
    return {
        "label": label,
        "conf": 0.86,
        "bbox": bbox,
        "simulated": True,
    }


def _remember_detections(items: list[dict]) -> None:
    global _detections
    _detections = items


def _config_payload(settings: dict) -> dict:
    skus = _sku_rows()
    return {
        "mqtt_host": settings["mqtt_host"],
        "mqtt_port": settings["mqtt_port"],
        "mqtt_username": settings["mqtt_username"],
        "mqtt_password": settings["mqtt_password"],
        "identify_delay": settings["identify_delay"],
        "topic_identify": settings["topic_identify"],
        "topic_ack": settings["topic_ack"],
        "topic_master": settings["topic_master"],
        "topic_control": settings["topic_control"],
        "topic_status": settings["topic_status"],
        "trainserver_url": settings["trainserver_url"],
        "inference_mode": settings["inference_mode"],
        "inference_url": settings["inference_url"],
        "inference_model": settings["inference_model"],
        "inference_model_name": settings["inference_model_name"],
        "inference_conf": settings["inference_conf"],
        "inference_timeout_ms": settings["inference_timeout_ms"],
        "inference_fallback": settings["inference_fallback"],
        "barcodes": [
            {"sku": row["sku"], "uom": row["uom"], "barcode": row["barcode"], "qtyPerUom": 1}
            for row in skus
        ],
    }


def _master_payload() -> dict:
    return {
        "id": f"sync-{int(time.time())}",
        "syncType": "full",
        "barcodes": [
            {"sku": row["sku"], "uom": row["uom"], "barcode": row["barcode"], "qtyPerUom": 1}
            for row in _sku_rows()
        ],
    }


def _map_detection(label: str) -> tuple[str | None, str]:
    conn = db.get_conn()
    row = conn.execute("SELECT * FROM skus WHERE sku = ?", (label,)).fetchone()
    if row is None:
        return None, f"No barcode for {label}"
    return row["barcode"], "identified"


def _broker_test(host: str, port: int, username: str, password: str) -> dict:
    import socket

    from paho.mqtt.client import CallbackAPIVersion, Client

    probe = socket.socket()
    probe.settimeout(1.5)
    try:
        probe.connect((host, int(port)))
    except OSError as exc:
        return {"ok": False, "detail": f"Could not reach {host}:{port} ({exc})"}
    finally:
        probe.close()

    done = threading.Event()
    result = {"ok": False, "detail": "Timed out waiting for the broker"}

    def on_connect(client, userdata, flags, reason_code, properties):  # noqa: ANN001
        value = getattr(reason_code, "value", reason_code)
        try:
            ok = int(value) == 0
        except (TypeError, ValueError):
            ok = str(reason_code) in ("Success", "0")
        result["ok"] = ok
        result["detail"] = "Broker accepted the connection" if ok else f"Broker refused the connection ({reason_code})"
        done.set()

    client = Client(CallbackAPIVersion.VERSION2, client_id=f"utm-station-test-{int(time.time())}")
    if username:
        client.username_pw_set(username, password or None)
    client.on_connect = on_connect
    try:
        client.connect(host, int(port), keepalive=10)
        client.loop_start()
        done.wait(3.0)
        client.loop_stop()
        try:
            client.disconnect()
        except Exception:
            pass
    except Exception as exc:  # noqa: BLE001
        result["ok"] = False
        result["detail"] = f"Could not reach {host}:{port} ({exc})"
    return result


def _annotated_samples() -> list[dict]:
    conn = db.get_conn()
    rows = conn.execute(
        """
        SELECT m.*, s.sku FROM samples m
        JOIN skus s ON s.id = m.sku_id
        WHERE m.bbox IS NOT NULL
        ORDER BY m.id
        """
    ).fetchall()
    return [_sample_dict(row) | {"sku": row["sku"]} for row in rows]


def _append_train_log(job_id: int, line: str, progress: float, status: str) -> None:
    with db._lock:
        _append_train_log_unlocked(job_id, line, progress, status)


def _append_train_log_unlocked(job_id: int, line: str, progress: float, status: str) -> None:
    conn = db.get_conn()
    row = conn.execute("SELECT log FROM train_jobs WHERE id = ?", (job_id,)).fetchone()
    log = (row["log"] + "\n" if row and row["log"] else "") + line
    finished = iso_now() if status in ("done", "failed") else None
    conn.execute(
        "UPDATE train_jobs SET log = ?, progress = ?, status = ?, finished_at = COALESCE(?, finished_at) WHERE id = ?",
        (log, progress, status, finished, job_id),
    )
    conn.commit()


def _run_demo_train(job_id: int, classes: list[str], count: int) -> None:
    lines = [
        f"Dataset {count} annotated images, {len(classes)} classes",
        "mosaic off" if count < 60 else "mosaic on",
        "device CPU  demo trainer",
    ]
    for line in lines:
        _append_train_log(job_id, line, 0.05, "running")
        time.sleep(0.25)
    epochs = 8
    for epoch in range(1, epochs + 1):
        loss = round(2.4 - epoch * 0.22, 3)
        _append_train_log(
            job_id,
            f"epoch {epoch}/{epochs}  box_loss {loss:.3f}  cls_loss {max(0.2, loss - 0.4):.3f}",
            epoch / epochs,
            "running",
        )
        time.sleep(0.35)
    _append_train_log(job_id, "weights demo-detector.pt  mAP50 0.81", 1, "done")
    conn = db.get_conn()
    conn.execute(
        "UPDATE skus SET model_status = 'ready', updated_at = ? WHERE sku IN ({})".format(
            ",".join("?" * len(classes))
        ),
        (iso_now(), *classes),
    )
    conn.commit()


def _forward_train(job_id: int, settings: dict, blob: bytes) -> None:
    url = settings["inference_url"].rstrip("/") + "/train"
    if settings["inference_mode"] != "remote":
        url = pi_base(settings) + "/api/train"
    try:
        response = httpx.post(url, files={"dataset": ("dataset.zip", blob, "application/zip")}, timeout=30)
        response.raise_for_status()
        payload = response.json()
        _append_train_log(job_id, f"Queued on {url} as job {payload.get('job_id', '')}".strip(), 0.1, "running")
        remote_id = payload.get("job_id")
        status_url = url.rsplit("/", 1)[0] + "/train/status"
        if settings["inference_mode"] != "remote":
            status_url = pi_base(settings) + "/api/train/status"
        for _ in range(120):
            time.sleep(1)
            probe = httpx.get(status_url, params={"job_id": remote_id} if remote_id else None, timeout=5)
            body = probe.json()
            progress = float(body.get("progress") or 0)
            status = body.get("status") or "running"
            log_tail = body.get("log") or ""
            if log_tail:
                conn = db.get_conn()
                conn.execute("UPDATE train_jobs SET log = ?, progress = ?, status = ? WHERE id = ?", (log_tail, progress, "running" if status == "running" else status, job_id))
                conn.commit()
            if status in ("done", "failed"):
                if status == "done":
                    classes = body.get("classes") or []
                    if classes:
                        conn = db.get_conn()
                        conn.execute(
                            "UPDATE skus SET model_status = 'ready', updated_at = ? WHERE sku IN ({})".format(
                                ",".join("?" * len(classes))
                            ),
                            (iso_now(), *classes),
                        )
                        conn.commit()
                return
        _append_train_log(job_id, "Training status timed out", 1, "failed")
    except Exception as exc:  # noqa: BLE001
        _append_train_log(job_id, f"Training request failed: {exc}", 1, "failed")
        conn = db.get_conn()
        conn.execute("UPDATE skus SET model_status = 'failed', updated_at = ? WHERE model_status = 'training'", (iso_now(),))
        conn.commit()


def _build_dataset_zip(samples: list[dict]) -> tuple[bytes, list[str]]:
    classes = sorted({sample["sku"] for sample in samples})
    index = {name: i for i, name in enumerate(classes)}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("classes.json", json.dumps(classes))
        for sample in samples:
            path = Path(sample["image_path"])
            archive.write(path, f"images/{sample['id']}.jpg")
            x1, y1, x2, y2 = sample["bbox"]
            cx = (x1 + x2) / 2
            cy = (y1 + y2) / 2
            w = max(0.001, x2 - x1)
            h = max(0.001, y2 - y1)
            archive.writestr(
                f"labels/{sample['id']}.txt",
                f"{index[sample['sku']]} {cx:.6f} {cy:.6f} {w:.6f} {h:.6f}\n",
            )
    return buf.getvalue(), classes


@app.on_event("startup")
def _startup() -> None:
    db.get_conn()


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "service": "utm-station-web"}


@app.get("/api/status")
def status() -> dict:
    settings = db.get_settings()
    if settings["run_mode"] == "demo":
        _tick_demo_telemetry()
        point = _latest_telemetry(True)
        simulated = True
        pi_error = None
    else:
        _pull_live_telemetry(settings)
        point = _latest_telemetry(False) or _latest_telemetry(None)
        simulated = bool(point["simulated"]) if point else False
        pi_error = _live_cache["error"]
    detection = _demo_detection(settings) if settings["run_mode"] == "demo" else (_detections[0] if _detections else None)
    if settings["run_mode"] == "demo" and detection:
        _remember_detections([detection])
    return {
        "run_mode": settings["run_mode"],
        "station_mode": settings["station_mode"],
        "simulated": settings["run_mode"] == "demo",
        "stacklight": {**db.lamps_from(settings), "blinking": _blinking},
        "telemetry": None
        if point is None
        else {
            "temp_c": point["temp_c"],
            "humidity": point["humidity"],
            "ts": point["ts"],
            "simulated": bool(point["simulated"]),
        },
        "telemetry_simulated": simulated,
        "pi_host": settings["pi_host"],
        "pi_port": settings["pi_port"],
        "inference_mode": settings["inference_mode"],
        "pi_error": pi_error,
        "detection": detection,
        "server_time": iso_now(),
    }


@app.get("/api/settings")
def read_settings() -> dict:
    return db.public_settings()


@app.put("/api/settings")
def write_settings(body: SettingsPatch) -> dict:
    current = db.get_settings()
    patch = body.model_dump(exclude_none=True)
    patch.pop("clear_pi_token", None)
    patch.pop("clear_mqtt_password", None)
    if body.pi_token == "":
        patch.pop("pi_token", None)
    if body.mqtt_password == "":
        patch.pop("mqtt_password", None)
    if body.clear_pi_token:
        patch["pi_token"] = ""
    if body.clear_mqtt_password:
        patch["mqtt_password"] = ""
    if "station_mode" in patch and patch["station_mode"] != current["station_mode"]:
        if current["run_mode"] == "live" and "run_mode" not in patch:
            _push_mode(current, patch["station_mode"])
        patch.update(_apply_mode_lamps(patch["station_mode"]))
    _validate_settings(patch)
    updated = db.update_settings(patch)
    return db.public_settings(updated)


@app.post("/api/run-mode")
def set_run_mode(body: RunModeIn) -> dict:
    if body.run_mode not in ("demo", "live"):
        raise HTTPException(400, "Run mode must be demo or live")
    updated = db.update_settings({"run_mode": body.run_mode})
    return {"run_mode": updated["run_mode"], "simulated": updated["run_mode"] == "demo"}


def _push_mode(settings: dict, mode: str) -> dict:
    response = httpx.post(
        f"{pi_base(settings)}/api/mode",
        headers=pi_headers(settings),
        json={"mode": mode},
        timeout=4,
    )
    response.raise_for_status()
    return response.json()


@app.post("/api/mode")
def set_mode(body: ModeIn) -> dict:
    if body.mode not in ("ui", "responder"):
        raise HTTPException(400, "Station mode must be ui or responder")
    settings = db.get_settings()
    remote = None
    if settings["run_mode"] == "live":
        try:
            remote = _push_mode(settings, body.mode)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"Pi agent did not change mode ({exc})") from exc
    patch = _apply_mode_lamps(body.mode)
    if remote and "stacklight" in remote:
        lamps = remote["stacklight"]
        patch.update(
            {
                "stack_red": lamps.get("red", False),
                "stack_amber": lamps.get("amber", False),
                "stack_green": lamps.get("green", False),
                "stack_buzzer": lamps.get("buzzer", False),
            }
        )
    updated = db.update_settings(patch)
    return {
        "mode": updated["station_mode"],
        "stacklight": db.lamps_from(updated),
        "simulated": settings["run_mode"] == "demo",
    }


@app.get("/api/stacklight")
def get_stacklight() -> dict:
    settings = db.get_settings()
    if settings["run_mode"] == "live":
        try:
            response = httpx.get(f"{pi_base(settings)}/api/stacklight", headers=pi_headers(settings), timeout=3)
            response.raise_for_status()
            lamps = response.json()
            db.update_settings(
                {
                    "stack_red": bool(lamps.get("red")),
                    "stack_amber": bool(lamps.get("amber")),
                    "stack_green": bool(lamps.get("green")),
                    "stack_buzzer": bool(lamps.get("buzzer")),
                }
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"Pi stacklight did not respond ({exc})") from exc
        settings = db.get_settings()
    return {**db.lamps_from(settings), "blinking": _blinking, "simulated": settings["run_mode"] == "demo"}


def _write_lamps(values: dict) -> dict:
    settings = db.get_settings()
    if settings["run_mode"] == "live":
        try:
            response = httpx.post(
                f"{pi_base(settings)}/api/stacklight",
                headers=pi_headers(settings),
                json=values,
                timeout=3,
            )
            response.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"Pi stacklight did not accept the change ({exc})") from exc
    patch = {}
    for name, key in (("red", "stack_red"), ("amber", "stack_amber"), ("green", "stack_green"), ("buzzer", "stack_buzzer")):
        if name in values:
            patch[key] = bool(values[name])
    updated = db.update_settings(patch)
    return {**db.lamps_from(updated), "blinking": _blinking, "simulated": settings["run_mode"] == "demo"}


@app.post("/api/stacklight")
def set_stacklight(body: LampIn) -> dict:
    values = {k: v for k, v in body.model_dump().items() if v is not None}
    if not values:
        raise HTTPException(400, "No lamp was included")
    return _write_lamps(values)


def _blink_worker(previous: dict) -> None:
    global _blinking
    try:
        for i in range(6):
            on = i % 2 == 0
            db.update_settings({"stack_red": on, "stack_amber": on, "stack_green": on})
            time.sleep(0.35)
        db.update_settings(
            {
                "stack_red": previous["red"],
                "stack_amber": previous["amber"],
                "stack_green": previous["green"],
                "stack_buzzer": previous["buzzer"],
            }
        )
    finally:
        with _blink_lock:
            _blinking = False


@app.post("/api/stacklight/blink")
def blink_stacklight() -> dict:
    global _blinking
    settings = db.get_settings()
    if settings["run_mode"] == "live":
        try:
            response = httpx.post(f"{pi_base(settings)}/api/stacklight/blink", headers=pi_headers(settings), timeout=4)
            response.raise_for_status()
            return response.json() | {"simulated": False}
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"Pi stacklight did not blink ({exc})") from exc
    with _blink_lock:
        if not _blinking:
            _blinking = True
            previous = db.lamps_from(settings)
            threading.Thread(target=_blink_worker, args=(previous,), daemon=True).start()
    return {"ok": True, "blinking": True, "simulated": True}


@app.post("/api/stacklight/off")
def stacklight_off() -> dict:
    settings = db.get_settings()
    if settings["run_mode"] == "live":
        try:
            response = httpx.post(f"{pi_base(settings)}/api/stacklight/off", headers=pi_headers(settings), timeout=3)
            response.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"Pi stacklight did not turn off ({exc})") from exc
    updated = db.update_settings(
        {"stack_red": False, "stack_amber": False, "stack_green": False, "stack_buzzer": False}
    )
    return {**db.lamps_from(updated), "blinking": False, "simulated": settings["run_mode"] == "demo"}


@app.get("/api/telemetry")
def telemetry(limit: int = 80) -> dict:
    settings = db.get_settings()
    if settings["run_mode"] == "demo":
        _tick_demo_telemetry()
        point = _latest_telemetry(True)
        history = _history(True, limit)
        simulated = True
    else:
        _pull_live_telemetry(settings)
        point = _latest_telemetry(False)
        history = _history(False, limit)
        simulated = False
    return {
        "current": None
        if point is None
        else {"temp_c": point["temp_c"], "humidity": point["humidity"], "ts": point["ts"], "simulated": bool(point["simulated"])},
        "history": history,
        "simulated": simulated,
    }


@app.get("/api/camera/snapshot")
def snapshot() -> Response:
    settings = db.get_settings()
    if settings["run_mode"] == "demo":
        frame, _bbox = media.render()
        return Response(content=frame, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    try:
        response = httpx.get(f"{pi_base(settings)}/api/camera/snapshot", headers=pi_headers(settings), timeout=5)
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"Pi camera did not return a frame ({exc})") from exc
    return Response(content=response.content, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/camera/stream")
async def stream():
    settings = db.get_settings()
    if settings["run_mode"] == "demo":

        async def demo_frames():
            while True:
                frame, _bbox = media.render()
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
                await asyncio.sleep(0.12)

        return StreamingResponse(demo_frames(), media_type="multipart/x-mixed-replace; boundary=frame")

    async def proxy():
        try:
            async with httpx.AsyncClient(timeout=None) as client:
                async with client.stream(
                    "GET",
                    f"{pi_base(settings)}/api/camera/stream",
                    headers=pi_headers(settings),
                ) as response:
                    response.raise_for_status()
                    async for chunk in response.aiter_bytes():
                        yield chunk
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"Pi camera stream stopped ({exc})") from exc

    return StreamingResponse(proxy(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.get("/api/detections")
def detections() -> dict:
    settings = db.get_settings()
    if settings["run_mode"] == "demo":
        item = _demo_detection(settings)
        _remember_detections([item])
        return {"detections": [item], "simulated": True}
    return {"detections": _detections, "simulated": False}


@app.get("/api/skus")
def list_skus(q: str | None = None) -> dict:
    return {"skus": _sku_rows(q)}


@app.post("/api/skus")
def create_sku(body: SkuIn) -> dict:
    sku = body.sku.strip()
    name = body.name.strip()
    barcode = body.barcode.strip()
    uom = body.uom.strip() or "EA"
    if not sku or not name or not barcode:
        raise HTTPException(400, "SKU, product name, and barcode are required")
    ts = iso_now()
    conn = db.get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO skus (sku, name, barcode, uom, model_status, created_at, updated_at) VALUES (?, ?, ?, ?, 'untrained', ?, ?)",
            (sku, name, barcode, uom, ts, ts),
        )
        conn.commit()
    except _sqlite3.IntegrityError as exc:
        raise HTTPException(409, "That SKU already exists") from exc
    row = conn.execute(
        "SELECT s.*, 0 AS samples FROM skus s WHERE s.id = ?",
        (cur.lastrowid,),
    ).fetchone()
    return dict(row)


@app.put("/api/skus/{sku_id}")
def update_sku(sku_id: int, body: SkuIn) -> dict:
    sku = body.sku.strip()
    name = body.name.strip()
    barcode = body.barcode.strip()
    uom = body.uom.strip() or "EA"
    if not sku or not name or not barcode:
        raise HTTPException(400, "SKU, product name, and barcode are required")
    conn = db.get_conn()
    found = conn.execute("SELECT id FROM skus WHERE id = ?", (sku_id,)).fetchone()
    if found is None:
        raise HTTPException(404, "SKU was not found")
    try:
        conn.execute(
            "UPDATE skus SET sku = ?, name = ?, barcode = ?, uom = ?, updated_at = ? WHERE id = ?",
            (sku, name, barcode, uom, iso_now(), sku_id),
        )
        conn.commit()
    except _sqlite3.IntegrityError as exc:
        raise HTTPException(409, "That SKU already exists") from exc
    row = conn.execute(
        """
        SELECT s.*, (SELECT COUNT(*) FROM samples m WHERE m.sku_id = s.id) AS samples
        FROM skus s WHERE s.id = ?
        """,
        (sku_id,),
    ).fetchone()
    return dict(row)


@app.delete("/api/skus/{sku_id}")
def delete_sku(sku_id: int) -> dict:
    conn = db.get_conn()
    rows = conn.execute("SELECT image_path FROM samples WHERE sku_id = ?", (sku_id,)).fetchall()
    cur = conn.execute("DELETE FROM skus WHERE id = ?", (sku_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(404, "SKU was not found")
    for row in rows:
        path = Path(row["image_path"])
        if path.exists():
            path.unlink()
    return {"ok": True}


@app.get("/api/skus/export")
def export_skus() -> dict:
    return {
        "skus": [
            {
                "sku": row["sku"],
                "name": row["name"],
                "barcode": row["barcode"],
                "uom": row["uom"],
                "model_status": row["model_status"],
                "samples": row["samples"],
            }
            for row in _sku_rows()
        ]
    }


@app.post("/api/skus/import")
async def import_skus(file: UploadFile = File(...)) -> dict:
    raw = await file.read()
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(400, "Import file is not JSON") from exc
    if isinstance(payload, dict) and "barcodes" in payload:
        items = []
        for entry in payload["barcodes"]:
            items.append(
                {
                    "sku": entry.get("sku", ""),
                    "name": entry.get("name") or entry.get("sku", ""),
                    "barcode": entry.get("barcode", ""),
                    "uom": entry.get("uom") or "EA",
                }
            )
    elif isinstance(payload, dict) and "skus" in payload:
        items = payload["skus"]
    elif isinstance(payload, list):
        items = payload
    else:
        raise HTTPException(400, "JSON must be a list of products or a master barcode payload")
    conn = db.get_conn()
    upserted = 0
    for item in items:
        sku = str(item.get("sku", "")).strip()
        barcode = str(item.get("barcode", "")).strip()
        name = str(item.get("name") or sku).strip()
        uom = str(item.get("uom") or "EA").strip()
        if not sku or not barcode:
            continue
        ts = iso_now()
        conn.execute(
            """
            INSERT INTO skus (sku, name, barcode, uom, model_status, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'untrained', ?, ?)
            ON CONFLICT(sku) DO UPDATE SET name = excluded.name, barcode = excluded.barcode, uom = excluded.uom, updated_at = excluded.updated_at
            """,
            (sku, name, barcode, uom, ts, ts),
        )
        upserted += 1
    conn.commit()
    return {"ok": True, "upserted": upserted}


@app.post("/api/skus/sync")
def sync_skus() -> dict:
    settings = db.get_settings()
    payload = _master_payload()
    if settings["run_mode"] == "live":
        try:
            response = httpx.post(
                f"{pi_base(settings)}/api/master/sync",
                headers=pi_headers(settings),
                json=payload,
                timeout=5,
            )
            response.raise_for_status()
            remote = response.json()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"Pi did not publish the master sync ({exc})") from exc
        return {"ok": True, "simulated": False, "payload": payload, "broker": remote}
    return {"ok": True, "simulated": True, "payload": payload, "detail": "Simulated master sync"}


@app.get("/api/samples")
def list_samples(sku_id: int) -> dict:
    conn = db.get_conn()
    rows = conn.execute("SELECT * FROM samples WHERE sku_id = ? ORDER BY id DESC", (sku_id,)).fetchall()
    return {"samples": [_sample_dict(row) for row in rows]}


@app.get("/api/samples/{sample_id}/image")
def sample_image(sample_id: int) -> FileResponse:
    conn = db.get_conn()
    row = conn.execute("SELECT image_path FROM samples WHERE id = ?", (sample_id,)).fetchone()
    if row is None or not Path(row["image_path"]).exists():
        raise HTTPException(404, "Sample image was not found")
    return FileResponse(row["image_path"], media_type="image/jpeg")


@app.post("/api/capture")
def capture(body: CaptureIn) -> dict:
    conn = db.get_conn()
    sku = conn.execute("SELECT id FROM skus WHERE id = ?", (body.sku_id,)).fetchone()
    if sku is None:
        raise HTTPException(404, "SKU was not found")
    settings = db.get_settings()
    if settings["run_mode"] == "demo":
        frame, _bbox = media.render()
    else:
        try:
            response = httpx.get(f"{pi_base(settings)}/api/camera/snapshot", headers=pi_headers(settings), timeout=5)
            response.raise_for_status()
            frame = response.content
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"Pi camera did not return a frame ({exc})") from exc
    ts = iso_now()
    cur = conn.execute(
        "INSERT INTO samples (sku_id, image_path, bbox, created_at) VALUES (?, ?, NULL, ?)",
        (body.sku_id, "pending", ts),
    )
    sample_id = cur.lastrowid
    path = db.DATA_DIR / "samples" / f"{sample_id}.jpg"
    path.write_bytes(frame)
    conn.execute("UPDATE samples SET image_path = ? WHERE id = ?", (str(path), sample_id))
    conn.commit()
    row = conn.execute("SELECT * FROM samples WHERE id = ?", (sample_id,)).fetchone()
    return _sample_dict(row)


@app.put("/api/samples/{sample_id}")
def annotate(sample_id: int, body: BBoxIn) -> dict:
    x1, y1, x2, y2 = body.bbox
    if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
        raise HTTPException(400, "Bounding box must be inside the frame")
    conn = db.get_conn()
    cur = conn.execute(
        "UPDATE samples SET bbox = ? WHERE id = ?",
        (json.dumps([x1, y1, x2, y2]), sample_id),
    )
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(404, "Sample was not found")
    row = conn.execute("SELECT * FROM samples WHERE id = ?", (sample_id,)).fetchone()
    return _sample_dict(row)


@app.delete("/api/samples/{sample_id}")
def delete_sample(sample_id: int) -> dict:
    conn = db.get_conn()
    row = conn.execute("SELECT image_path FROM samples WHERE id = ?", (sample_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Sample was not found")
    conn.execute("DELETE FROM samples WHERE id = ?", (sample_id,))
    conn.commit()
    path = Path(row["image_path"])
    if path.exists():
        path.unlink()
    return {"ok": True}


@app.post("/api/train")
def train(sku_id: int | None = None) -> dict:
    samples = _annotated_samples()
    if sku_id is not None:
        owned = [sample for sample in samples if sample["sku_id"] == sku_id]
        if not owned and not samples:
            raise HTTPException(400, "Annotate at least one frame before training")
    if not samples:
        raise HTTPException(400, "Annotate at least one frame before training")
    classes = sorted({sample["sku"] for sample in samples})
    conn = db.get_conn()
    conn.execute(
        "UPDATE skus SET model_status = 'training', updated_at = ? WHERE sku IN ({})".format(",".join("?" * len(classes))),
        (iso_now(), *classes),
    )
    cur = conn.execute(
        "INSERT INTO train_jobs (status, progress, log, message, started_at) VALUES ('running', 0, '', '', ?)",
        (iso_now(),),
    )
    job_id = int(cur.lastrowid)
    conn.commit()
    settings = db.get_settings()
    if settings["run_mode"] == "demo":
        threading.Thread(target=_run_demo_train, args=(job_id, classes, len(samples)), daemon=True).start()
        return {"ok": True, "job_id": job_id, "simulated": True, "classes": classes, "images": len(samples)}
    blob, classes = _build_dataset_zip(samples)
    threading.Thread(target=_forward_train, args=(job_id, settings, blob), daemon=True).start()
    return {"ok": True, "job_id": job_id, "simulated": False, "classes": classes, "images": len(samples)}


@app.get("/api/train/status")
def train_status() -> dict:
    conn = db.get_conn()
    row = conn.execute("SELECT * FROM train_jobs ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return {"status": "idle", "progress": 0, "log": "", "simulated": db.get_settings()["run_mode"] == "demo"}
    item = dict(row)
    item["simulated"] = db.get_settings()["run_mode"] == "demo"
    return item


@app.post("/api/simulate-noread")
def simulate_noread(sku_id: int | None = None) -> dict:
    settings = db.get_settings()
    started = time.perf_counter()
    request = {"id": f"noread-{int(time.time() * 1000)}", "result": 0, "barcode": None}
    if settings["run_mode"] == "live":
        try:
            response = httpx.post(
                f"{pi_base(settings)}/api/simulate-noread",
                headers=pi_headers(settings),
                json={"sku_id": sku_id} if sku_id else {},
                timeout=max(6, settings["identify_delay"] + settings["inference_timeout_ms"] / 1000 + 2),
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"Pi did not complete the dry-run ({exc})") from exc
        return payload | {"simulated": False}
    time.sleep(0.05)
    conn = db.get_conn()
    if sku_id:
        row = conn.execute("SELECT * FROM skus WHERE id = ?", (sku_id,)).fetchone()
    else:
        row = conn.execute("SELECT * FROM skus ORDER BY sku LIMIT 1").fetchone()
    label = row["sku"] if row else "parcel"
    detection = {"label": label, "conf": 0.86, "bbox": media.current_bbox(), "simulated": True}
    _remember_detections([detection])
    barcode, message = _map_detection(label)
    latency_ms = round((time.perf_counter() - started) * 1000, 1)
    ack = {
        "id": request["id"],
        "result": 1 if barcode else 0,
        "barcode": barcode,
        "message": message,
        "timestamp": iso_now(),
    }
    conn.execute(
        "INSERT INTO trials (ts, request, response, latency_ms, simulated) VALUES (?, ?, ?, ?, 1)",
        (iso_now(), json.dumps(request), json.dumps(ack), latency_ms),
    )
    conn.commit()
    device = "CPU: Raspberry Pi 5" if settings["inference_mode"] == "local" else "CUDA: RTX 5090"
    return {
        "ok": True,
        "simulated": True,
        "request": request,
        "ack": ack,
        "detection": detection,
        "latency_ms": latency_ms,
        "device": device,
        "topic": settings["topic_ack"],
    }


@app.get("/api/responder/trials")
def trials(limit: int = 20) -> dict:
    settings = db.get_settings()
    if settings["run_mode"] == "live":
        try:
            response = httpx.get(
                f"{pi_base(settings)}/api/responder/trials",
                headers=pi_headers(settings),
                params={"limit": limit},
                timeout=3,
            )
            response.raise_for_status()
            return response.json() | {"simulated": False}
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"Pi did not return trials ({exc})") from exc
    conn = db.get_conn()
    rows = conn.execute("SELECT * FROM trials ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    items = []
    for row in rows:
        items.append(
            {
                "id": row["id"],
                "ts": row["ts"],
                "request": json.loads(row["request"]),
                "response": json.loads(row["response"]),
                "latency_ms": row["latency_ms"],
                "simulated": bool(row["simulated"]),
            }
        )
    return {"trials": items, "simulated": True}


@app.get("/api/inference")
def get_inference() -> dict:
    settings = db.get_settings()
    return {
        "inference_mode": settings["inference_mode"],
        "inference_url": settings["inference_url"],
        "inference_model": settings["inference_model"],
        "inference_model_name": settings["inference_model_name"],
        "inference_conf": settings["inference_conf"],
        "inference_timeout_ms": settings["inference_timeout_ms"],
        "inference_fallback": settings["inference_fallback"],
    }


@app.put("/api/inference")
def put_inference(body: InferenceIn) -> dict:
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    _validate_settings(patch)
    updated = db.update_settings(patch)
    return {
        "inference_mode": updated["inference_mode"],
        "inference_url": updated["inference_url"],
        "inference_model": updated["inference_model"],
        "inference_model_name": updated["inference_model_name"],
        "inference_conf": updated["inference_conf"],
        "inference_timeout_ms": updated["inference_timeout_ms"],
        "inference_fallback": updated["inference_fallback"],
    }


def _benchmark_demo(settings: dict) -> dict:
    if settings["inference_mode"] == "remote":
        time.sleep(0.028)
        device = "CUDA: RTX 5090"
        gpu_name = "RTX 5090"
    else:
        time.sleep(0.16)
        device = "CPU: Raspberry Pi 5"
        gpu_name = None
    detection = _demo_detection(settings)
    _remember_detections([detection])
    return {
        "ok": True,
        "simulated": True,
        "path": settings["inference_mode"],
        "status": "ready",
        "device": device,
        "gpu_name": gpu_name,
        "model_loaded": True,
        "model_path": settings["inference_model"] if settings["inference_mode"] == "local" else settings["inference_model_name"],
        "latency_ms": None,
        "detections": [detection],
        "fallback": bool(settings["inference_fallback"]),
        "fell_back": False,
    }


@app.post("/api/inference/benchmark")
def benchmark(body: InferenceIn | None = None) -> dict:
    if body is not None:
        patch = {k: v for k, v in body.model_dump().items() if v is not None}
        if patch:
            _validate_settings(patch)
            db.update_settings(patch)
    settings = db.get_settings()
    started = time.perf_counter()
    if settings["run_mode"] == "demo":
        result = _benchmark_demo(settings)
        result["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
        return result
    frame_resp = httpx.get(f"{pi_base(settings)}/api/camera/snapshot", headers=pi_headers(settings), timeout=5)
    frame_resp.raise_for_status()
    frame = frame_resp.content
    timeout = settings["inference_timeout_ms"] / 1000
    fell_back = False
    try:
        if settings["inference_mode"] == "remote":
            response = httpx.post(
                settings["inference_url"].rstrip("/") + "/detect",
                files={"frame": ("frame.jpg", frame, "image/jpeg")},
                data={"conf": str(settings["inference_conf"])},
                timeout=timeout,
            )
            response.raise_for_status()
            payload = response.json()
        else:
            response = httpx.post(
                f"{pi_base(settings)}/api/detect",
                headers=pi_headers(settings),
                data={"conf": str(settings["inference_conf"]), "route": "local"},
                timeout=timeout + 1,
            )
            response.raise_for_status()
            payload = response.json()
    except Exception as exc:  # noqa: BLE001
        if settings["inference_mode"] == "remote" and settings["inference_fallback"]:
            fell_back = True
            try:
                response = httpx.post(
                    f"{pi_base(settings)}/api/detect",
                    headers=pi_headers(settings),
                    data={"conf": str(settings["inference_conf"]), "route": "local"},
                    timeout=timeout + 1,
                )
                response.raise_for_status()
                payload = response.json()
            except Exception as inner:  # noqa: BLE001
                raise HTTPException(502, f"Remote inference failed and the Pi fallback failed ({inner})") from inner
        else:
            raise HTTPException(502, f"Inference path did not respond ({exc})") from exc
    latency_ms = round((time.perf_counter() - started) * 1000, 1)
    detections = payload.get("detections") or []
    _remember_detections(detections)
    return {
        "ok": True,
        "simulated": False,
        "path": "local" if fell_back else settings["inference_mode"],
        "status": "ready" if payload.get("model_loaded", True) else "degraded",
        "device": payload.get("device"),
        "gpu_name": payload.get("gpu_name"),
        "model_loaded": payload.get("model_loaded", True),
        "model_path": payload.get("model_path") or settings["inference_model"],
        "latency_ms": payload.get("latency_ms", latency_ms),
        "detections": detections,
        "fallback": bool(settings["inference_fallback"]),
        "fell_back": fell_back,
    }


def _merge_connect(body: ConnectIn) -> dict:
    settings = db.get_settings()
    data = body.model_dump()
    host = data["pi_host"] or settings["pi_host"]
    port = data["pi_port"] or settings["pi_port"]
    token = settings["pi_token"] if data["use_stored_token"] or not data["pi_token"] else data["pi_token"]
    mqtt_host = data["mqtt_host"] or settings["mqtt_host"]
    mqtt_port = data["mqtt_port"] or settings["mqtt_port"]
    username = data["mqtt_username"] if data["mqtt_username"] is not None else settings["mqtt_username"]
    password = settings["mqtt_password"] if data["use_stored_password"] or not data["mqtt_password"] else data["mqtt_password"]
    return {
        "pi_host": host,
        "pi_port": int(port),
        "pi_token": token,
        "mqtt_host": mqtt_host,
        "mqtt_port": int(mqtt_port),
        "mqtt_username": username,
        "mqtt_password": password,
        "identify_delay": data["identify_delay"] if data["identify_delay"] is not None else settings["identify_delay"],
        "topic_identify": data["topic_identify"] or settings["topic_identify"],
        "topic_ack": data["topic_ack"] or settings["topic_ack"],
        "topic_master": data["topic_master"] or settings["topic_master"],
        "topic_control": data["topic_control"] or settings["topic_control"],
        "topic_status": data["topic_status"] or settings["topic_status"],
        "trainserver_url": data["trainserver_url"] if data["trainserver_url"] is not None else settings["trainserver_url"],
    }


@app.post("/api/connect/test-pi")
def test_pi(body: ConnectIn) -> dict:
    merged = _merge_connect(body)
    settings = db.get_settings()
    if settings["run_mode"] == "demo":
        return {
            "ok": True,
            "simulated": True,
            "host": merged["pi_host"],
            "port": merged["pi_port"],
            "capabilities": {
                "camera": True,
                "camera_held": True,
                "device": "/dev/video0",
                "resolution": "1280x720",
                "format": "MJPG",
                "fps": 30,
                "gpio_stacklight": True,
                "stacklight_backend": "mock",
                "dht11": True,
                "dht_backend": "mock",
                "mode": settings["station_mode"],
                "mqtt_connected": False,
            },
            "detail": "Simulated Pi handshake",
        }
    try:
        response = httpx.get(
            f"http://{merged['pi_host']}:{merged['pi_port']}/api/capabilities",
            headers=pi_headers(settings, merged["pi_token"]),
            timeout=3.5,
        )
        response.raise_for_status()
        caps = response.json()
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "simulated": False,
            "host": merged["pi_host"],
            "port": merged["pi_port"],
            "detail": f"Pi agent did not respond. Check {merged['pi_host']} port {merged['pi_port']}",
            "error": str(exc),
        }
    return {
        "ok": True,
        "simulated": False,
        "host": merged["pi_host"],
        "port": merged["pi_port"],
        "capabilities": caps,
        "detail": "Pi agent responded",
    }


@app.post("/api/connect/test-broker")
def test_broker(body: ConnectIn) -> dict:
    merged = _merge_connect(body)
    settings = db.get_settings()
    probed = _broker_test(merged["mqtt_host"], merged["mqtt_port"], merged["mqtt_username"], merged["mqtt_password"])
    if probed["ok"]:
        return {"ok": True, "simulated": False, "host": merged["mqtt_host"], "port": merged["mqtt_port"], "detail": probed["detail"]}
    if settings["run_mode"] == "demo":
        return {
            "ok": True,
            "simulated": True,
            "host": merged["mqtt_host"],
            "port": merged["mqtt_port"],
            "detail": "Simulated broker handshake",
            "probe": probed["detail"],
        }
    return {
        "ok": False,
        "simulated": False,
        "host": merged["mqtt_host"],
        "port": merged["mqtt_port"],
        "detail": probed["detail"],
    }


@app.post("/api/connect/push")
def push_config(body: ConnectIn) -> dict:
    merged = _merge_connect(body)
    patch = {
        "pi_host": merged["pi_host"],
        "pi_port": merged["pi_port"],
        "pi_token": merged["pi_token"],
        "mqtt_host": merged["mqtt_host"],
        "mqtt_port": merged["mqtt_port"],
        "mqtt_username": merged["mqtt_username"],
        "mqtt_password": merged["mqtt_password"],
        "identify_delay": merged["identify_delay"],
        "topic_identify": merged["topic_identify"],
        "topic_ack": merged["topic_ack"],
        "topic_master": merged["topic_master"],
        "topic_control": merged["topic_control"],
        "topic_status": merged["topic_status"],
        "trainserver_url": merged["trainserver_url"],
    }
    _validate_settings(patch)
    updated = db.update_settings(patch)
    payload = _config_payload(updated)
    if updated["run_mode"] == "demo":
        safe = dict(payload)
        safe["mqtt_password"] = ""
        return {"ok": True, "simulated": True, "detail": "Config stored for the next live push", "pushed": safe}
    try:
        response = httpx.post(
            f"{pi_base(updated)}/api/config",
            headers=pi_headers(updated),
            json=payload,
            timeout=5,
        )
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"Pi did not accept the config ({exc})") from exc
    return {"ok": True, "simulated": False, "detail": "Config pushed to the Pi"}


@app.get("/")
def index():
    index_file = STATIC_DIR / "index.html"
    if index_file.is_file():
        return FileResponse(index_file)
    return {"ok": True, "service": "utm-station-web", "ui": "frontend not built"}


@app.get("/{full_path:path}")
def spa(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(404, "Not found")
    if STATIC_DIR:
        target = (STATIC_DIR / full_path).resolve()
        if str(target).startswith(str(STATIC_DIR.resolve())) and target.is_file():
            return FileResponse(target)
        index_file = STATIC_DIR / "index.html"
        if index_file.is_file():
            return FileResponse(index_file)
    raise HTTPException(404, "Not found")
