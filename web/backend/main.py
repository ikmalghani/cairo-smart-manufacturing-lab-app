"""UTM station web API. Proxies the Pi agent, broker, and inference worker."""

from __future__ import annotations

import asyncio
import concurrent.futures
import concurrent.futures.process
import uuid
import csv
import io
import json
import os
import re
import sqlite3
import threading
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

import db
import mqtt_log
import waves
import dataset
import wms_client
import wms_match
import wms_sync
from configsync import compare_push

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

_probe_cache = {"at": 0.0, "url": "", "caps": None, "error": None, "kind": None, "last_seen": None}
_infer_cache = {"at": 0.0, "url": "", "error": None}
_detections: list[dict] = []


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SettingsPatch(BaseModel):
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
    inference_url: str | None = None
    inference_model_name: str | None = None
    inference_conf: float | None = None
    inference_timeout_ms: int | None = None
    wms_base_url: str | None = None
    wms_username: str | None = None
    wms_password: str | None = None
    clear_wms_password: bool = False


class WmsTestIn(BaseModel):
    wms_base_url: str | None = None
    wms_username: str | None = None
    wms_password: str | None = None


class WmsCreateIn(BaseModel):
    wms_sku: str | None = None
    material_number: str | None = None
    description: str | None = None
    category_id: str = "1"
    uom: str | None = None
    uom_id: int | None = None
    barcode: str | None = None


class SkuIn(BaseModel):
    sku: str
    name: str
    barcode: str
    uom: str = "EA"
    asm_sku: str = ""
    asm_description: str = ""


class WaveLineIn(BaseModel):
    sku_id: int
    qty: int
    uom: str = ""


class WaveOrderIn(BaseModel):
    orderNo: str
    consigneeId: str = ""
    route: str = ""
    stop: str = ""
    lines: list[WaveLineIn]


class WaveIn(BaseModel):
    waveNo: str
    warehouseId: str = "WH01"
    orders: list[WaveOrderIn]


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
    inference_url: str | None = None
    inference_model_name: str | None = None
    inference_conf: float | None = None
    inference_timeout_ms: int | None = None


def _validate_settings(patch: dict) -> None:
    if "station_mode" in patch and patch["station_mode"] not in ("ui", "responder"):
        raise HTTPException(400, "Station mode must be ui or responder")
    if "pi_port" in patch and not (1 <= int(patch["pi_port"]) <= 65535):
        raise HTTPException(400, "Pi port is out of range")
    if "mqtt_port" in patch and not (1 <= int(patch["mqtt_port"]) <= 65535):
        raise HTTPException(400, "Broker port is out of range")
    if "identify_delay" in patch and not (0 <= float(patch["identify_delay"]) <= 8):
        raise HTTPException(400, "Identify delay must be between 0 and 8 seconds")
    if "inference_conf" in patch and not (0.05 <= float(patch["inference_conf"]) <= 0.95):
        raise HTTPException(400, "Confidence must be between 0.05 and 0.95")
    if "inference_timeout_ms" in patch and not (200 <= int(patch["inference_timeout_ms"]) <= 4500):
        raise HTTPException(400, "Timeout must stay inside the 5 s NOREAD window")
    for key in ("pi_host", "mqtt_host"):
        if key in patch and not str(patch[key]).strip():
            raise HTTPException(400, "Host is required")


def pi_base(settings: dict) -> str:
    return f"http://{settings['pi_host']}:{int(settings['pi_port'])}"


def pi_unreachable(settings: dict) -> str:
    return f"Pi agent not found at {pi_base(settings)}"


def pi_headers(settings: dict, token: str | None = None) -> dict:
    value = settings.get("pi_token") if token is None else token
    if value:
        return {"Authorization": f"Bearer {value}"}
    return {}


def _empty_lamps(error: str | None) -> dict:
    return {
        "red": False,
        "amber": False,
        "green": False,
        "buzzer": False,
        "blinking": False,
        "available": False,
        "backend": None,
        "error": error,
        "chip": None,
    }


def _translate(exc: Exception, settings: dict) -> HTTPException:
    if isinstance(exc, httpx.HTTPStatusError):
        detail = None
        try:
            body = exc.response.json()
            if isinstance(body, dict) and isinstance(body.get("detail"), str):
                detail = body["detail"]
        except Exception:
            detail = None
        if detail:
            return HTTPException(exc.response.status_code, detail)
    return HTTPException(503, pi_unreachable(settings))


def _sku_rows(q: str | None = None) -> list[dict]:
    conn = db.get_conn()
    sql = """
        SELECT s.*, (SELECT COUNT(*) FROM samples m WHERE m.sku_id = s.id) AS samples
        FROM skus s
    """
    args: list = []
    if q:
        sql += " WHERE s.sku LIKE ? OR s.name LIKE ? OR s.barcode LIKE ? OR s.asm_sku LIKE ? OR s.asm_description LIKE ?"
        like = f"%{q.strip()}%"
        args = [like, like, like, like, like]
    sql += " ORDER BY s.sku"
    return [dict(row) for row in conn.execute(sql, args)]


def _sample_dict(row) -> dict:
    item = dict(row)
    item["bbox"] = json.loads(item["bbox"]) if item.get("bbox") else None
    item["image_url"] = f"/api/samples/{item['id']}/image"
    return item


