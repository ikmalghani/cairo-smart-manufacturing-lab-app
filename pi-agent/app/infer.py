"""Score a frame on the LAN inference worker. The Pi does not run a model."""

from __future__ import annotations

import time

import httpx


def detect(jpeg: bytes, conf: float, config: dict) -> dict:
    started = time.perf_counter()
    delay = float(config.get("identify_delay") or 0)
    budget = max(0.2, 5.0 - max(0.0, delay))
    configured = float(config.get("inference_timeout_ms") or 2500) / 1000
    timeout = min(configured, budget)

    def elapsed() -> float:
        return round((time.perf_counter() - started) * 1000, 1)

    if not jpeg:
        return {
            "detections": [],
            "latency_ms": elapsed(),
            "device": "unavailable",
            "model_loaded": False,
            "model_path": "",
            "error": "Camera not found: /dev/video0",
        }
    url = str(config.get("inference_url") or "").rstrip("/")
    if not url:
        return {
            "detections": [],
            "latency_ms": elapsed(),
            "device": "unavailable",
            "model_loaded": False,
            "model_path": "",
            "error": "Inference worker not found",
        }
    try:
        response = httpx.post(
            url + "/detect",
            files={"frame": ("frame.jpg", jpeg, "image/jpeg")},
            data={"conf": str(conf)},
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.json()
    except httpx.TimeoutException:
        return {
            "detections": [],
            "latency_ms": elapsed(),
            "device": "unavailable",
            "model_loaded": False,
            "model_path": "",
            "error": "Inference worker timed out",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "detections": [],
            "latency_ms": elapsed(),
            "device": "unavailable",
            "model_loaded": False,
            "model_path": "",
            "error": f"Inference worker not found ({exc})",
        }
    payload.setdefault("detections", [])
    payload.setdefault("latency_ms", elapsed())
    payload.setdefault("device", None)
    payload.setdefault("model_loaded", None)
    payload.setdefault("model_name", None)
    payload.setdefault("model_path", "")
    return payload
