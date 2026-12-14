"""UTM Raspberry Pi agent. One process, one camera, UI and responder share it."""

from __future__ import annotations

import asyncio
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from .configsync import fingerprint
from .dht import DHT11
from .grabber import FrameGrabber
from .infer import detect
from .responder import Responder
from .stacklight import Stacklight

DATA_DIR = Path(os.environ.get("PI_DATA", Path(__file__).resolve().parent.parent / "data"))
CONFIG_PATH = DATA_DIR / "config.json"

app = FastAPI(title="UTM Pi agent", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

grabber = FrameGrabber()
stack = Stacklight()
dht = DHT11()
responder = Responder(grabber, stack)
_train_jobs: dict[str, dict] = {}
_train_lock = threading.Lock()


_receipt = {"hash": None, "sections": {}, "received_at": None}


def _write_config() -> None:
    stored = dict(responder.config)
    stored["config_hash"] = _receipt["hash"]
    stored["config_sections"] = _receipt["sections"]
    stored["config_received_at"] = _receipt["received_at"]
    CONFIG_PATH.write_text(json.dumps(stored))
    try:
        CONFIG_PATH.chmod(0o600)
    except OSError:
        pass


def reload_config() -> None:
    """Load the last pushed config. A missing file means the Pi lost it."""
    global _receipt
    if not CONFIG_PATH.is_file():
        _receipt = {"hash": None, "sections": {}, "received_at": None}
        return
    try:
        data = json.loads(CONFIG_PATH.read_text())
    except json.JSONDecodeError:
        _receipt = {"hash": None, "sections": {}, "received_at": None}
        return
    if not isinstance(data, dict):
        _receipt = {"hash": None, "sections": {}, "received_at": None}
        return
    responder.update_config(data)
    saved_hash = data.get("config_hash")
    sections = data.get("config_sections")
    if isinstance(saved_hash, str) and saved_hash and isinstance(sections, dict):
        _receipt = {
            "hash": saved_hash,
            "sections": {str(key): str(value) for key, value in sections.items()},
            "received_at": data.get("config_received_at"),
        }
        return
    digest = fingerprint(data)
    received_at = datetime_from_file()
    _receipt = {"hash": digest["hash"], "sections": digest["sections"], "received_at": received_at}
    _write_config()


def datetime_from_file() -> str:
    stamp = datetime.fromtimestamp(CONFIG_PATH.stat().st_mtime, timezone.utc)
    return stamp.isoformat(timespec="seconds")


def config_report() -> dict:
    return {
        "config_hash": _receipt["hash"],
        "config_sections": dict(_receipt["sections"]),
        "config_received_at": _receipt["received_at"],
    }


def _auth(authorization: str | None) -> None:
    token = responder.config.get("api_token") or ""
    if not token:
        return
    if authorization != f"Bearer {token}":
        raise HTTPException(401, "Unauthorized")


class ModeIn(BaseModel):
    mode: str


class LampIn(BaseModel):
    red: bool | None = None
    amber: bool | None = None
    green: bool | None = None
    buzzer: bool | None = None


@app.on_event("startup")
def startup() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    reload_config()
    grabber.start()
    responder.start()
    if stack.available:
        stack.mirror_mode(grabber.mode, False)


@app.on_event("shutdown")
def shutdown() -> None:
    grabber.stop()
    stack.close()


def _camera_error() -> str | None:
    if grabber.using_device:
        return None
    return grabber.error or "Camera not found: /dev/video0"


@app.get("/health")
def health() -> dict:
    reading = dht.read()
    lamps = stack.snapshot()
    return {
        "ok": True,
        "service": "utm-pi-agent",
        "mode": grabber.mode,
        "camera": grabber.using_device,
        "camera_error": _camera_error(),
        "gpio_stacklight": lamps["available"],
        "stacklight_backend": lamps["backend"],
        "stacklight_error": lamps["error"],
        "stacklight_chip": lamps["chip"],
        "dht11": reading.get("error") is None and reading.get("temp_c") is not None,
        "dht_backend": dht.backend,
        "dht_error": reading.get("error"),
        "mqtt_connected": responder.connected,
        "mqtt_error": None if responder.connected else "MQTT broker not reachable",
    }


@app.get("/api/capabilities")
def capabilities(authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    reading = dht.read()
    lamps = stack.snapshot()
    dht_ok = reading.get("error") is None and reading.get("temp_c") is not None
    return {
        "camera": grabber.using_device,
        "camera_held": grabber.held,
        "camera_error": _camera_error(),
        "device": "/dev/video0",
        "resolution": "1280x720",
        "format": "MJPG",
        "fps": 30,
        "gpio_stacklight": lamps["available"],
        "stacklight_backend": lamps["backend"],
        "stacklight_error": lamps["error"],
        "stacklight_chip": lamps["chip"],
        "stacklight": lamps,
        "dht11": dht_ok,
        "dht_backend": dht.backend,
        "dht_error": None if dht_ok else "DHT11 not found",
        "telemetry": None
        if not dht_ok
        else {"temp_c": reading["temp_c"], "humidity": reading["humidity"], "source": reading.get("source")},
        "mode": grabber.mode,
        "mqtt_connected": responder.connected,
        "mqtt_error": None if responder.connected else "MQTT broker not reachable",
        "releases": grabber.releases,
        **config_report(),
    }


@app.get("/api/camera/snapshot")
def snapshot(authorization: str | None = Header(default=None)) -> Response:
    _auth(authorization)
    frame, _bbox = grabber.latest()
    if not frame:
        raise HTTPException(503, _camera_error() or "Camera not found: /dev/video0")
    return Response(content=frame, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/camera/stream")
async def stream(authorization: str | None = Header(default=None)):
    _auth(authorization)
    frame, _bbox = grabber.latest()
    if not frame and not grabber.using_device:
        raise HTTPException(503, _camera_error() or "Camera not found: /dev/video0")

    async def frames():
        while True:
            current, _bbox = grabber.latest()
            if not current:
                break
            yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + current + b"\r\n"
            await asyncio.sleep(0.1)

    return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.get("/api/mode")
def get_mode(authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    return {"mode": grabber.mode, "stacklight": stack.snapshot()}


@app.post("/api/mode")
def set_mode(body: ModeIn, authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    if body.mode not in ("ui", "responder"):
        raise HTTPException(400, "Mode must be ui or responder")
    grabber.set_mode(body.mode)
    lamps = stack.mirror_mode(body.mode, responder.connected)
    return {"mode": grabber.mode, "stacklight": lamps, "camera_held": grabber.held}


@app.get("/api/stacklight")
def get_stack(authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    return stack.snapshot()


def _require_stack() -> None:
    if not stack.available:
        raise HTTPException(503, stack.message or "Stacklight not found")


@app.post("/api/stacklight")
def set_stack(body: LampIn, authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    _require_stack()
    values = {key: value for key, value in body.model_dump().items() if value is not None}
    return stack.set_many(values)


@app.post("/api/stacklight/blink")
def blink(authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    _require_stack()
    threading.Thread(target=stack.blink, daemon=True).start()
    return {"ok": True, "blinking": True}


@app.post("/api/stacklight/off")
def off(authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    _require_stack()
    return stack.all_off()


@app.get("/api/telemetry")
def telemetry(authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    reading = dht.read()
    if reading.get("error"):
        return {"temp_c": None, "humidity": None, "source": None, "error": "DHT11 not found"}
    return reading


@app.get("/api/responder/status")
def responder_status(authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    return {"mode": grabber.mode, "mqtt_connected": responder.connected, "armed": grabber.mode == "responder"}


@app.get("/api/responder/trials")
def trials(limit: int = 20, authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    rows = []
    for index, trial in enumerate(list(responder.trials)[:limit]):
        rows.append({**trial, "index": index})
    return {"trials": rows}


@app.get("/api/responder/trials/{index}/frame")
def trial_frame(index: int, authorization: str | None = Header(default=None)) -> Response:
    _auth(authorization)
    frames = list(responder.frames)
    if index < 0 or index >= len(frames) or not frames[index]:
        raise HTTPException(404, "Trial frame was not found")
    return Response(content=frames[index], media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/config")
def read_config(authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    public = {key: value for key, value in responder.config.items() if key not in ("mqtt_password", "api_token")}
    public["mqtt_password_set"] = bool(responder.config.get("mqtt_password"))
    public.update(config_report())
    return public


@app.post("/api/config")
def push_config(body: dict, authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    mapped = dict(body)
    if "pi_token" in mapped:
        mapped["api_token"] = mapped.pop("pi_token")
    responder.update_config(mapped)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    digest = fingerprint(body)
    global _receipt
    _receipt = {
        "hash": digest["hash"],
        "sections": digest["sections"],
        "received_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    _write_config()
    return {"ok": True, "config_hash": _receipt["hash"], "config_received_at": _receipt["received_at"]}


@app.post("/api/master/sync")
def master_sync(body: dict, authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    published = responder.publish_master(body)
    return {"ok": True, "mqtt_published": published, "id": body.get("id")}


@app.post("/api/detect")
def run_detect(
    conf: float = Form(0.40),
    authorization: str | None = Header(default=None),
) -> dict:
    _auth(authorization)
    frame, _bbox = grabber.latest()
    return detect(frame, conf, responder.config)


@app.post("/api/train")
async def train(dataset: UploadFile = File(...), authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    raw = await dataset.read()
    job_id = f"job-{len(_train_jobs) + 1}"
    with _train_lock:
        _train_jobs[job_id] = {"job_id": job_id, "status": "queued", "progress": 0, "log": "", "classes": []}
    url = (responder.config.get("inference_url") or "").rstrip("/")
    trainserver = (responder.config.get("trainserver_url") or "").rstrip("/")
    target = url + "/train" if url else ""
    if not target and trainserver:
        target = trainserver if trainserver.endswith("/train") else trainserver + "/train"

    def forward() -> None:
        if not target:
            with _train_lock:
                _train_jobs[job_id]["status"] = "failed"
                _train_jobs[job_id]["log"] = "Inference worker not found"
            return
        import httpx

        try:
            response = httpx.post(target, files={"dataset": ("dataset.zip", raw, "application/zip")}, timeout=30)
            response.raise_for_status()
            payload = response.json()
            with _train_lock:
                _train_jobs[job_id]["status"] = "running"
                _train_jobs[job_id]["log"] = f"Forwarded to {target}"
                _train_jobs[job_id]["remote_id"] = payload.get("job_id")
        except Exception as exc:  # noqa: BLE001
            with _train_lock:
                _train_jobs[job_id]["status"] = "failed"
                _train_jobs[job_id]["log"] = str(exc)

    threading.Thread(target=forward, daemon=True).start()
    return {"job_id": job_id, "status": "queued"}


@app.get("/api/train/status")
def train_status(job_id: str | None = None, authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    with _train_lock:
        if job_id and job_id in _train_jobs:
            return _train_jobs[job_id]
        if _train_jobs:
            return list(_train_jobs.values())[-1]
    return {"status": "idle", "progress": 0, "log": ""}
