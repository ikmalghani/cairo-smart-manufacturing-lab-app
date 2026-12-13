"""UTM Raspberry Pi agent. One process, one camera, UI and responder share it."""

from __future__ import annotations

import asyncio
import json
import os
import threading
from pathlib import Path

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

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


def _load_config() -> None:
    if CONFIG_PATH.is_file():
        try:
            responder.update_config(json.loads(CONFIG_PATH.read_text()))
        except json.JSONDecodeError:
            pass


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
    _load_config()
    grabber.start()
    responder.start()
    stack.mirror_mode(grabber.mode, False)


@app.get("/health")
def health() -> dict:
    return {"ok": True, "service": "utm-pi-agent", "mode": grabber.mode}


@app.get("/api/capabilities")
def capabilities(authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    reading = dht.read()
    return {
        "camera": grabber.using_device,
        "camera_held": grabber.held,
        "device": "/dev/video0",
        "resolution": "1280x720",
        "format": "MJPG",
        "fps": 30,
        "gpio_stacklight": stack.backend != "mock",
        "stacklight_backend": stack.backend,
        "dht11": dht.backend != "mock",
        "dht_backend": dht.backend,
        "dht_simulated": reading["simulated"],
        "mode": grabber.mode,
        "mqtt_connected": responder.connected,
        "releases": grabber.releases,
    }


@app.get("/api/camera/snapshot")
def snapshot(authorization: str | None = Header(default=None)) -> Response:
    _auth(authorization)
    frame, _bbox = grabber.latest()
    return Response(content=frame, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/camera/stream")
async def stream(authorization: str | None = Header(default=None)):
    _auth(authorization)

    async def frames():
        while True:
            frame, _bbox = grabber.latest()
            yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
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


@app.post("/api/stacklight")
def set_stack(body: LampIn, authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    values = {key: value for key, value in body.model_dump().items() if value is not None}
    return stack.set_many(values)


@app.post("/api/stacklight/blink")
def blink(authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    threading.Thread(target=stack.blink, daemon=True).start()
    return {"ok": True, "blinking": True}


@app.post("/api/stacklight/off")
def off(authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    return stack.all_off()


@app.get("/api/telemetry")
def telemetry(authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    return dht.read()


@app.get("/api/responder/status")
def responder_status(authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    return {"mode": grabber.mode, "mqtt_connected": responder.connected, "armed": grabber.mode == "responder"}


@app.get("/api/responder/trials")
def trials(limit: int = 20, authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    return {"trials": list(responder.trials)[:limit]}


@app.post("/api/config")
def push_config(body: dict, authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    mapped = dict(body)
    if "pi_token" in mapped:
        mapped["api_token"] = mapped.pop("pi_token")
    responder.update_config(mapped)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    stored = dict(responder.config)
    CONFIG_PATH.write_text(json.dumps(stored))
    try:
        CONFIG_PATH.chmod(0o600)
    except OSError:
        pass
    return {"ok": True}


@app.post("/api/master/sync")
def master_sync(body: dict, authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    published = responder.publish_master(body)
    return {"ok": True, "mqtt_published": published, "id": body.get("id")}


@app.post("/api/detect")
def run_detect(
    conf: float = Form(0.40),
    route: str = Form("auto"),
    authorization: str | None = Header(default=None),
) -> dict:
    _auth(authorization)
    frame, _bbox = grabber.latest()
    try:
        return detect(frame, conf, responder.config, route=route)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"Detection failed ({exc})") from exc


@app.post("/api/simulate-noread")
def simulate(body: dict | None = None, authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    request = {"id": f"dry-{int(__import__('time').time() * 1000)}", "result": 0, "barcode": None}
    result = responder.handle_noread(request)
    return {"ok": True, "simulated": False, "request": request, **result}


@app.post("/api/train")
async def train(dataset: UploadFile = File(...), authorization: str | None = Header(default=None)) -> dict:
    _auth(authorization)
    raw = await dataset.read()
    job_id = f"job-{len(_train_jobs) + 1}"
    with _train_lock:
        _train_jobs[job_id] = {"job_id": job_id, "status": "queued", "progress": 0, "log": "", "classes": []}
    url = (responder.config.get("inference_url") or "").rstrip("/")
    trainserver = (responder.config.get("trainserver_url") or "").rstrip("/")
    target = url + "/train" if responder.config.get("inference_mode") == "remote" and url else ""
    if not target and trainserver:
        target = trainserver if trainserver.endswith("/train") else trainserver + "/train"

    def forward() -> None:
        if not target:
            with _train_lock:
                _train_jobs[job_id]["status"] = "failed"
                _train_jobs[job_id]["log"] = "No remote trainer is configured and local Ultralytics is not running in this process"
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
