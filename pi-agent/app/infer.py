"""Route a frame to the remote LAN worker or local YOLOv8n, with optional fallback."""

from __future__ import annotations

import io
import platform
from pathlib import Path

import httpx
from PIL import Image

_model = None
_model_path = ""


def device_label(loaded: bool) -> tuple[str, str | None]:
    try:
        import torch

        if torch.cuda.is_available():
            name = torch.cuda.get_device_name(0)
            return f"CUDA: {name}", name
    except Exception:
        pass
    model = ""
    try:
        model = Path("/proc/device-tree/model").read_text(errors="ignore")
    except OSError:
        model = ""
    if "Raspberry" in model:
        return "CPU: Raspberry Pi 5", None
    if loaded:
        return f"CPU: {platform.machine()}", None
    return f"CPU: {platform.machine()}", None


def detect(jpeg: bytes, conf: float, config: dict, route: str = "auto") -> dict:
    import time

    started = time.perf_counter()
    if route == "remote":
        use_remote = True
    elif route == "local":
        use_remote = False
    else:
        use_remote = config.get("inference_mode") == "remote"
    if use_remote:
        try:
            return _remote(jpeg, conf, config, started)
        except Exception:
            if route == "remote" or not config.get("inference_fallback", True):
                raise
    result = _local(jpeg, conf, config, started)
    result["fell_back"] = use_remote
    return result


def _remote(jpeg: bytes, conf: float, config: dict, started: float) -> dict:
    timeout = float(config.get("inference_timeout_ms", 2500)) / 1000
    url = str(config["inference_url"]).rstrip("/") + "/detect"
    response = httpx.post(
        url,
        files={"frame": ("frame.jpg", jpeg, "image/jpeg")},
        data={"conf": str(conf)},
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    payload["fell_back"] = False
    payload.setdefault("latency_ms", round((__import__("time").perf_counter() - started) * 1000, 1))
    return payload


def _local(jpeg: bytes, conf: float, config: dict, started: float) -> dict:
    path = config.get("inference_model") or "/opt/vision-identify/models/detector.pt"
    detections, loaded = _yolo(jpeg, conf, path)
    if not loaded:
        detections = _mock(jpeg, config, conf)
    device, gpu = device_label(loaded)
    return {
        "detections": detections,
        "latency_ms": round((__import__("time").perf_counter() - started) * 1000, 1),
        "device": device,
        "gpu_name": gpu,
        "model_loaded": loaded,
        "model_path": path,
        "simulated": not loaded,
        "fell_back": False,
    }


def _yolo(jpeg: bytes, conf: float, path: str) -> tuple[list[dict], bool]:
    global _model, _model_path
    if not Path(path).is_file():
        return [], False
    try:
        from ultralytics import YOLO
    except Exception:
        return [], False
    if _model is None or _model_path != path:
        _model = YOLO(path)
        _model_path = path
    image = Image.open(io.BytesIO(jpeg)).convert("RGB")
    width, height = image.size
    results = _model.predict(source=image, conf=conf, verbose=False)
    found = []
    for result in results:
        names = result.names
        boxes = result.boxes
        if boxes is None:
            continue
        for box in boxes:
            cls_id = int(box.cls[0])
            xyxy = box.xyxy[0].tolist()
            found.append(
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
    return found, True


def _mock(jpeg: bytes, config: dict, conf: float) -> list[dict]:
    barcodes = config.get("barcodes") or []
    label = barcodes[0]["sku"] if barcodes else "parcel"
    if conf > 0.99:
        return []
    return [{"label": label, "conf": 0.81, "bbox": [0.36, 0.42, 0.58, 0.68], "simulated": True}]
