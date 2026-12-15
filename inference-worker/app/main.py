"""YOLOv8n detect and train service for a LAN workstation."""

from __future__ import annotations

import io
import json
import logging
import os
import shutil
import threading
import time
import zipfile
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from PIL import Image
from pydantic import BaseModel

from .trainer import LogTail, TrainRun
from .catalog import (
    ModelGuard,
    activate,
    active_file,
    active_name,
    assert_trainable,
    describe,
    import_weights,
    publish_trained,
    read_classes,
)

# yolov8n.pt is baked into the image so a from-scratch run never needs the internet.
WEIGHTS_DIR = Path(os.environ.get("WEIGHTS_DIR", "/opt/weights"))
# No new output for this long marks a training run as stalled and kills it. 0 turns the watchdog off.
STALL_SECONDS = float(os.environ.get("TRAIN_STALL_SECONDS", "300"))


def base_weights() -> str:
    explicit = os.environ.get("BASE_WEIGHTS")
    if explicit:
        return explicit
    baked = WEIGHTS_DIR / "yolov8n.pt"
    return str(baked) if baked.is_file() else "yolov8n.pt"


class QuietPolls(logging.Filter):
    """Drop the access lines of the polled GET endpoints, so the container log stays readable."""

    QUIET = {"/health", "/models", "/train/status"}

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 5:
            method, path, status = str(args[1]), str(args[2]).split("?")[0], args[4]
            if method == "GET" and path in self.QUIET and isinstance(status, int) and status < 400:
                return False
        return True


def quiet_access_log() -> None:
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, QuietPolls) for item in logger.filters):
        logger.addFilter(QuietPolls())


quiet_access_log()
DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))

app = FastAPI(title="UTM inference worker", version="1.0.0")
_jobs: dict[str, dict] = {}
_lock = threading.Lock()
_model = None
_loaded_path = ""
_tails: dict[str, LogTail] = {}
_cancels: dict[str, threading.Event] = {}
_runs: dict[str, TrainRun] = {}


def device_info() -> tuple[str, str | None]:
    try:
        import torch

        if torch.cuda.is_available():
            name = torch.cuda.get_device_name(0)
            return f"CUDA: {name}", name
    except Exception:
        pass
    return "CPU", None


@lru_cache(maxsize=1)
def torch_info() -> dict:
    """Static facts about the torch build, so a missing GPU kernel or a CPU-only build is visible."""
    try:
        import torch
    except Exception as exc:  # noqa: BLE001
        return {"installed": False, "error": str(exc)}
    info: dict = {
        "installed": True,
        "version": torch.__version__,
        "cuda_build": torch.version.cuda,
        "cuda_available": bool(torch.cuda.is_available()),
    }
    if info["cuda_available"]:
        major, minor = torch.cuda.get_device_capability(0)
        archs = torch.cuda.get_arch_list()
        info.update(
            {
                "gpu": torch.cuda.get_device_name(0),
                "arch": f"sm_{major}{minor}",
                "arch_list": archs,
                "arch_supported": f"sm_{major}{minor}" in archs,
            }
        )
    return info


def _load_model():
    global _model, _loaded_path
    path = active_file()
    if path is None:
        return None
    try:
        from ultralytics import YOLO
    except Exception:
        return None
    if _model is None or _loaded_path != str(path):
        try:
            _model = YOLO(str(path))
        except Exception:
            _model = None
            _loaded_path = ""
            return None
        _loaded_path = str(path)
    return _model


def _forget_model() -> None:
    global _model, _loaded_path
    _model = None
    _loaded_path = ""


class ActiveIn(BaseModel):
    name: str


def classes_of(model) -> list[str]:
    if model is None:
        return []
    names = getattr(model, "names", {}) or {}
    if isinstance(names, dict):
        return [names[key] for key in sorted(names)]
    return list(names)


@app.on_event("startup")
def _startup() -> None:
    quiet_access_log()  # uvicorn sets its loggers up after this module is imported
    describe()