def _latest_telemetry() -> dict | None:
    conn = db.get_conn()
    row = conn.execute("SELECT id, ts, temp_c, humidity FROM telemetry ORDER BY id DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def _history(limit: int = 80) -> list[dict]:
    conn = db.get_conn()
    rows = conn.execute(
        "SELECT ts, temp_c, humidity FROM telemetry ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(row) for row in reversed(rows)]


def _remember_telemetry(reading: dict | None) -> None:
    if not reading or reading.get("temp_c") is None or reading.get("humidity") is None:
        return
    conn = db.get_conn()
    conn.execute(
        "INSERT INTO telemetry (ts, temp_c, humidity) VALUES (?, ?, ?)",
        (iso_now(), round(float(reading["temp_c"]), 2), round(float(reading["humidity"]), 1)),
    )
    conn.execute("DELETE FROM telemetry WHERE id NOT IN (SELECT id FROM telemetry ORDER BY id DESC LIMIT 500)")
    conn.commit()


def classify_pi_failure(exc: Exception, url: str) -> tuple[str, str]:
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 401:
        return "auth", f"Pi agent at {url} rejected the API token"
    if isinstance(exc, httpx.TimeoutException):
        return "timeout", f"Timed out connecting to {url}"
    if isinstance(exc, httpx.ConnectError):
        text = str(exc).lower()
        if "refused" in text or "errno 111" in text:
            return "refused", f"Connection refused at {url}"
    return "unreachable", f"Pi agent not found at {url}"


def probe_pi(settings: dict, force: bool = False) -> tuple[dict | None, str | None]:
    url = pi_base(settings)
    now = time.monotonic()
    if not force and _probe_cache["url"] == url and now - _probe_cache["at"] < 1.5:
        return _probe_cache["caps"], _probe_cache["error"]
    message = pi_unreachable(settings)
    kind = "unreachable"
    caps = None
    try:
        response = httpx.get(f"{url}/api/capabilities", headers=pi_headers(settings), timeout=2.5)
        if response.status_code == 401:
            kind = "auth"
            message = f"Pi agent at {url} rejected the API token"
        else:
            response.raise_for_status()
            caps = response.json()
            _remember_telemetry(caps.get("telemetry"))
            message = None
            kind = None
    except Exception as exc:  # noqa: BLE001
        caps = None
        kind, message = classify_pi_failure(exc, url)
    update = {"at": now, "url": url, "caps": caps, "error": message, "kind": kind}
    if message is None:
        update["last_seen"] = iso_now()
    _probe_cache.update(update)
    return caps, message


def inference_error(settings: dict, force: bool = False) -> str | None:
    url = str(settings.get("inference_url") or "").rstrip("/")
    if not url:
        return "Inference worker not found"
    now = time.monotonic()
    if not force and _infer_cache["url"] == url and now - _infer_cache["at"] < 4:
        return _infer_cache["error"]
    error = None
    try:
        response = httpx.get(url + "/health", timeout=2.0)
        response.raise_for_status()
    except Exception:
        error = "Inference worker not found"
    _infer_cache.update(at=now, url=url, error=error)
    return error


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
        "inference_url": settings["inference_url"],
        "inference_model_name": settings["inference_model_name"],
        "inference_conf": settings["inference_conf"],
        "inference_timeout_ms": settings["inference_timeout_ms"],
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


def _append_train_log(job_id: int, line: str, progress: float, status: str) -> None:
    with db._lock:
        conn = db.get_conn()
        row = conn.execute("SELECT log FROM train_jobs WHERE id = ?", (job_id,)).fetchone()
        log = (row["log"] + "\n" if row and row["log"] else "") + line
        finished = iso_now() if status in ("done", "failed") else None
        conn.execute(
            "UPDATE train_jobs SET log = ?, progress = ?, status = ?, finished_at = COALESCE(?, finished_at) WHERE id = ?",
            (log, progress, status, finished, job_id),
        )
        conn.commit()


def _train_note(job_id: int, extra: dict) -> None:
    """Keep the run's description (mode, base, target, backup) as JSON in train_jobs.message."""
    with db._lock:
        conn = db.get_conn()
        row = conn.execute("SELECT message FROM train_jobs WHERE id = ?", (job_id,)).fetchone()
        try:
            note = json.loads(row["message"]) if row and row["message"] else {}
        except ValueError:
            note = {}
        note.update(extra)
        conn.execute("UPDATE train_jobs SET message = ? WHERE id = ?", (json.dumps(note), job_id))
        conn.commit()


def _worker_base(settings: dict) -> str:
    return str(settings.get("inference_url") or "").rstrip("/")


def _worker_detail(response: httpx.Response) -> str:
    try:
        body = response.json()
        if isinstance(body, dict) and isinstance(body.get("detail"), str):
            return body["detail"]
    except Exception:
        pass
    return "Inference worker not found"


# Where a fine-tuned model is saved. "overwrite_backup" saves it under the active model's own name after
# keeping a backup of the old file. "new_model" saves it under a new name and leaves the active model alone.
FINETUNE_SAVE = os.environ.get("FINETUNE_SAVE", "overwrite_backup")
_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


def _worker_models(settings: dict) -> dict:
    base = _worker_base(settings)
    if not base:
        raise HTTPException(503, "Inference worker not found")
    try:
        response = httpx.get(base + "/models", timeout=4)
        response.raise_for_status()
        return response.json()
    except Exception as exc:
        raise HTTPException(503, "Inference worker not found") from exc


def _train_plan(mode: str, model_name: str, settings: dict) -> dict:
    """Describe what a training run would do, without starting it. blocked is set when it must not start."""
    if mode not in ("finetune", "scratch"):
        raise HTTPException(400, "mode must be finetune or scratch")
    payload = _worker_models(settings)
    rows = {row.get("name"): row for row in payload.get("models") or []}
    active = payload.get("active") if payload.get("active") in rows else None
    overwrite = FINETUNE_SAVE != "new_model"
    existing = "backup" if overwrite else "protect-imported"
    name = (model_name or "").strip()
    if name.lower().endswith(".pt"):
        name = name[:-3]
    blocked: str | None = None
    editable = True
    if mode == "finetune":
        if not active:
            blocked = "There is no active model to fine-tune. Train from scratch instead."
        elif overwrite:
            name, editable = active, False
        elif not name:
            name = f"{active}-tuned"
    elif not name:
        name = "app-trained"
    row = rows.get(name)
    if blocked is None and not _MODEL_NAME.fullmatch(name):
        blocked = "Model name must use letters, numbers, hyphens, or underscores"
    if blocked is None and row is not None:
        if row.get("origin") == "backup":
            blocked = f"{name} is a backup and will not be overwritten. Choose a different name."
        elif row.get("origin") == "imported" and existing != "backup":
            blocked = f"{name} is an imported model and will not be overwritten. Choose a different name."
    will_backup = row is not None and blocked is None
    if mode == "finetune" and active and overwrite:
        if rows[active].get("origin") == "backup":
            blocked = f"{active} is a backup, so it cannot be fine-tuned in place. Set the model it was taken from as active, or train from scratch."
    if blocked and mode == "finetune" and not active:
        confirm = blocked
    elif mode == "finetune" and overwrite:
        confirm = f"This will train {active} and add the new training to it. A backup of the current version will be kept."
    elif mode == "finetune":
        confirm = f"This will train {active} and save the result as {name}. {active} will not change."
        if will_backup:
            confirm += f" {name} already exists, so a backup of it will be kept."
    else:
        confirm = f"This will train a new model from yolov8n.pt and save it as {name}."
        if will_backup:
            confirm += f" {name} already exists. A backup of the current version will be kept, then it will be replaced."
    return {
        "mode": mode,
        "active": active,
        "target": name,
        "target_editable": editable,
        "target_exists": row is not None,
        "will_backup": will_backup,
        "existing": existing,
        "blocked": blocked,
        "confirm": confirm,
        "becomes_active": True,
    }


TRAIN_POLL_SECONDS = float(os.environ.get("TRAIN_POLL_SECONDS", "2"))
TRAIN_RETRY_SECONDS = float(os.environ.get("TRAIN_RETRY_SECONDS", "3"))
LEGACY_TIMEOUT_LINE = "Training status timed out"
_pollers: dict[int, threading.Thread] = {}
_pollers_lock = threading.Lock()


def _read_note(job_id: int) -> dict:
    row = db.get_conn().execute("SELECT message FROM train_jobs WHERE id = ?", (job_id,)).fetchone()
    try:
        note = json.loads(row["message"]) if row and row["message"] else {}
    except ValueError:
        note = {}
    return note if isinstance(note, dict) else {}


def _mark_skus(status: str, classes: list[str] | None = None) -> None:
    with db._lock:
        conn = db.get_conn()
        if classes:
            conn.execute(
                "UPDATE skus SET model_status = ?, updated_at = ? WHERE sku IN ({})".format(",".join("?" * len(classes))),
                (status, iso_now(), *classes),
            )
        else:
            conn.execute("UPDATE skus SET model_status = ?, updated_at = ? WHERE model_status = 'training'", (status, iso_now()))
        conn.commit()


def _set_job(job_id: int, status: str, log: str, progress: float) -> None:
    with db._lock:
        conn = db.get_conn()
        conn.execute(
            "UPDATE train_jobs SET log = ?, progress = ?, status = ?, finished_at = ? WHERE id = ?",
            (log, progress, status, iso_now() if status in ("done", "failed") else None, job_id),
        )
        conn.commit()


def _restore_skus(job_id: int) -> None:
    """After a cancelled run, put each SKU's model status back to what it was before training started."""
    before = _read_note(job_id).get("prev_status") or {}
    with db._lock:
        conn = db.get_conn()
        for sku, status in before.items():
            conn.execute("UPDATE skus SET model_status = ?, updated_at = ? WHERE sku = ? AND model_status = 'training'", (status, iso_now(), sku))
        conn.execute("UPDATE skus SET model_status = 'untrained', updated_at = ? WHERE model_status = 'training'", (iso_now(),))
        conn.commit()


def _finish_failed(job_id: int, line: str) -> None:
    _append_train_log(job_id, line, 1, "failed")
    _mark_skus("failed")


def _finish_done(job_id: int, body: dict) -> None:
    """The worker saved the model and made it active; mirror that here."""
    note = _read_note(job_id)
    model_name = body.get("model_name") or note.get("model_name")
    if model_name:
        db.update_settings({"inference_model_name": model_name})
    _train_note(job_id, {"backup": body.get("backup")})
    _set_job(job_id, "done", body.get("log") or "", 1)
    _mark_skus("ready", body.get("classes") or [])


def _poll_once(job_id: int) -> bool:
    """One status check against the worker. Returns True once the run has finished either way."""
    note = _read_note(job_id)
    row = db.get_conn().execute("SELECT status FROM train_jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None or row["status"] != "running":
        return True
    base = note.get("worker_url") or _worker_base(db.get_settings())
    remote_id = note.get("remote_id")
    try:
        probe = httpx.get(base + "/train/status", params={"job_id": remote_id} if remote_id else None, timeout=5)
        body = probe.json() if probe.status_code < 400 else {}
    except (httpx.HTTPError, ValueError):
        _train_note(job_id, {"worker_reachable": False})
        return False
    if probe.status_code == 404 or body.get("status") == "idle":
        _finish_failed(job_id, "The worker no longer has this training run. It may have restarted, so the run did not finish.")
        return True
    if probe.status_code >= 400:
        _train_note(job_id, {"worker_reachable": False})
        return False
    if not remote_id and note.get("model_name") and body.get("model_name") not in (None, note.get("model_name")):
        _finish_failed(job_id, "The worker's latest training run is for a different model, so this run's result is unknown.")
        return True
    extra = {
        "worker_reachable": True,
        "epoch": body.get("epoch"),
        "epochs": body.get("epochs"),
        "idle_s": body.get("idle_s"),
        "stall_after_s": body.get("stall_after_s"),
        "error": body.get("error"),
    }
    if not remote_id and body.get("job_id"):
        extra["remote_id"] = body.get("job_id")
    _train_note(job_id, extra)
    status = body.get("status") or "running"
    if status == "done":
        _finish_done(job_id, body)
        return True
    if status == "failed":
        _set_job(job_id, "failed", body.get("log") or "Training failed on the worker", 1)
        _mark_skus("failed")
        return True
    if status == "cancelled":
        _set_job(job_id, "cancelled", body.get("log") or "Training cancelled", 1)
        _restore_skus(job_id)
        return True
    if body.get("log"):
        _set_job(job_id, "running", body["log"], float(body.get("progress") or 0))
    return False


def _poll_train(job_id: int) -> None:
    """Follow a worker run until the worker itself reports done or failed. There is no time limit."""
    while True:
        note_before = _read_note(job_id)
        try:
            finished = _poll_once(job_id)
        except Exception:  # noqa: BLE001
            finished = False
        if finished:
            return
        reachable = _read_note(job_id).get("worker_reachable", note_before.get("worker_reachable", True))
        time.sleep(TRAIN_POLL_SECONDS if reachable else TRAIN_RETRY_SECONDS)


def _ensure_poller(job_id: int) -> None:
    with _pollers_lock:
        current = _pollers.get(job_id)
        if current is not None and current.is_alive():
            return
        thread = threading.Thread(target=_poll_train, args=(job_id,), daemon=True)
        _pollers[job_id] = thread
        thread.start()


def _resume_training() -> None:
    """Follow the latest run after a console restart, or one that the old 2 minute timeout marked failed."""
    conn = db.get_conn()
    row = conn.execute("SELECT * FROM train_jobs ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return
    job_id = int(row["id"])
    if row["status"] == "failed" and (row["log"] or "").rstrip().endswith(LEGACY_TIMEOUT_LINE):
        note = _read_note(job_id)
        if note.get("model_name") and not note.get("legacy_checked"):
            _train_note(job_id, {"legacy_checked": True})
            log = (row["log"] or "").rstrip()[: -len(LEGACY_TIMEOUT_LINE)].rstrip()
            _set_job(job_id, "running", log, float(row["progress"] or 0))
            _ensure_poller(job_id)
        return
    if row["status"] == "running":
        _ensure_poller(job_id)


def _forward_train(job_id: int, settings: dict, blob: bytes, plan: dict) -> None:
    model_name = plan["target"]
    base = _worker_base(settings)
    url = base + "/train"
    try:
        response = httpx.post(
            url,
            files={"dataset": ("dataset.zip", blob, "application/zip")},
            data={
                "model_name": model_name,
                "base": "active" if plan["mode"] == "finetune" else "scratch",
                "existing": plan["existing"],
            },
            timeout=30,
        )
    except httpx.HTTPError:
        _finish_failed(job_id, "Inference worker not found")
        return
    if response.status_code >= 400:
        _finish_failed(job_id, _worker_detail(response))
        return
    payload = response.json()
    _train_note(job_id, {"remote_id": payload.get("job_id"), "worker_url": base, "worker_reachable": True})
    _append_train_log(job_id, f"Queued on {url} as job {payload.get('job_id', '')}".strip(), 0.05, "running")
    _ensure_poller(job_id)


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


def _remember_detections(items: list[dict]) -> None:
    global _detections
    _detections = items


def _push_mode(settings: dict, mode: str) -> dict:
    response = httpx.post(
        f"{pi_base(settings)}/api/mode",
        headers=pi_headers(settings),
        json={"mode": mode},
        timeout=4,
    )
    response.raise_for_status()
    return response.json()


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


@app.on_event("startup")
def _startup() -> None:
    db.get_conn()
    mqtt_log.listener.start()
    waves.sender.start()
    try:
        _resume_training()
    except Exception:  # noqa: BLE001
        pass


@app.on_event("shutdown")
def _shutdown() -> None:
    mqtt_log.listener.stop()
    waves.sender.stop()


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "service": "utm-station-web"}


class MqttLogSettingsIn(BaseModel):
    enabled: bool | None = None
    retain_days: int | None = None
    max_rows: int | None = None


def _mqtt_filters(
    topic: str | None,
    q: str | None,
    start: str | None,
    end: str | None,
    correlation_id: str | None,
):
    return topic or None, q or None, start or None, end or None, correlation_id or None


@app.get("/api/mqtt-log/status")
def mqtt_log_status() -> dict:
    return mqtt_log.listener.status()


@app.get("/api/mqtt-log/settings")
def mqtt_log_settings() -> dict:
    settings = db.get_settings()
    return {
        "enabled": bool(settings["mqtt_log_enabled"]),
        "retain_days": int(settings["mqtt_log_retain_days"]),
        "max_rows": int(settings["mqtt_log_max_rows"]),
    }


@app.put("/api/mqtt-log/settings")
def mqtt_log_settings_put(body: MqttLogSettingsIn) -> dict:
    patch = body.model_dump(exclude_none=True)
    if "retain_days" in patch and not (1 <= int(patch["retain_days"]) <= 365):
        raise HTTPException(400, "Retention must be between 1 and 365 days")
    if "max_rows" in patch and not (1000 <= int(patch["max_rows"]) <= 500000):
        raise HTTPException(400, "Maximum rows must be between 1000 and 500000")
    updated = db.update_settings(
        {
            **({"mqtt_log_enabled": patch["enabled"]} if "enabled" in patch else {}),
            **({"mqtt_log_retain_days": int(patch["retain_days"])} if "retain_days" in patch else {}),
            **({"mqtt_log_max_rows": int(patch["max_rows"])} if "max_rows" in patch else {}),
        }
    )
    mqtt_log.listener.reconfigure()
    return {
        "enabled": bool(updated["mqtt_log_enabled"]),
        "retain_days": int(updated["mqtt_log_retain_days"]),
        "max_rows": int(updated["mqtt_log_max_rows"]),
    }


@app.get("/api/mqtt-log/topics")
def mqtt_log_topics() -> dict:
    return mqtt_log.query_topics()


@app.get("/api/mqtt-log")
def mqtt_log_list(
    topic: str | None = None,
    q: str | None = None,
    start: str | None = None,
    end: str | None = None,
    correlation_id: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict:
    return mqtt_log.query_messages(*_mqtt_filters(topic, q, start, end, correlation_id), limit=limit, offset=offset)


@app.get("/api/mqtt-log/export")
def mqtt_log_export(
    format: str = "jsonl",
    topic: str | None = None,
    q: str | None = None,
    start: str | None = None,
    end: str | None = None,
    correlation_id: str | None = None,
):
    rows = mqtt_log.export_rows(format, *_mqtt_filters(topic, q, start, end, correlation_id))
    if format == "csv":
        buf = io.StringIO()
        fields = [
            "id",
            "received_at",
            "topic",
            "qos",
            "retain",
            "payload_size",
            "truncated",
            "payload_base64",
            "correlation_id",
            "payload_text",
        ]
        writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        return Response(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=mqtt-log.csv"},
        )
    if format != "jsonl":
        raise HTTPException(400, "Export format must be csv or jsonl")
    body = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    return Response(
        content=body,
        media_type="application/x-ndjson",
        headers={"Content-Disposition": "attachment; filename=mqtt-log.jsonl"},
    )


@app.get("/api/mqtt-log/stream")
async def mqtt_log_stream():
    loop = asyncio.get_running_loop()
    events: asyncio.Queue = asyncio.Queue()

    def push(row: dict) -> None:
        loop.call_soon_threadsafe(events.put_nowait, row)

    mqtt_log.listener.add_listener(push)

    async def frames():
        try:
            yield ": listening\n\n"
            while True:
                row = await events.get()
                yield f"data: {json.dumps(row, ensure_ascii=False)}\n\n"
        finally:
            mqtt_log.listener.remove_listener(push)

    return StreamingResponse(frames(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.get("/api/status")
def status() -> dict:
    settings = db.get_settings()
    caps, err = probe_pi(settings)
    point = _latest_telemetry()
    if err or not caps:
        lamps = _empty_lamps(err or pi_unreachable(settings))
        camera_error = err
        dht_error = err
        mqtt_connected = False
        mqtt_error = None
        pi_online = False
        current = None
        config_sync = {
            "state": "unknown",
            "pushed_at": None,
            "differs": [],
            "detail": "Cannot confirm push state while the Pi agent is not connected",
        }
    else:
        lamps = caps.get("stacklight") or _empty_lamps(caps.get("stacklight_error") or "Stacklight not found")
        if not lamps.get("error") and not lamps.get("available"):
            lamps = {**lamps, "error": caps.get("stacklight_error") or "Stacklight not found"}
        camera_error = caps.get("camera_error")
        dht_error = caps.get("dht_error")
        mqtt_connected = bool(caps.get("mqtt_connected"))
        mqtt_error = None if mqtt_connected else (caps.get("mqtt_error") or "MQTT broker not reachable")
        pi_online = True
        mode = caps.get("mode")
        if mode in ("ui", "responder") and mode != settings["station_mode"]:
            settings = db.update_settings({"station_mode": mode})
        current = None if dht_error or point is None else {"temp_c": point["temp_c"], "humidity": point["humidity"], "ts": point["ts"]}
        config_sync = compare_push(
            _config_payload(settings),
            caps.get("config_hash"),
            caps.get("config_sections") if isinstance(caps.get("config_sections"), dict) else {},
            caps.get("config_received_at"),
        )
    return {
        "station_mode": settings["station_mode"],
        "stacklight": lamps,
        "telemetry": current,
        "pi_host": settings["pi_host"],
        "pi_port": settings["pi_port"],
        "pi_url": pi_base(settings),
        "pi_online": pi_online,
        "pi_error": err,
        "pi_error_kind": _probe_cache.get("kind"),
        "pi_last_seen": _probe_cache.get("last_seen"),
        "config_sync": config_sync,
        "camera_error": camera_error,
        "dht_error": dht_error,
        "mqtt_connected": mqtt_connected,
        "mqtt_error": mqtt_error,
        "inference_error": inference_error(settings),
        "detection": _detections[0] if _detections else None,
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
    patch.pop("clear_wms_password", None)
    if body.wms_password == "":
        patch.pop("wms_password", None)
    if body.clear_wms_password:
        patch["wms_password"] = ""
    if "wms_base_url" in patch:
        patch["wms_base_url"] = str(patch["wms_base_url"]).strip().rstrip("/")
    if "wms_username" in patch:
        patch["wms_username"] = str(patch["wms_username"]).strip()
    if body.pi_token == "":
        patch.pop("pi_token", None)
    if body.mqtt_password == "":
        patch.pop("mqtt_password", None)
    if body.clear_pi_token:
        patch["pi_token"] = ""
    if body.clear_mqtt_password:
        patch["mqtt_password"] = ""
    _validate_settings(patch)
    if "station_mode" in patch and patch["station_mode"] != current["station_mode"]:
        try:
            _push_mode(current, patch["station_mode"])
        except Exception as exc:  # noqa: BLE001
            raise _translate(exc, current) from exc
    updated = db.update_settings(patch)
    mqtt_log.listener.reconfigure()
    waves.sender.reconfigure()
    return db.public_settings(updated)


@app.post("/api/mode")
def set_mode(body: ModeIn) -> dict:
    if body.mode not in ("ui", "responder"):
        raise HTTPException(400, "Station mode must be ui or responder")
    settings = db.get_settings()
    try:
        remote = _push_mode(settings, body.mode)
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, settings) from exc
    updated = db.update_settings({"station_mode": body.mode})
    lamps = remote.get("stacklight") or _empty_lamps(None)
    return {"mode": updated["station_mode"], "stacklight": lamps}


@app.get("/api/stacklight")
def get_stacklight() -> dict:
    settings = db.get_settings()
    try:
        response = httpx.get(f"{pi_base(settings)}/api/stacklight", headers=pi_headers(settings), timeout=3)
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, settings) from exc
    return response.json()


@app.post("/api/stacklight")
def set_stacklight(body: LampIn) -> dict:
    values = {k: v for k, v in body.model_dump().items() if v is not None}
    if not values:
        raise HTTPException(400, "No lamp was included")
    settings = db.get_settings()
    try:
        response = httpx.post(
            f"{pi_base(settings)}/api/stacklight",
            headers=pi_headers(settings),
            json=values,
            timeout=3,
        )
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, settings) from exc
    _probe_cache["at"] = 0.0
    return response.json()


@app.post("/api/stacklight/blink")
def blink_stacklight() -> dict:
    settings = db.get_settings()
    try:
        response = httpx.post(f"{pi_base(settings)}/api/stacklight/blink", headers=pi_headers(settings), timeout=4)
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, settings) from exc
    return response.json()


@app.post("/api/stacklight/off")
def stacklight_off() -> dict:
    settings = db.get_settings()
    try:
        response = httpx.post(f"{pi_base(settings)}/api/stacklight/off", headers=pi_headers(settings), timeout=3)
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, settings) from exc
    _probe_cache["at"] = 0.0
    return response.json()


@app.get("/api/telemetry")
def telemetry(limit: int = 80) -> dict:
    settings = db.get_settings()
    caps, err = probe_pi(settings)
    if err or not caps:
        return {"current": None, "history": _history(limit), "error": err or pi_unreachable(settings)}
    point = _latest_telemetry()
    dht_error = caps.get("dht_error")
    current = None
    if not dht_error and point is not None:
        current = {"temp_c": point["temp_c"], "humidity": point["humidity"], "ts": point["ts"]}
    return {"current": current, "history": _history(limit), "error": dht_error}


@app.get("/api/camera/snapshot")
def snapshot() -> Response:
    settings = db.get_settings()
    caps, err = probe_pi(settings, force=True)
    if err or not caps:
        raise HTTPException(503, err or pi_unreachable(settings))
    if caps.get("camera_error") or not caps.get("camera"):
        raise HTTPException(503, caps.get("camera_error") or "Camera not found: /dev/video0")
    try:
        response = httpx.get(f"{pi_base(settings)}/api/camera/snapshot", headers=pi_headers(settings), timeout=5)
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, settings) from exc
    return Response(content=response.content, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/camera/stream")
async def stream():
    settings = db.get_settings()
    caps, err = probe_pi(settings)
    if err or not caps:
        raise HTTPException(503, err or pi_unreachable(settings))
    if caps.get("camera_error") or not caps.get("camera"):
        raise HTTPException(503, caps.get("camera_error") or "Camera not found: /dev/video0")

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
            raise HTTPException(503, caps.get("camera_error") or "Camera not found: /dev/video0") from exc

    return StreamingResponse(proxy(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.get("/api/detections")
def detections() -> dict:
    settings = db.get_settings()
    caps, err = probe_pi(settings)
    if err or not caps:
        return {"detections": [], "error": err or pi_unreachable(settings)}
    if caps.get("camera_error") or not caps.get("camera"):
        return {"detections": [], "error": caps.get("camera_error") or "Camera not found: /dev/video0"}
    try:
        frame_resp = httpx.get(f"{pi_base(settings)}/api/camera/snapshot", headers=pi_headers(settings), timeout=4)
        frame_resp.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        return {"detections": [], "error": classify_pi_failure(exc, pi_base(settings))[1]}
    timeout = min(2.5, float(settings["inference_timeout_ms"]) / 1000)
    url = str(settings.get("inference_url") or "").rstrip("/")
    if not url:
        return {"detections": [], "error": "Inference worker not found"}
    try:
        response = httpx.post(
            url + "/detect",
            files={"frame": ("frame.jpg", frame_resp.content, "image/jpeg")},
            data={"conf": str(settings["inference_conf"])},
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.json()
    except httpx.TimeoutException:
        return {"detections": [], "error": "Inference worker timed out"}
    except Exception:
        return {"detections": [], "error": "Inference worker not found"}
    found = payload.get("detections") or []
    _remember_detections(found)
    return {"detections": found, "error": payload.get("error")}


@app.get("/api/skus")
def list_skus(q: str | None = None) -> dict:
    rows = _sku_rows(q)
    try:
        _source, entries = wms_match.latest_master()
        logged = {entry["barcode"] for entry in entries}
        master_logged = True
    except wms_match.NoMasterList:
        logged, master_logged = set(), False
    for row in rows:
        row["in_asm_list"] = row["barcode"] in logged
    return {"skus": rows, "master_logged": master_logged}


_wms_status_lock = threading.Lock()
_wms_status_cache: dict = {"at": 0.0, "key": None, "result": None}
WMS_STATUS_TTL = 60.0


def _asm_codes() -> tuple[dict, bool]:
    try:
        _source, entries = wms_match.latest_master()
        return {entry["barcode"]: entry["asm_sku"] for entry in entries}, True
    except wms_match.NoMasterList:
        return {}, False


@app.get("/api/skus/wms-status")
def sku_wms_status(refresh: bool = False) -> dict:
    """Whether each product exists in the WMS, matched by barcode against the live WMS item list. Reads only."""
    settings = db.get_settings()
    key = (settings.get("wms_base_url"), settings.get("wms_username"), settings.get("wms_password"))
    now = time.monotonic()
    with _wms_status_lock:
        cached = _wms_status_cache
        if not refresh and cached["result"] is not None and cached["key"] == key and now - cached["at"] < WMS_STATUS_TTL:
            fetched = cached["result"]
        else:
            fetched = None
    if fetched is None:
        try:
            data = wms_sync.fetch_barcodes(settings)
            by_barcode = {}
            for entry in data["entries"]:
                by_barcode.setdefault(entry["barcode"], entry.get("material_id"))
            fetched = {
                "checked": True,
                "reason": None,
                "by_barcode": by_barcode,
                "source": data["source"],
                "entries": data["entries"],
                "material_list": data.get("material_list") or [],
            }
        except wms_sync.SyncError as exc:
            fetched = {"checked": False, "reason": exc.message, "by_barcode": {}, "source": None}
        except Exception as exc:  # noqa: BLE001
            fetched = {"checked": False, "reason": f"The WMS could not be read ({type(exc).__name__})", "by_barcode": {}, "source": None}
        fetched["checked_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        if fetched["checked"]:
            with _wms_status_lock:
                _wms_status_cache.update({"at": time.monotonic(), "key": key, "result": fetched})
    codes, master_logged = _asm_codes()
    rows = []
    conn = db.get_conn()
    for row in _sku_rows(None):
        barcode = (row["barcode"] or "").strip()
        item = {
            "id": row["id"],
            "barcode": barcode,
            "in_asm_list": bool(barcode) and barcode in codes,
            "asm_code": codes.get(barcode) or row["asm_sku"] or "",
            "wms_entity_id": row["wms_entity_id"],
        }
        if not barcode:
            item.update({"state": "no_barcode", "in_wms": False})
        elif fetched["checked"]:
            if barcode in fetched["by_barcode"]:
                entity = fetched["by_barcode"][barcode]
                item.update({"state": "in_wms", "in_wms": True, "wms_entity_id": entity if entity is not None else row["wms_entity_id"]})
                if entity is not None and row["wms_entity_id"] != entity:
                    conn.execute("UPDATE skus SET wms_entity_id = ? WHERE id = ?", (entity, row["id"]))
            else:
                item.update({"state": "missing", "in_wms": False})
        elif row["wms_entity_id"]:
            item.update({"state": "in_wms", "in_wms": True})
        else:
            item.update({"state": "not_checked", "in_wms": False})
        rows.append(item)
    conn.commit()
    comparison = _three_way(rows, fetched, codes, master_logged)
    _annotate_material_numbers(rows, fetched)
    return {
        "checked": fetched["checked"],
        "reason": fetched["reason"],
        "source": fetched["source"],
        "master_logged": master_logged,
        "checked_at": fetched.get("checked_at"),
        "rows": rows,
        **comparison,
    }


def _three_way(rows: list[dict], fetched: dict, codes: dict, master_logged: bool) -> dict:
    """Compare the app rows with the live WMS list and the latest ASM master (matched by barcode)."""
    app_rows = {row["id"]: row for row in _sku_rows(None)}
    wms_checked = bool(fetched["checked"])
    wms_by: dict = {}
    if wms_checked:
        entries = [dict(e) for e in fetched.get("entries") or []]
        latest, old = wms_sync._latest_master_full()
        wms_sync.assign_codes(entries, latest, old)
        for entry in entries:
            wms_by.setdefault(entry["barcode"], entry)
    app_barcodes = {(row["barcode"] or "").strip() for row in app_rows.values()}
    summary = {"in_sync": 0, "differences": 0, "only_in_app": 0, "only_in_wms_or_asm": 0}
    for item in rows:
        row = app_rows.get(item["id"], {})
        barcode = item["barcode"]
        notes: list[str] = []
        fixes: list[str] = []
        app_code = (row.get("asm_sku") or "").strip()
        app_desc = (row.get("asm_description") or "").strip()
        master_code = codes.get(barcode) or ""
        wms_entry = wms_by.get(barcode)
        item["wms_name"] = (wms_entry or {}).get("name", "") if wms_entry else ""
        item["wms_code"] = (wms_entry or {}).get("sku", "") if wms_entry else ""
        item["master_code"] = master_code
        item["shared_with"] = [
            other["sku"] for other in app_rows.values() if other["id"] != item["id"] and barcode and (other["barcode"] or "").strip() == barcode
        ]
        if not barcode:
            item.update({"notes": [], "fixes": [], "group": "no_barcode"})
            continue
        in_asm = bool(item["in_asm_list"])
        in_wms = bool(item["in_wms"])
        if wms_checked and not in_wms and not in_asm:
            only_notes = ["Only in the app"] + (["Shares barcode with " + ", ".join(item["shared_with"])] if item["shared_with"] else [])
            item.update({"notes": only_notes, "fixes": ["create"], "group": "only_in_app"})
            summary["only_in_app"] += 1
            continue
        if not wms_checked and not in_asm and item["state"] != "in_wms":
            item.update({"notes": ["Only in the app (WMS not checked)"], "fixes": [], "group": "only_in_app"})
            summary["only_in_app"] += 1
            continue
        if wms_checked and in_wms and wms_entry is not None:
            wms_code = wms_entry.get("sku") or ""
            if wms_code and app_code != wms_code:
                notes.append(f"ASM code differs: app {app_code or 'empty'}, WMS {wms_code}")
                fixes.append("pull")
            wms_desc = (wms_entry.get("description") or "").strip()
            if wms_desc and app_desc != wms_desc:
                label = wms_entry.get("description_field") or "WMS description"
                notes.append(f"Description differs: app description {app_desc or 'empty'}, {label} {wms_desc}")
                if "pull" not in fixes:
                    fixes.append("pull")
            if not in_asm:
                notes.append("In the WMS but not yet in the ASM list")
                fixes.append("push")
        elif not wms_checked and item["state"] == "in_wms" and not in_asm:
            notes.append("Created in the WMS but not yet in the ASM list")
            fixes.append("push")
        if in_asm and master_code and app_code != master_code:
            text = f"ASM code differs: app {app_code or 'empty'}, ASM {master_code}"
            if text not in notes and not any(n.startswith("ASM code differs") for n in notes):
                notes.append(text)
            if "pull" not in fixes:
                fixes.append("pull")
        if wms_checked and not in_wms and in_asm:
            notes.append("In the ASM list but not in the WMS")
        if not in_asm and not wms_checked and item["state"] != "in_wms":
            pass
        if item["shared_with"]:
            notes.append("Shares barcode with " + ", ".join(item["shared_with"]))
        group = "differences" if any(not n.startswith("Shares barcode") for n in notes) else "in_sync"
        summary[group] += 1
        item.update({"notes": notes, "fixes": fixes, "group": group})
    only_wms = []
    if wms_checked:
        for barcode, entry in wms_by.items():
            if barcode not in app_barcodes:
                only_wms.append({"barcode": barcode, "name": entry.get("name", ""), "wms_entity_id": entry.get("material_id"), "code": entry.get("sku", ""), "in_asm_list": barcode in codes})
    only_asm = [
        {"barcode": barcode, "code": code}
        for barcode, code in codes.items()
        if barcode not in app_barcodes and barcode not in wms_by
    ]
    summary["only_in_wms_or_asm"] = len(only_wms) + len(only_asm)
    return {"summary": summary, "only_in_wms": only_wms, "only_in_asm": only_asm, "wms_checked": wms_checked}


def _live_wms_entries() -> list | None:
    """The live WMS item list, from the WMS status cache when fresh. None when the WMS cannot be read."""
    settings = db.get_settings()
    key = (settings.get("wms_base_url"), settings.get("wms_username"), settings.get("wms_password"))
    with _wms_status_lock:
        cached = _wms_status_cache
        if cached["result"] is not None and cached["key"] == key and time.monotonic() - cached["at"] < WMS_STATUS_TTL:
            return cached["result"].get("entries")
    try:
        data = wms_sync.fetch_barcodes(settings)
    except Exception:  # noqa: BLE001
        return None
    by_barcode = {}
    for entry in data["entries"]:
        by_barcode.setdefault(entry["barcode"], entry.get("material_id"))
    with _wms_status_lock:
        _wms_status_cache.update(
            {
                "at": time.monotonic(),
                "key": key,
                "result": {"checked": True, "reason": None, "by_barcode": by_barcode, "source": data["source"], "entries": data["entries"]},
            }
        )
    return data["entries"]


@app.get("/api/skus/asm-code")
def sku_asm_code(barcode: str = "") -> dict:
    """Suggested ASM SKU code for a barcode, from the latest WMS master or the live WMS list. Reads only."""
    barcode = barcode.strip()
    entries = None
    suggestion = wms_sync.suggest_asm_code(barcode, None)
    if suggestion["source"] == "unknown" and barcode:
        # Not in the master: look in the live WMS list.
        entries = _live_wms_entries()
        suggestion = wms_sync.suggest_asm_code(barcode, entries)
    return {"barcode": barcode, **suggestion}


def _wms_fail(exc: wms_client.WmsError) -> HTTPException:
    return HTTPException(exc.status if exc.status in (400, 401, 503) else 502, exc.message)


def _wms_plan(sku_id: int, body: WmsCreateIn) -> dict:
    """What Create in WMS would send, and whether it may. Reads only the local database."""
    conn = db.get_conn()
    row = conn.execute("SELECT * FROM skus WHERE id = ?", (sku_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "SKU was not found")
    code = (body.wms_sku or row["asm_sku"] or "").strip()
    material_number = (body.material_number or code).strip()
    description = (body.description or row["asm_description"] or row["name"] or "").strip()
    barcode = (body.barcode or row["barcode"] or "").strip()
    uom = (body.uom or row["uom"] or "EA").strip().upper()
    uom_id = body.uom_id if body.uom_id else wms_client.UOM_IDS.get(uom)
    category = (body.category_id or "1").strip() or "1"
    blockers: list[str] = []
    warnings: list[str] = []
    if row["wms_entity_id"]:
        blockers.append(f"{row['sku']} was already created in the WMS (#{row['wms_entity_id']})")
    if not code:
        blockers.append("A WMS SKU code is required")
    if not material_number:
        blockers.append("A material number is required")
    if not barcode:
        blockers.append("A barcode is required")
    if not description:
        blockers.append("A description is required")
    if not category.isdigit():
        blockers.append("The category id must be a number")
    if uom_id is None:
        blockers.append(f"The WMS unit id for {uom} is not known. Enter it, or use EA")
    master: dict = {"checked": False}
    try:
        source, entries = wms_match.latest_master()
        master = {"checked": True, "received_at": source["received_at"], "count": source["count"]}
        if barcode and any(entry["barcode"] == barcode for entry in entries):
            blockers.append(f"The barcode {barcode} is already in the WMS barcode list")
        if code and any(entry["asm_sku"] == code for entry in entries):
            blockers.append(f"The SKU {code} is already in the WMS barcode list")
    except wms_match.NoMasterList:
        warnings.append("No WMS barcode list is in the MQTT log, so duplicates could not be checked")
    fields = {
        "wms_sku": code,
        "material_number": material_number,
        "description": description,
        "category_id": category,
        "uom": uom,
        "uom_id": uom_id,
        "barcode": barcode,
    }
    payload = (
        wms_client.material_body(
            material_number=material_number,
            description=description,
            category_id=category,
            uom_code=uom,
            uom_id=int(uom_id),
            barcode=barcode,
            sku_code=code,
        )
        if uom_id is not None
        else None
    )
    return {
        "fields": fields,
        "body": payload,
        "master": master,
        "warnings": warnings,
        "blockers": blockers,
        "blocked": blockers[0] if blockers else None,
        "note": "The ASM receives it at the next WMS sync, about every 30 minutes.",
    }


@app.post("/api/skus/{sku_id}/create-in-wms/preview")
def preview_create_in_wms(sku_id: int, body: WmsCreateIn | None = None) -> dict:
    return _wms_plan(sku_id, body or WmsCreateIn())


@app.post("/api/skus/{sku_id}/create-in-wms")
def create_in_wms(sku_id: int, body: WmsCreateIn | None = None) -> dict:
    plan = _wms_plan(sku_id, body or WmsCreateIn())
    if plan["blocked"]:
        raise HTTPException(409, plan["blocked"])
    settings = db.get_settings()
    try:
        data = wms_client.session_for(settings).call(wms_client.CREATE_PATH, plan["body"])
    except wms_client.WmsError as exc:
        raise _wms_fail(exc) from exc
    entity = data.get("EntityId")
    if not isinstance(entity, int) or isinstance(entity, bool):
        raise HTTPException(502, "The WMS did not return an EntityId, so the product may not have been created")
    fields = plan["fields"]
    # The entered WMS SKU code becomes the WMS Sku, which is a name. The ASM code is the numeric code: the latest
    # master's code if the barcode is listed there, otherwise EntityId x 10010 when the material id rule is confirmed.
    # An ASM SKU the user already saved is never overwritten.
    code = wms_sync.code_after_create(fields["barcode"], entity, _live_wms_entries())
    with _wms_status_lock:
        _wms_status_cache.update({"at": 0.0, "key": None, "result": None})
    conn = db.get_conn()
    if code:
        conn.execute("UPDATE skus SET asm_sku = ? WHERE id = ? AND (asm_sku IS NULL OR asm_sku = '')", (code, sku_id))
    conn.execute(
        """
        UPDATE skus SET uom = ?, asm_description = ?, wms_entity_id = ?, wms_created_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (fields["uom"], fields["description"], entity, iso_now(), iso_now(), sku_id),
    )
    conn.commit()
    row = conn.execute(
        "SELECT s.*, (SELECT COUNT(*) FROM samples m WHERE m.sku_id = s.id) AS samples FROM skus s WHERE s.id = ?", (sku_id,)
    ).fetchone()
    return {"ok": True, "entity_id": entity, "sku": dict(row), "warnings": plan["warnings"], "note": plan["note"]}


def _same_material_number(a: str, b: str) -> bool:
    """App SKU vs WMS MaterialNumber: trimmed, case-sensitive (SKU labels are identifiers)."""
    return bool(a.strip()) and a.strip() == b.strip()


def _materials_for_sku(sku: str, material_list: list) -> list[dict]:
    return [m for m in material_list if _same_material_number(sku or "", m.get("material_number") or "")]


def _annotate_material_numbers(rows: list[dict], fetched: dict) -> None:
    """Mark rows whose app SKU equals a WMS MaterialNumber, and whether that material's barcode differs."""
    listed = fetched.get("material_list") or [] if fetched.get("checked") else []
    app_rows = {row["id"]: row for row in _sku_rows(None)}
    for item in rows:
        item["material_match"] = None
        item["update_in_wms"] = False
        if not fetched.get("checked"):
            continue
        app = app_rows.get(item["id"], {})
        found = _materials_for_sku(app.get("sku") or "", listed)
        if not found:
            continue
        barcode = (app.get("barcode") or "").strip()
        match = found[0]
        all_barcodes = [b for s in match["skus"] for b in (s["barcodes"] or [])]
        item["material_match"] = {
            "material_id": match["material_id"],
            "material_number": match["material_number"],
            "count": len(found),
            "barcodes": all_barcodes,
        }
        item["update_in_wms"] = bool(barcode) and barcode not in all_barcodes


def _update_plan(sku_id: int) -> dict:
    """What Update in WMS would change. Reads the WMS only."""
    conn = db.get_conn()
    row = conn.execute("SELECT * FROM skus WHERE id = ?", (sku_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "SKU was not found")
    sku = (row["sku"] or "").strip()
    barcode = (row["barcode"] or "").strip()
    blockers: list[str] = []
    if not barcode:
        blockers.append("This product has no barcode in the app")
    session = wms_client.session_for(db.get_settings())
    try:
        data = wms_sync.fetch_barcodes(db.get_settings())
    except wms_sync.SyncError as exc:
        raise HTTPException(exc.status if exc.status in (400, 401, 503) else 502, exc.message) from exc
    found = _materials_for_sku(sku, data.get("material_list") or [])
    if not found:
        blockers.append(f"No WMS material has the material number {sku}")
        return {"sku": sku, "barcode": barcode, "material": None, "changes": [], "blocked": blockers[0], "blockers": blockers}
    if len(found) > 1:
        blockers.append(f"{len(found)} WMS materials have the material number {sku}, so the right one is not clear")
    match = found[0]
    entity_id = match["material_id"]
    try:
        answer = session.call(wms_sync.RETRIEVE_PATH, {"EntityId": entity_id})
    except wms_client.WmsError as exc:
        raise _wms_fail(exc) from exc
    entity = answer.get("Entity")
    entity = dict(entity) if isinstance(entity, dict) else None
    if entity is None:
        raise HTTPException(502, f"The WMS did not return material #{entity_id}")
    children = wms_sync._children(entity)
    if not isinstance(children, list) or not children:
        blockers.append(f"WMS material #{entity_id} has no SKU rows, so its barcode cannot be changed")
        children = []
    target = None
    if len(children) == 1:
        target = 0
    elif len(children) > 1:
        # Several SKU rows: pick the one holding a barcode that another app row with this SKU... otherwise refuse.
        candidates = []
        for index, child in enumerate(children):
            bars = wms_sync._get(child, "MaterialBarcode", "MaterialBarcodes") if isinstance(child, dict) else None
            values = [wms_sync._text(wms_sync._get(b, "Barcode")) if isinstance(b, dict) else wms_sync._text(b) for b in bars] if isinstance(bars, list) else []
            if barcode in values:
                candidates.append(index)
        if len(candidates) == 1:
            target = candidates[0]
        else:
            blockers.append(
                f"WMS material #{entity_id} has {len(children)} SKU rows and none can be matched safely. Change the barcode in the WMS instead."
            )
    changes: list[dict] = []
    new_entity = json.loads(json.dumps(entity))
    if target is not None:
        key = "MaterialSku" if "MaterialSku" in new_entity else "MaterialSkus"
        child = new_entity[key][target]
        bkey = "MaterialBarcode" if "MaterialBarcode" in child or "MaterialBarcodes" not in child else "MaterialBarcodes"
        bars = child.get(bkey)
        if not isinstance(bars, list):
            bars = []
        current = [wms_sync._text(wms_sync._get(b, "Barcode")) if isinstance(b, dict) else wms_sync._text(b) for b in bars]
        if barcode in current:
            blockers.append(f"The WMS already has barcode {barcode} on this material")
        elif len(bars) > 1:
            blockers.append(
                f"The WMS SKU row has {len(bars)} barcodes ({', '.join(current)}), so which one to replace is not clear. Change it in the WMS instead."
            )
        else:
            if bars and isinstance(bars[0], dict):
                bars[0]["Barcode"] = barcode
            elif bars:
                bars[0] = barcode
            else:
                bars.append({"Barcode": barcode, "Description": ""})
            child[bkey] = bars
            changes.append({"field": "Barcode", "current": current[0] if current else "", "new": barcode})
    shared = [
        other["sku"]
        for other in conn.execute("SELECT id, sku, barcode FROM skus WHERE id != ?", (sku_id,)).fetchall()
        if barcode and (other["barcode"] or "").strip() == barcode
    ]
    return {
        "sku": sku,
        "barcode": barcode,
        "material": {"entity_id": entity_id, "material_number": wms_sync._text(wms_sync._get(entity, "MaterialNumber"))},
        "changes": changes,
        "shared_with": shared,
        "blocked": blockers[0] if blockers else (None if changes else "Nothing to change"),
        "blockers": blockers,
        "body": {"EntityId": entity_id, "Entity": new_entity},
    }


def _public_update_plan(plan: dict) -> dict:
    return {k: v for k, v in plan.items() if k != "body"}


@app.get("/api/skus/{sku_id}/update-in-wms")
def preview_update_in_wms(sku_id: int) -> dict:
    """Preview Update in WMS. Reads only."""
    return _public_update_plan(_update_plan(sku_id))


@app.post("/api/skus/{sku_id}/update-in-wms")
def update_in_wms(sku_id: int) -> dict:
    """Write the app barcode to the WMS material with the same material number. Never publishes MQTT."""
    plan = _update_plan(sku_id)
    if plan["blocked"]:
        raise HTTPException(409, plan["blocked"])
    try:
        wms_client.session_for(db.get_settings()).call(wms_client.UPDATE_PATH, plan["body"])
    except wms_client.WmsError as exc:
        raise _wms_fail(exc) from exc
    with _wms_status_lock:
        _wms_status_cache.update({"at": 0.0, "key": None, "result": None})
    conn = db.get_conn()
    conn.execute("UPDATE skus SET wms_entity_id = ? WHERE id = ?", (plan["material"]["entity_id"], sku_id))
    conn.commit()
    return {
        "ok": True,
        "entity_id": plan["material"]["entity_id"],
        "changes": plan["changes"],
        "note": "The ASM receives the change at the next WMS sync, about every 30 minutes, or when you press Push to ASM.",
    }


class SyncNowIn(BaseModel):
    confirm_removals: bool = False
    confirm_code_changes: bool = False


@app.post("/api/wms/sync-now/preview")
def preview_sync_now() -> dict:
    """Build the master sync payload from the WMS and compare it with the latest logged WMS master. Publishes nothing."""
    try:
        return wms_sync.build_plan()
    except wms_sync.SyncError as exc:
        raise HTTPException(exc.status, exc.message) from exc


@app.post("/api/wms/sync-now")
def sync_now(body: SyncNowIn | None = None) -> dict:
    """Publish one full master sync on WMS/asm/master/barcode. Only called after the user confirms the Push to ASM dialog."""
    try:
        return wms_sync.send(bool(body and body.confirm_removals), bool(body and body.confirm_code_changes))
    except wms_sync.SyncError as exc:
        raise HTTPException(exc.status, exc.message) from exc


@app.get("/api/wms/sync-now/history")
def sync_now_history() -> dict:
    return {"history": wms_sync.history()}


@app.post("/api/wms/test")
def test_wms(body: WmsTestIn | None = None) -> dict:
    """Sign in to the WMS with the form values, falling back to the saved ones. Never returns the password."""
    stored = db.get_settings()
    given = body or WmsTestIn()
    return wms_client.test_login(
        given.wms_base_url if given.wms_base_url is not None else stored["wms_base_url"],
        given.wms_username if given.wms_username is not None else stored["wms_username"],
        given.wms_password if given.wms_password else stored["wms_password"],
    )


@app.post("/api/skus")
def create_sku(body: SkuIn) -> dict:
    sku = body.sku.strip()
    name = body.name.strip()
    barcode = body.barcode.strip()
    uom = body.uom.strip() or "EA"
    asm_sku = body.asm_sku.strip()
    asm_description = body.asm_description.strip()
    if not sku or not name or not barcode:
        raise HTTPException(400, "SKU, product name, and barcode are required")
    ts = iso_now()
    conn = db.get_conn()
    try:
        cur = conn.execute(
            """
            INSERT INTO skus (sku, name, barcode, uom, asm_sku, asm_description, model_status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'untrained', ?, ?)
            """,
            (sku, name, barcode, uom, asm_sku, asm_description, ts, ts),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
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
    asm_sku = body.asm_sku.strip()
    asm_description = body.asm_description.strip()
    if not sku or not name or not barcode:
        raise HTTPException(400, "SKU, product name, and barcode are required")
    conn = db.get_conn()
    found = conn.execute("SELECT id FROM skus WHERE id = ?", (sku_id,)).fetchone()
    if found is None:
        raise HTTPException(404, "SKU was not found")
    try:
        conn.execute(
            """
            UPDATE skus SET sku = ?, name = ?, barcode = ?, uom = ?, asm_sku = ?, asm_description = ?, updated_at = ?
            WHERE id = ?
            """,
            (sku, name, barcode, uom, asm_sku, asm_description, iso_now(), sku_id),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "That SKU already exists") from exc
    row = conn.execute(
        """
        SELECT s.*, (SELECT COUNT(*) FROM samples m WHERE m.sku_id = s.id) AS samples
        FROM skus s WHERE s.id = ?
        """,
        (sku_id,),
    ).fetchone()
    return dict(row)


class DeleteWmsIn(BaseModel):
    entity_id: int


def _delete_app_row(sku_id: int) -> None:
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


@app.post("/api/skus/{sku_id}/delete-wms")
def delete_sku_in_wms(sku_id: int, body: DeleteWmsIn) -> dict:
    """Delete the WMS item, and only if the WMS accepts it, delete the app row. Never publishes MQTT."""
    conn = db.get_conn()
    row = conn.execute("SELECT barcode, wms_entity_id FROM skus WHERE id = ?", (sku_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "SKU was not found")
    if not row["wms_entity_id"] or int(row["wms_entity_id"]) != body.entity_id:
        raise HTTPException(409, "This product is not linked to that WMS item. Refresh and try again.")
    try:
        answer = wms_client.session_for(db.get_settings()).call(wms_client.DELETE_PATH, {"EntityId": body.entity_id})
    except wms_client.WmsError as exc:
        raise _wms_fail(exc) from exc
    with _wms_status_lock:
        _wms_status_cache.update({"at": 0.0, "key": None, "result": None})
    _delete_app_row(sku_id)
    already = bool(isinstance(answer, dict) and answer.get("WasAlreadyDeleted"))
    return {"ok": True, "entity_id": body.entity_id, "was_already_deleted": already}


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


def _sku_export_row(row: dict) -> dict:
    return {
        "sku": row["sku"],
        "name": row["name"],
        "barcode": row["barcode"],
        "uom": row["uom"],
        "asm_sku": row.get("asm_sku") or "",
        "asm_description": row.get("asm_description") or "",
        "model_status": row["model_status"],
        "samples": row["samples"],
    }


@app.get("/api/skus/export")
def export_skus(format: str = "json"):
    rows = [_sku_export_row(row) for row in _sku_rows()]
    if format == "csv":
        buf = io.StringIO()
        fields = ["sku", "name", "barcode", "uom", "asm_sku", "asm_description"]
        writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        return Response(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=utm-skus.csv"},
        )
    if format != "json":
        raise HTTPException(400, "Export format must be json or csv")
    return {"skus": rows}


@app.post("/api/skus/import")
async def import_skus(file: UploadFile = File(...)) -> dict:
    raw = await file.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(400, "Import file is not UTF-8") from exc
    name = (file.filename or "").lower()
    if name.endswith(".csv") or (text.lstrip()[:1] not in "{["):
        try:
            payload = list(csv.DictReader(io.StringIO(text)))
        except csv.Error as exc:
            raise HTTPException(400, "Import file is not CSV") from exc
    else:
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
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
    elif isinstance(payload, list) and all(isinstance(item, str) for item in payload):
        items = [{"sku": name, "name": name, "barcode": "", "uom": "EA"} for name in payload]
    elif isinstance(payload, dict) and isinstance(payload.get("classes"), list):
        items = [{"sku": str(name), "name": str(name), "barcode": "", "uom": "EA"} for name in payload["classes"]]
    elif isinstance(payload, list):
        items = payload
    else:
        raise HTTPException(400, "JSON must be a list of products, a class list, or a master barcode payload")
    conn = db.get_conn()
    upserted = 0
    for item in items:
        if isinstance(item, str):
            item = {"sku": item, "name": item, "barcode": "", "uom": "EA"}
        sku = str(item.get("sku", "")).strip()
        barcode = str(item.get("barcode", "")).strip()
        name = str(item.get("name") or sku).strip()
        uom = str(item.get("uom") or "EA").strip() or "EA"
        if not sku:
            continue
        ts = iso_now()
        if barcode:
            conn.execute(
                """
                INSERT INTO skus (sku, name, barcode, uom, model_status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'untrained', ?, ?)
                ON CONFLICT(sku) DO UPDATE SET name = excluded.name, barcode = excluded.barcode, uom = excluded.uom, updated_at = excluded.updated_at
                """,
                (sku, name, barcode, uom, ts, ts),
            )
        else:
            conn.execute(
                """
                INSERT INTO skus (sku, name, barcode, uom, model_status, created_at, updated_at)
                VALUES (?, ?, '', ?, 'untrained', ?, ?)
                ON CONFLICT(sku) DO UPDATE SET name = excluded.name, updated_at = excluded.updated_at
                """,
                (sku, name, uom, ts, ts),
            )
        asm_sets = []
        asm_args: list = []
        if "asm_sku" in item:
            asm_sets.append("asm_sku = ?")
            asm_args.append(str(item.get("asm_sku") or "").strip())
        if "asm_description" in item:
            asm_sets.append("asm_description = ?")
            asm_args.append(str(item.get("asm_description") or "").strip())
        if asm_sets:
            asm_args.append(sku)
            conn.execute(f"UPDATE skus SET {', '.join(asm_sets)} WHERE sku = ?", asm_args)
        upserted += 1
    conn.commit()
    return {"ok": True, "upserted": upserted}


@app.get("/api/skus/wms-match")
def preview_wms_match() -> dict:
    try:
        return wms_match.build_preview()
    except wms_match.NoMasterList as exc:
        return wms_match.unavailable(str(exc))


@app.post("/api/skus/wms-match/apply")
def apply_wms_match() -> dict:
    try:
        return wms_match.apply()
    except wms_match.NoMasterList as exc:
        result = wms_match.unavailable(str(exc))
        result["applied"] = 0
        return result


def _wave_body(body: WaveIn) -> dict:
    return body.model_dump()


@app.get("/api/waves/status")
def wave_status() -> dict:
    return waves.sender.status()


@app.get("/api/waves/defaults")
def wave_defaults() -> dict:
    state = waves.sender.status()
    state["wave_no"] = waves.new_wave_no()
    state["order_no"] = waves.new_order_nos(1)[0]
    state["consignee_id"] = waves.DEFAULT_CONSIGNEE
    state["route"] = waves.DEFAULT_ROUTE
    state["stop"] = waves.DEFAULT_STOP
    return state


@app.get("/api/waves")
def wave_list() -> dict:
    return waves.list_waves()


@app.get("/api/waves/{wave_id}")
def wave_detail(wave_id: int) -> dict:
    found = waves.get_wave(wave_id)
    if found is None:
        raise HTTPException(404, "Wave was not found")
    return found


@app.post("/api/waves/preview")
def wave_preview(body: WaveIn) -> dict:
    try:
        return waves.preview(_wave_body(body))
    except waves.WaveError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/waves")
def wave_send(body: WaveIn) -> dict:
    try:
        return waves.send(_wave_body(body))
    except waves.WaveError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/waves/{wave_id}/copy")
def wave_copy(wave_id: int) -> dict:
    draft = waves.copy_wave(wave_id)
    if draft is None:
        raise HTTPException(404, "Wave was not found")
    return draft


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
    caps, err = probe_pi(settings, force=True)
    if err or not caps:
        raise HTTPException(503, err or pi_unreachable(settings))
    if caps.get("camera_error") or not caps.get("camera"):
        raise HTTPException(503, caps.get("camera_error") or "Camera not found: /dev/video0")
    try:
        response = httpx.get(f"{pi_base(settings)}/api/camera/snapshot", headers=pi_headers(settings), timeout=5)
        response.raise_for_status()
        frame = response.content
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, settings) from exc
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


@app.delete("/api/samples/{sample_id}/bbox")
def clear_bbox(sample_id: int) -> dict:
    conn = db.get_conn()
    cur = conn.execute("UPDATE samples SET bbox = NULL WHERE id = ?", (sample_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(404, "Sample was not found")
    return _sample_dict(conn.execute("SELECT * FROM samples WHERE id = ?", (sample_id,)).fetchone())


def _store_frame(conn, sku_id: int, jpeg: bytes, bbox: list[float] | None, digest: str, origin: str, source_id: int | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO samples (sku_id, image_path, bbox, created_at, content_hash, source_id, origin) VALUES (?, 'pending', ?, ?, ?, ?, ?)",
        (sku_id, json.dumps(bbox) if bbox else None, iso_now(), digest, source_id, origin),
    )
    sample_id = cur.lastrowid
    path = db.DATA_DIR / "samples" / f"{sample_id}.jpg"
    path.write_bytes(jpeg)
    conn.execute("UPDATE samples SET image_path = ? WHERE id = ?", (str(path), sample_id))
    return sample_id


@app.post("/api/skus/{sku_id}/dataset/upload")
async def upload_dataset(sku_id: int, files: list[UploadFile] = File(...)) -> dict:
    """Add uploaded images (loose or in a zip, optionally a YOLO dataset) as frames of one product."""
    conn = db.get_conn()
    sku = conn.execute("SELECT * FROM skus WHERE id = ?", (sku_id,)).fetchone()
    if sku is None:
        raise HTTPException(404, "SKU was not found")
    raw_files = [(upload.filename or "file", await upload.read()) for upload in files]
    return await asyncio.to_thread(_upload_dataset_sync, sku_id, raw_files)


def _upload_dataset_sync(sku_id: int, files: list[tuple[str, bytes]]) -> dict:
    conn = db.get_conn()
    sku = conn.execute("SELECT * FROM skus WHERE id = ?", (sku_id,)).fetchone()
    if sku is None:
        raise HTTPException(404, "SKU was not found")
    items: list[tuple[str, bytes]] = []
    labels: dict[str, str] = {}
    names: list[str] = []
    skipped: list[dict] = []
    for name, data in files:
        if len(data) > dataset.MAX_FILE_BYTES and not name.lower().endswith(".zip"):
            skipped.append({"file": name, "reason": "larger than 25 MB"})
            continue
        if name.lower().endswith(".zip") or data[:2] == b"PK":
            try:
                packed = dataset.read_zip(data)
            except ValueError as exc:
                skipped.append({"file": name, "reason": str(exc)})
                continue
            items.extend(packed["images"])
            labels.update(packed["labels"])
            names = names or packed["names"]
            if not packed["images"]:
                skipped.append({"file": name, "reason": "no images in the zip"})
        elif Path(name).suffix.lower() in dataset.IMAGE_EXT:
            items.append((name, data))
        else:
            skipped.append({"file": name, "reason": "not a jpg, png or zip file"})
    known = {row["content_hash"] for row in conn.execute("SELECT content_hash FROM samples WHERE sku_id = ? AND content_hash IS NOT NULL", (sku_id,))}
    added = boxed = several = 0
    for name, data in items:
        if len(data) > dataset.MAX_FILE_BYTES:
            skipped.append({"file": name, "reason": "larger than 25 MB"})
            continue
        digest = dataset.content_hash(data)
        if digest in known:
            skipped.append({"file": name, "reason": "already uploaded"})
            continue
        try:
            image = dataset.open_image(data)
        except ValueError:
            skipped.append({"file": name, "reason": "not a readable image"})
            continue
        stem = Path(name).stem
        bbox = None
        if stem in labels:
            found = dataset.parse_label(labels[stem])
            bbox, fallback = dataset.pick_box(found, names, [sku["sku"], sku["name"]])
            if fallback:
                several += 1
        jpeg = data if data[:3] == b"\xff\xd8\xff" and image.size == Image_size(data) else dataset.to_jpeg(image)
        _store_frame(conn, sku_id, jpeg, bbox, digest, "upload")
        known.add(digest)
        added += 1
        if bbox:
            boxed += 1
    conn.commit()
    reasons: dict[str, int] = {}
    for item in skipped:
        reasons[item["reason"]] = reasons.get(item["reason"], 0) + 1
    return {
        "added": added,
        "boxed": boxed,
        "unboxed": added - boxed,
        "skipped": len(skipped),
        "skipped_reasons": reasons,
        "skipped_files": skipped[:50],
        "several_boxes": several,
        "classes": names,
    }


def Image_size(data: bytes):
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as image:
            return image.size
    except Exception:  # noqa: BLE001
        return None


class GrowIn(BaseModel):
    copies: int = Field(default=3, ge=1, le=10)


def _dataset_counts(sku_id: int) -> dict:
    conn = db.get_conn()
    originals = conn.execute("SELECT COUNT(*) FROM samples WHERE sku_id = ? AND source_id IS NULL", (sku_id,)).fetchone()[0]
    originals_boxed = conn.execute(
        "SELECT COUNT(*) FROM samples WHERE sku_id = ? AND source_id IS NULL AND bbox IS NOT NULL", (sku_id,)
    ).fetchone()[0]
    copies = conn.execute("SELECT COUNT(*) FROM samples WHERE sku_id = ? AND source_id IS NOT NULL", (sku_id,)).fetchone()[0]
    return {"originals": originals, "originals_boxed": originals_boxed, "copies": copies}


@app.get("/api/skus/{sku_id}/dataset")
def dataset_counts(sku_id: int) -> dict:
    return _dataset_counts(sku_id)


# Grow dataset jobs. The image work runs in one separate worker process, so it never holds the GIL of the console
# process. The worker only reads source images and returns JPEG bytes; all SQLite writes are done here in the main
# process, on its own connection, so there is never a second process writing the database.
_grow_pool: concurrent.futures.ProcessPoolExecutor | None = None
_grow_jobs: dict[str, dict] = {}
_grow_lock = threading.Lock()


def _grow_executor() -> concurrent.futures.ProcessPoolExecutor:
    global _grow_pool
    if _grow_pool is None:
        _grow_pool = concurrent.futures.ProcessPoolExecutor(max_workers=1)
    return _grow_pool


def _grow_worker(job: dict, tasks: list[tuple[int, str, list[float], int]]) -> None:
    conn = db.connect()
    try:
        pool = _grow_executor()
        for source_id, path, box, seed in tasks:
            if conn.execute("SELECT id FROM samples WHERE id = ?", (source_id,)).fetchone() is None:
                job["done"] += 1
                continue
            future = pool.submit(dataset.make_copy, path, box, seed)
            try:
                jpeg, new_box = future.result()
            except concurrent.futures.process.BrokenProcessPool:
                global _grow_pool
                _grow_pool = None
                raise
            if jpeg is None:
                job["unreadable"] += 1
            elif new_box is not None:
                _store_frame(conn, job["sku_id"], jpeg, new_box, dataset.content_hash(jpeg), "augmented", source_id)
                conn.commit()
                job["made"] += 1
            job["done"] += 1
        job["state"] = "done"
    except Exception as exc:  # noqa: BLE001
        job["state"] = "failed"
        job["error"] = f"Grow dataset failed ({type(exc).__name__}: {exc})"
    finally:
        job["finished_at"] = iso_now()
        conn.close()


def _grow_public(job: dict) -> dict:
    out = {k: job[k] for k in ("job_id", "sku_id", "state", "done", "total", "made", "sources", "copies_per_frame", "unreadable", "error")}
    if job["state"] != "running":
        out.update(_dataset_counts(job["sku_id"]))
    return out


@app.post("/api/skus/{sku_id}/dataset/grow")
def grow_dataset(sku_id: int, body: GrowIn | None = None) -> dict:
    """Start a background job that makes augmented copies of the boxed original frames. Returns the job at once."""
    copies = (body or GrowIn()).copies
    conn = db.get_conn()
    if conn.execute("SELECT id FROM skus WHERE id = ?", (sku_id,)).fetchone() is None:
        raise HTTPException(404, "SKU was not found")
    with _grow_lock:
        for job in _grow_jobs.values():
            if job["sku_id"] == sku_id and job["state"] == "running":
                raise HTTPException(409, "Grow dataset is already running for this product")
        sources = conn.execute(
            "SELECT * FROM samples WHERE sku_id = ? AND source_id IS NULL AND bbox IS NOT NULL ORDER BY id", (sku_id,)
        ).fetchall()
        tasks = []
        for source in sources:
            box = json.loads(source["bbox"])
            existing = conn.execute("SELECT COUNT(*) FROM samples WHERE source_id = ?", (source["id"],)).fetchone()[0]
            for n in range(copies):
                tasks.append((source["id"], source["image_path"], box, source["id"] * 1000 + existing + n))
        job = {
            "job_id": uuid.uuid4().hex[:12],
            "sku_id": sku_id,
            "state": "running" if tasks else "done",
            "done": 0,
            "total": len(tasks),
            "made": 0,
            "sources": len(sources),
            "copies_per_frame": copies,
            "unreadable": 0,
            "error": None,
        }
        _grow_jobs[job["job_id"]] = job
        # keep the list small
        finished = [k for k, v in _grow_jobs.items() if v["state"] != "running"]
        for k in finished[:-20]:
            _grow_jobs.pop(k, None)
    if tasks:
        threading.Thread(target=_grow_worker, args=(job, tasks), daemon=True, name="grow-dataset").start()
    return _grow_public(job)


@app.get("/api/skus/{sku_id}/dataset/grow")
def grow_dataset_current(sku_id: int) -> dict:
    """The running grow job for this product, or the latest finished one, so a reloaded page can pick it up."""
    jobs = [j for j in _grow_jobs.values() if j["sku_id"] == sku_id]
    running = [j for j in jobs if j["state"] == "running"]
    job = running[-1] if running else (jobs[-1] if jobs else None)
    return {"job": _grow_public(job) if job else None}


@app.get("/api/dataset/grow/{job_id}")
def grow_dataset_status(job_id: str) -> dict:
    job = _grow_jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "Grow job was not found")
    return _grow_public(job)


@app.delete("/api/skus/{sku_id}/dataset/copies")
def remove_copies(sku_id: int) -> dict:
    conn = db.get_conn()
    rows = conn.execute("SELECT id, image_path FROM samples WHERE sku_id = ? AND source_id IS NOT NULL", (sku_id,)).fetchall()
    conn.execute("DELETE FROM samples WHERE sku_id = ? AND source_id IS NOT NULL", (sku_id,))
    conn.commit()
    for row in rows:
        path = Path(row["image_path"])
        if path.exists():
            path.unlink()
    return {"removed": len(rows), **_dataset_counts(sku_id)}


@app.delete("/api/samples/{sample_id}")
def delete_sample(sample_id: int) -> dict:
    conn = db.get_conn()
    row = conn.execute("SELECT image_path FROM samples WHERE id = ?", (sample_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Sample was not found")
    copies = conn.execute("SELECT id, image_path FROM samples WHERE source_id = ?", (sample_id,)).fetchall()
    conn.execute("DELETE FROM samples WHERE source_id = ?", (sample_id,))
    conn.execute("DELETE FROM samples WHERE id = ?", (sample_id,))
    conn.commit()
    for item in [row, *copies]:
        path = Path(item["image_path"])
        if path.exists():
            path.unlink()
    return {"ok": True, "copies_removed": len(copies)}


class ActiveModelIn(BaseModel):
    name: str


@app.get("/api/models")
def list_models() -> dict:
    settings = db.get_settings()
    base = _worker_base(settings)
    if not base:
        raise HTTPException(503, "Inference worker not found")
    try:
        response = httpx.get(base + "/models", timeout=4)
        response.raise_for_status()
    except Exception as exc:
        raise HTTPException(503, "Inference worker not found") from exc
    return response.json()


@app.post("/api/models/active")
def activate_model(body: ActiveModelIn) -> dict:
    settings = db.get_settings()
    base = _worker_base(settings)
    if not base:
        raise HTTPException(503, "Inference worker not found")
    try:
        response = httpx.post(base + "/models/active", json={"name": body.name}, timeout=4)
    except Exception as exc:
        raise HTTPException(503, "Inference worker not found") from exc
    if response.status_code >= 400:
        raise HTTPException(response.status_code, _worker_detail(response))
    db.update_settings({"inference_model_name": body.name})
    return response.json()


@app.post("/api/models/import")
async def import_model(file: UploadFile = File(...), name: str = Form("")) -> dict:
    settings = db.get_settings()
    base = _worker_base(settings)
    if not base:
        raise HTTPException(503, "Inference worker not found")
    raw = await file.read()
    try:
        response = httpx.post(
            base + "/models/import",
            files={"file": (file.filename or "model.pt", raw, "application/octet-stream")},
            data={"name": name},
            timeout=60,
        )
    except Exception as exc:
        raise HTTPException(503, "Inference worker not found") from exc
    if response.status_code >= 400:
        raise HTTPException(response.status_code, _worker_detail(response))
    return response.json()


@app.get("/api/train/plan")
def train_plan(mode: str = "finetune", model_name: str = "") -> dict:
    return _train_plan(mode, model_name, db.get_settings())


@app.post("/api/train")
def train(mode: str = "scratch", model_name: str = "", sku_id: int | None = None) -> dict:
    samples = _annotated_samples()
    if not samples:
        raise HTTPException(400, "Annotate at least one frame before training")
    settings = db.get_settings()
    plan = _train_plan(mode, model_name, settings)
    if plan["blocked"]:
        raise HTTPException(409, plan["blocked"])
    target = plan["target"]
    classes = sorted({sample["sku"] for sample in samples})
    conn = db.get_conn()
    prev = {
        row["sku"]: row["model_status"]
        for row in conn.execute("SELECT sku, model_status FROM skus WHERE sku IN ({})".format(",".join("?" * len(classes))), classes)
    }
    conn.execute(
        "UPDATE skus SET model_status = 'training', updated_at = ? WHERE sku IN ({})".format(",".join("?" * len(classes))),
        (iso_now(), *classes),
    )
    note = {"mode": mode, "base": plan["active"] if mode == "finetune" else "yolov8n.pt", "model_name": target}
    stored = note | {"prev_status": prev}
    cur = conn.execute(
        "INSERT INTO train_jobs (status, progress, log, message, started_at) VALUES ('running', 0, '', ?, ?)",
        (json.dumps(stored), iso_now()),
    )
    job_id = int(cur.lastrowid)
    conn.commit()
    blob, classes = _build_dataset_zip(samples)
    threading.Thread(target=_forward_train, args=(job_id, settings, blob, plan), daemon=True).start()
    return {"ok": True, "job_id": job_id, "classes": classes, "images": len(samples), "model_name": target, **note}


@app.get("/api/train/status")
def train_status() -> dict:
    _resume_training()
    conn = db.get_conn()
    row = conn.execute("SELECT * FROM train_jobs ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return {"status": "idle", "progress": 0, "log": ""}
    out = dict(row)
    note = _read_note(int(row["id"]))
    for key in ("mode", "base", "model_name", "backup", "epoch", "epochs", "idle_s", "stall_after_s", "error"):
        out[key] = note.get(key)
    out["worker_reachable"] = bool(note.get("worker_reachable", True)) if row["status"] == "running" else True
    try:
        started = datetime.fromisoformat(row["started_at"])
        ended = datetime.fromisoformat(row["finished_at"]) if row["finished_at"] else datetime.now(timezone.utc)
        out["elapsed_s"] = max(0, int((ended - started).total_seconds()))
    except (TypeError, ValueError):
        out["elapsed_s"] = None
    return out


@app.post("/api/train/cancel")
def train_cancel() -> dict:
    """Ask the worker to stop the running training. The poller records the worker's answer."""
    conn = db.get_conn()
    row = conn.execute("SELECT * FROM train_jobs ORDER BY id DESC LIMIT 1").fetchone()
    if row is None or row["status"] != "running":
        raise HTTPException(409, "No training run is in progress")
    job_id = int(row["id"])
    note = _read_note(job_id)
    base = note.get("worker_url") or _worker_base(db.get_settings())
    try:
        response = httpx.post(
            base + "/train/cancel",
            json={"job_id": note.get("remote_id")} if note.get("remote_id") else {},
            timeout=20,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(503, "Inference worker not found") from exc
    if response.status_code in (404, 409):
        # The worker has no such run (for example after a restart), so there is nothing left to stop.
        _set_job(job_id, "cancelled", (row["log"] or "") + "\nTraining cancelled", 1)
        _restore_skus(job_id)
    elif response.status_code >= 400:
        raise HTTPException(response.status_code, _worker_detail(response))
    else:
        _poll_once(job_id)
    return train_status()


@app.get("/api/responder/trials")
def trials(limit: int = 20) -> dict:
    settings = db.get_settings()
    try:
        response = httpx.get(
            f"{pi_base(settings)}/api/responder/trials",
            headers=pi_headers(settings),
            params={"limit": limit},
            timeout=3,
        )
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, settings) from exc
    return response.json()


@app.get("/api/inference")
def get_inference() -> dict:
    settings = db.get_settings()
    return {
        "inference_url": settings["inference_url"],
        "inference_model_name": settings["inference_model_name"],
        "inference_conf": settings["inference_conf"],
        "inference_timeout_ms": settings["inference_timeout_ms"],
    }


@app.put("/api/inference")
def put_inference(body: InferenceIn) -> dict:
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    _validate_settings(patch)
    updated = db.update_settings(patch)
    _infer_cache["at"] = 0.0
    return {
        "inference_url": updated["inference_url"],
        "inference_model_name": updated["inference_model_name"],
        "inference_conf": updated["inference_conf"],
        "inference_timeout_ms": updated["inference_timeout_ms"],
    }


@app.post("/api/inference/benchmark")
def benchmark(body: InferenceIn | None = None) -> dict:
    if body is not None:
        patch = {k: v for k, v in body.model_dump().items() if v is not None}
        if patch:
            _validate_settings(patch)
            db.update_settings(patch)
            _infer_cache["at"] = 0.0
    settings = db.get_settings()
    started = time.perf_counter()
    try:
        frame_resp = httpx.get(f"{pi_base(settings)}/api/camera/snapshot", headers=pi_headers(settings), timeout=5)
        frame_resp.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, settings) from exc
    frame = frame_resp.content
    timeout = settings["inference_timeout_ms"] / 1000
    url = str(settings.get("inference_url") or "").rstrip("/")
    if not url:
        raise HTTPException(503, "Inference worker not found")
    try:
        response = httpx.post(
            url + "/detect",
            files={"frame": ("frame.jpg", frame, "image/jpeg")},
            data={"conf": str(settings["inference_conf"])},
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.json()
    except httpx.TimeoutException as exc:
        raise HTTPException(503, "Inference worker timed out") from exc
    except httpx.TransportError as exc:
        raise HTTPException(503, "Inference worker not found") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"Inference worker did not score the frame ({exc})") from exc
    latency_ms = round((time.perf_counter() - started) * 1000, 1)
    found = payload.get("detections") or []
    _remember_detections(found)
    return {
        "ok": True,
        "path": "worker",
        "status": "ready" if payload.get("model_loaded", True) else "degraded",
        "device": payload.get("device"),
        "gpu_name": payload.get("gpu_name"),
        "model_loaded": payload.get("model_loaded", True),
        "model_path": payload.get("model_path") or "",
        "model_name": payload.get("model_name"),
        "latency_ms": payload.get("latency_ms", latency_ms),
        "detections": found,
        "error": payload.get("error"),
    }


@app.post("/api/connect/test-pi")
def test_pi(body: ConnectIn) -> dict:
    merged = _merge_connect(body)
    settings = db.get_settings()
    url = f"http://{merged['pi_host']}:{merged['pi_port']}"
    try:
        response = httpx.get(
            f"{url}/api/capabilities",
            headers=pi_headers(settings, merged["pi_token"]),
            timeout=3.5,
        )
        response.raise_for_status()
        caps = response.json()
    except Exception as exc:  # noqa: BLE001
        kind, detail = classify_pi_failure(exc, url)
        return {
            "ok": False,
            "host": merged["pi_host"],
            "port": merged["pi_port"],
            "detail": detail,
            "error_kind": kind,
            "error": str(exc),
        }
    return {
        "ok": True,
        "host": merged["pi_host"],
        "port": merged["pi_port"],
        "capabilities": caps,
        "detail": "Pi agent responded",
    }


@app.post("/api/connect/test-broker")
def test_broker(body: ConnectIn) -> dict:
    merged = _merge_connect(body)
    probed = _broker_test(merged["mqtt_host"], merged["mqtt_port"], merged["mqtt_username"], merged["mqtt_password"])
    if probed["ok"]:
        return {"ok": True, "host": merged["mqtt_host"], "port": merged["mqtt_port"], "detail": probed["detail"]}
    return {
        "ok": False,
        "host": merged["mqtt_host"],
        "port": merged["mqtt_port"],
        "detail": "MQTT broker not reachable",
        "probe": probed["detail"],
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
    mqtt_log.listener.reconfigure()
    waves.sender.reconfigure()
    payload = _config_payload(updated)
    try:
        response = httpx.post(
            f"{pi_base(updated)}/api/config",
            headers=pi_headers(updated),
            json=payload,
            timeout=5,
        )
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, updated) from exc
    return {"ok": True, "detail": "Config pushed to the Pi"}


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
