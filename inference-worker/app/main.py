"""YOLOv8n detect and train service for a LAN workstation."""

from __future__ import annotations

import io
import json
import os
import shutil
import threading
import time
import zipfile
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from PIL import Image

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
MODEL_PATH = Path(os.environ.get("MODEL_PATH", DATA_DIR / "models" / "detector.pt"))

app = FastAPI(title="UTM inference worker", version="1.0.0")
_jobs: dict[str, dict] = {}
_lock = threading.Lock()
_model = None
_loaded_path = ""


def device_info() -> tuple[str, str | None]:
    try:
        import torch

        if torch.cuda.is_available():
            name = torch.cuda.get_device_name(0)
            return f"CUDA: {name}", name
    except Exception:
        pass
    return "CPU", None


def _load_model():
    global _model, _loaded_path
    if not MODEL_PATH.is_file():
        return None
    try:
        from ultralytics import YOLO
    except Exception:
        return None
    if _model is None or _loaded_path != str(MODEL_PATH):
        _model = YOLO(str(MODEL_PATH))
        _loaded_path = str(MODEL_PATH)
    return _model


def classes_of(model) -> list[str]:
    if model is None:
        return []
    names = getattr(model, "names", {}) or {}
    if isinstance(names, dict):
        return [names[key] for key in sorted(names)]
    return list(names)


@app.get("/health")
def health() -> dict:
    model = _load_model()
    device, gpu = device_info()
    return {
        "status": "ok",
        "device": device,
        "gpu_name": gpu,
        "model_loaded": model is not None,
        "model_path": str(MODEL_PATH),
        "classes": classes_of(model),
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
        "model_path": str(MODEL_PATH),
    }


def _log(job_id: str, line: str, progress: float, status: str) -> None:
    with _lock:
        job = _jobs[job_id]
        job["log"] = (job["log"] + "\n" if job["log"] else "") + line
        job["progress"] = progress
        job["status"] = status


def _train(job_id: str, raw: bytes) -> None:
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
            _log(job_id, "Dataset has no images", 1, "failed")
            return
        mosaic = 0.0 if count < 60 else 1.0
        _log(job_id, f"{count} images, {len(classes)} classes, mosaic {'off' if count < 60 else 'on'}", 0.05, "running")
        try:
            from ultralytics import YOLO
        except Exception:
            for epoch in range(1, 4):
                _log(job_id, f"epoch {epoch}/3  ultralytics not installed, simulated step", epoch / 3, "running")
                time.sleep(0.2)
            _log(job_id, "Simulated training finished. Install ultralytics to write detector.pt", 1, "done")
            with _lock:
                _jobs[job_id]["simulated"] = True
            return
        names = {index: name for index, name in enumerate(classes)}
        yaml_path = work / "data.yaml"
        yaml_path.write_text(
            "path: .\ntrain: images\nval: images\nnames:\n" + "".join(f"  {i}: {name}\n" for i, name in names.items())
        )
        model = YOLO("yolov8n.pt")

        def on_epoch(trainer) -> None:  # noqa: ANN001
            epoch = int(getattr(trainer, "epoch", 0)) + 1
            total = int(getattr(trainer, "epochs", 1)) or 1
            _log(job_id, f"epoch {epoch}/{total}", epoch / total, "running")

        try:
            model.add_callback("on_fit_epoch_end", on_epoch)
        except Exception:
            pass
        epochs = 20 if count < 60 else 40
        model.train(
            data=str(yaml_path),
            epochs=epochs,
            imgsz=640,
            mosaic=mosaic,
            mixup=0.0 if count < 60 else 0.05,
            degrees=0.0 if count < 60 else 5.0,
            project=str(work / "runs"),
            name="train",
            exist_ok=True,
        )
        best = work / "runs" / "train" / "weights" / "best.pt"
        if not best.is_file():
            found = list((work / "runs").rglob("best.pt"))
            best = found[0] if found else best
        if best.is_file():
            MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(best, MODEL_PATH)
            global _model, _loaded_path
            _model = None
            _loaded_path = ""
            _log(job_id, f"weights {MODEL_PATH}", 1, "done")
        else:
            _log(job_id, "Training ended without best.pt", 1, "failed")
    except Exception as exc:  # noqa: BLE001
        _log(job_id, f"Training failed: {exc}", 1, "failed")


@app.post("/train")
async def train(dataset: UploadFile = File(...)) -> dict:
    raw = await dataset.read()
    if not raw:
        raise HTTPException(400, "Dataset zip is empty")
    job_id = uuid4().hex[:8]
    with _lock:
        _jobs[job_id] = {
            "job_id": job_id,
            "status": "queued",
            "progress": 0,
            "log": "",
            "classes": [],
            "simulated": False,
        }
    threading.Thread(target=_train, args=(job_id, raw), daemon=True).start()
    return {"job_id": job_id, "status": "queued"}


@app.get("/train/status")
def train_status(job_id: str | None = None) -> dict:
    with _lock:
        if job_id and job_id in _jobs:
            return dict(_jobs[job_id])
        if not _jobs:
            return {"status": "idle", "progress": 0, "log": "", "classes": []}
        if job_id:
            raise HTTPException(404, "Training job was not found")
        return dict(next(reversed(_jobs.values())))


@app.get("/model")
def model() -> FileResponse:
    if not MODEL_PATH.is_file():
        raise HTTPException(404, "No weights yet")
    return FileResponse(MODEL_PATH, media_type="application/octet-stream", filename="detector.pt")