@app.get("/health")
def health() -> dict:
    path = active_file()
    model = _load_model()
    device, gpu = device_info()
    return {
        "status": "ok",
        "device": device,
        "gpu_name": gpu,
        "model_loaded": model is not None,
        "model_path": str(path) if path else "",
        "model_name": active_name(),
        "classes": classes_of(model),
        "torch": torch_info(),
    }


@app.post("/detect")
async def detect(frame: UploadFile = File(...), conf: float = Form(0.40)) -> dict:
    raw = await frame.read()
    if not raw:
        raise HTTPException(400, "Frame is empty")
    started = time.perf_counter()
    model = _load_model()
    device, _gpu = device_info()
    detections: list[dict] = []
    if model is not None:
        image = Image.open(io.BytesIO(raw)).convert("RGB")
        width, height = image.size
        results = model.predict(source=image, conf=conf, verbose=False)
        for result in results:
            names = result.names
            boxes = result.boxes
            if boxes is None:
                continue
            for box in boxes:
                cls_id = int(box.cls[0])
                xyxy = box.xyxy[0].tolist()
                detections.append(
                    {
                        "label": names.get(cls_id, str(cls_id)),
                        "conf": round(float(box.conf[0]), 3),
                        "bbox": [
                            round(xyxy[0] / width, 4),
                            round(xyxy[1] / height, 4),
                            round(xyxy[2] / width, 4),
                            round(xyxy[3] / height, 4),
                        ],
                    }
                )
    return {
        "detections": detections,
        "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        "device": device,
        "model_loaded": model is not None,
        "model_path": str(active_file() or ""),
        "model_name": active_name(),
    }


def _refresh(job_id: str) -> None:
    tail = _tails.get(job_id)
    if tail is None:
        return
    with _lock:
        job = _jobs.get(job_id)
        if job is not None:
            job["log"] = tail.text()


def _log(job_id: str, line: str, progress: float, status: str) -> None:
    _tails[job_id].add(line)
    with _lock:
        job = _jobs[job_id]
        job["log"] = _tails[job_id].text()
        job["progress"] = progress
        job["status"] = status


def _finish(job_id: str, status: str, message: str, error: str | None = None) -> None:
    tail = _tails[job_id]
    if error is None and status == "failed":
        lines = [line for line in tail.tail(10) if line.strip()]
        error = lines[-1] if lines else message
    tail.add(message)
    with _lock:
        job = _jobs[job_id]
        job["status"] = status
        job["progress"] = 1
        job["error"] = error
        job["log"] = tail.text()


def _on_marker(job_id: str, parts: list[str]) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is None or not parts:
            return
        try:
            if parts[0] == "start":
                job["epochs"] = int(parts[1])
            elif parts[0] == "epoch":
                job["epoch"], job["epochs"] = int(parts[1]), int(parts[2])
                job["progress"] = round(0.05 + 0.9 * job["epoch"] / max(1, job["epochs"]), 3)
        except (IndexError, ValueError):
            return


def _train(job_id: str, raw: bytes, model_name: str, base: Path | None, base_name: str | None, existing: str) -> None:
    work = DATA_DIR / "jobs" / job_id
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            archive.extractall(work)
        classes_path = work / "classes.json"
        classes = json.loads(classes_path.read_text()) if classes_path.is_file() else []
        images = list((work / "images").glob("*")) if (work / "images").is_dir() else []
        with _lock:
            _jobs[job_id]["classes"] = classes
        count = len(images)
        if count == 0:
            _finish(job_id, "failed", "Dataset has no images")
            return
        mosaic = 0.0 if count < 60 else 1.0
        _log(job_id, f"{count} images, {len(classes)} classes, mosaic {'off' if count < 60 else 'on'}", 0.02, "running")
        names = {index: name for index, name in enumerate(classes)}
        yaml_path = work / "data.yaml"
        yaml_path.write_text(
            f"path: {work.resolve()}\ntrain: images\nval: images\nnames:\n" + "".join(f"  {i}: {name}\n" for i, name in names.items())
        )
        if base is not None:
            _log(job_id, f"Fine-tuning {base_name}", 0.03, "running")
            before = read_classes(base)
            if before is not None and sorted(before) != sorted(classes):
                missing = sorted(set(before) - set(classes))
                _log(
                    job_id,
                    "Dataset classes differ from the model's classes"
                    + (f"; not in this dataset: {', '.join(missing)}" if missing else ""),
                    0.03,
                    "running",
                )
            start_weights = str(base)
        else:
            start_weights = base_weights()
            _log(job_id, f"Training from scratch from {start_weights}", 0.03, "running")
        epochs = 20 if count < 60 else 40
        with _lock:
            _jobs[job_id]["epochs"] = epochs
        spec = {
            "data": str(yaml_path),
            "base": start_weights,
            "weights_dir": str(WEIGHTS_DIR),
            "epochs": epochs,
            "imgsz": 640,
            "mosaic": mosaic,
            "mixup": 0.0 if count < 60 else 0.05,
            "degrees": 0.0 if count < 60 else 5.0,
            "project": str(work / "runs"),
            "name": "train",
        }
        run = TrainRun(spec, work, _tails[job_id], _cancels[job_id], STALL_SECONDS, on_output=lambda: _refresh(job_id))
        with _lock:
            _runs[job_id] = run
        outcome = run.run()
        if outcome.kind == "cancelled":
            _finish(job_id, "cancelled", outcome.message)
            return
        if outcome.kind in ("failed", "stalled"):
            _finish(job_id, "failed", outcome.message, error=outcome.message if outcome.kind == "stalled" else None)
            return
        best = work / "runs" / "train" / "weights" / "best.pt"
        if not best.is_file():
            found = list((work / "runs").rglob("best.pt"))
            best = found[0] if found else best
        if not best.is_file():
            _finish(job_id, "failed", "Training ended without best.pt")
            return
        try:
            backup = publish_trained(model_name, best, existing)
            activate(model_name)
        except ModelGuard as exc:
            _finish(job_id, "failed", exc.detail)
            return
        _forget_model()
        with _lock:
            _jobs[job_id]["backup"] = backup
        if backup:
            _tails[job_id].add(f"Backup of the previous version kept as {backup}")
        _finish(job_id, "done", f"weights {model_name}.pt, now the active model")
    except Exception as exc:  # noqa: BLE001
        _finish(job_id, "failed", f"Training failed: {exc}")
    finally:
        with _lock:
            _runs.pop(job_id, None)


def _train_job(job_id: str, raw: bytes, model_name: str, base: Path | None, base_name: str | None, existing: str) -> None:
    try:
        _train(job_id, raw, model_name, base, base_name, existing)
    finally:
        if base is not None:
            base.unlink(missing_ok=True)


@app.post("/train")
async def train(
    dataset: UploadFile = File(...),
    model_name: str = Form("app-trained"),
    base: str = Form("scratch"),
    existing: str = Form("protect-imported"),
) -> dict:
    """Train a model in a child process.

    base=scratch starts from yolov8n.pt; base=active continues from the active model's weights.
    existing says what may happen when model_name already exists (see catalog.py). A finished
    run is saved under model_name and becomes the active model. A run with no output for
    TRAIN_STALL_SECONDS is killed and marked failed; POST /train/cancel stops one on request.
    """
    raw = await dataset.read()
    if not raw:
        raise HTTPException(400, "Dataset zip is empty")
    if base not in ("scratch", "active"):
        raise HTTPException(400, "base must be scratch or active")
    try:
        target = assert_trainable(model_name, existing)
    except ModelGuard as exc:
        raise HTTPException(exc.status, exc.detail) from exc
    base_path: Path | None = None
    base_name: str | None = None
    if base == "active":
        base_path = active_file()
        base_name = active_name()
        if base_path is None or base_name is None:
            raise HTTPException(409, "There is no active model to fine-tune. Train from scratch instead.")
    job_id = uuid4().hex[:8]
    with _lock:
        if any(job["status"] in ("queued", "running") for job in _jobs.values()):
            raise HTTPException(409, "A training run is already in progress")
        tail = LogTail(on_marker=lambda parts, job_id=job_id: _on_marker(job_id, parts))
        _tails[job_id] = tail
        _cancels[job_id] = threading.Event()
        _jobs[job_id] = {
            "job_id": job_id,
            "status": "queued",
            "progress": 0,
            "log": "",
            "classes": [],
            "model_name": target,
            "base": base,
            "base_model": base_name,
            "backup": None,
            "epoch": 0,
            "epochs": None,
            "error": None,
            "started_at": time.time(),
        }
    # Fine-tuning reads the active weights from a private copy, so the run is unaffected by later changes.
    if base_path is not None:
        snapshot = DATA_DIR / "jobs" / f"{job_id}-base.pt"
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(base_path, snapshot)
        base_path = snapshot
    threading.Thread(target=_train_job, args=(job_id, raw, target, base_path, base_name, existing), daemon=True).start()
    return {"job_id": job_id, "status": "queued", "model_name": target, "base": base, "base_model": base_name}


def _snapshot(job_id: str, lines: int = 40) -> dict:
    with _lock:
        job = dict(_jobs[job_id])
        run = _runs.get(job_id)
    tail = _tails.get(job_id)
    if tail is not None:
        job["log"] = tail.text(lines)
    job["idle_s"] = round(run.idle_seconds(), 1) if run is not None and job["status"] == "running" else None
    job["stall_after_s"] = STALL_SECONDS
    return job


@app.get("/train/status")
def train_status(job_id: str | None = None, lines: int = 40) -> dict:
    lines = max(1, min(lines, 400))
    with _lock:
        known = dict(_jobs)
    if job_id and job_id in known:
        return _snapshot(job_id, lines)
    if not known:
        return {"status": "idle", "progress": 0, "log": "", "classes": []}
    if job_id:
        raise HTTPException(404, "Training job was not found")
    return _snapshot(next(reversed(known)), lines)


class CancelIn(BaseModel):
    job_id: str | None = None


@app.post("/train/cancel")
def train_cancel(body: CancelIn | None = None) -> dict:
    """Stop a training run: the child process is killed and the one-run-at-a-time lock is freed."""
    wanted = body.job_id if body else None
    with _lock:
        if wanted:
            if wanted not in _jobs:
                raise HTTPException(404, "Training job was not found")
            job_id = wanted
        else:
            active = [key for key, job in _jobs.items() if job["status"] in ("queued", "running")]
            if not active:
                raise HTTPException(409, "No training run is in progress")
            job_id = active[-1]
        status = _jobs[job_id]["status"]
    if status in ("queued", "running"):
        _cancels[job_id].set()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with _lock:
                if _jobs[job_id]["status"] not in ("queued", "running"):
                    break
            time.sleep(0.1)
    return _snapshot(job_id)


@app.get("/models")
def models() -> dict:
    return describe()


@app.post("/models/active")
def models_active(body: ActiveIn) -> dict:
    try:
        row = activate(body.name)
    except ModelGuard as exc:
        raise HTTPException(exc.status, exc.detail) from exc
    _forget_model()
    return row


@app.post("/models/import")
async def models_import(file: UploadFile = File(...), name: str = Form("")) -> dict:
    raw = await file.read()
    chosen = name or (file.filename or "")
    try:
        row = import_weights(chosen, raw)
    except ModelGuard as exc:
        raise HTTPException(exc.status, exc.detail) from exc
    return row


@app.get("/model")
def model() -> FileResponse:
    path = active_file()
    if path is None:
        raise HTTPException(404, "No weights yet")
    return FileResponse(path, media_type="application/octet-stream", filename=path.name)
