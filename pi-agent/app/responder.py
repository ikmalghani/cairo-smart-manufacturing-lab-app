"""ASM MQTT NOREAD responder. Shares the frame grabber with the UI."""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from datetime import datetime, timezone

from .infer import detect

DEFAULTS = {
    "mqtt_host": "10.20.21.15",
    "mqtt_port": 1883,
    "mqtt_username": "asm-service",
    "mqtt_password": "",
    "api_token": "",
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
    "barcodes": [],
}


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


log = logging.getLogger("utm.responder")


def _slim_detections(detections: list) -> list[dict]:
    slim = []
    for item in detections:
        if not isinstance(item, dict):
            continue
        slim.append({"label": item.get("label"), "conf": item.get("conf"), "bbox": item.get("bbox")})
    return slim


def trial_reason(frame_bytes: int, scored: dict, label: str | None, sku_match: bool) -> str:
    if frame_bytes == 0:
        return "camera frame empty"
    error = scored.get("error")
    if error:
        return f"worker error: {error}"
    if scored.get("model_loaded") is False:
        return "model not loaded"
    if not (scored.get("detections") or []):
        return "no detection above conf"
    if not sku_match:
        return f"label {label} has no SKU in Pi list"
    return "identified"


class Responder:
    def __init__(self, grabber, stacklight) -> None:
        self.grabber = grabber
        self.stacklight = stacklight
        self.config = dict(DEFAULTS)
        self.connected = False
        self.trials = deque(maxlen=50)
        self.frames = deque(maxlen=20)
        self._lock = threading.Lock()
        self._client = None

    def start(self) -> None:
        threading.Thread(target=self._connect, name="mqtt", daemon=True).start()

    def update_config(self, patch: dict) -> dict:
        with self._lock:
            for key, value in patch.items():
                if key in DEFAULTS or key == "barcodes":
                    self.config[key] = value
            snapshot = dict(self.config)
        if self._client is not None:
            self._reconnect()
        return snapshot

    def barcode_for(self, sku: str) -> str | None:
        with self._lock:
            rows = list(self.config.get("barcodes") or [])
        for row in rows:
            if row.get("sku") == sku:
                return row.get("barcode")
        return None

    def remember(
        self,
        request: dict,
        response: dict,
        latency_ms: float,
        error: str | None = None,
        *,
        detections: list | None = None,
        label: str | None = None,
        sku_match: bool = False,
        barcode: str | None = None,
        device: str | None = None,
        model_name: str | None = None,
        model_loaded: bool | None = None,
        frame: bytes | None = None,
        reason: str = "no detection above conf",
    ) -> None:
        self.trials.appendleft(
            {
                "ts": iso_now(),
                "request": request,
                "response": response,
                "latency_ms": latency_ms,
                "error": error,
                "detections": _slim_detections(detections or []),
                "label": label,
                "sku_match": sku_match,
                "barcode": barcode,
                "device": device,
                "model_name": model_name,
                "model_loaded": model_loaded,
                "frame_bytes": len(frame or b""),
                "reason": reason,
            }
        )
        self.frames.appendleft(frame or b"")

    def merge_master_barcodes(self, payload: dict) -> int:
        """Update barcodes for SKUs already on the Pi. Do not add or remove rows."""
        incoming = payload.get("barcodes") or []
        updated = 0
        with self._lock:
            rows = list(self.config.get("barcodes") or [])
            by_sku = {row.get("sku"): row for row in rows if isinstance(row, dict) and row.get("sku")}
            for item in incoming:
                if not isinstance(item, dict):
                    continue
                sku = item.get("sku")
                if sku not in by_sku or item.get("barcode") is None:
                    continue
                by_sku[sku]["barcode"] = item.get("barcode")
                updated += 1
            self.config["barcodes"] = rows
        log.info(
            "Master barcode message updated %s existing row(s); unknown SKUs were left out and no rows were removed",
            updated,
        )
        return updated

    def publish_master(self, payload: dict) -> bool:
        client = self._client
        if client is None or not self.connected:
            with self._lock:
                self.config["barcodes"] = payload.get("barcodes") or []
            return False
        with self._lock:
            topic = self.config["topic_master"]
            self.config["barcodes"] = payload.get("barcodes") or []
        client.publish(topic, json.dumps(payload), qos=1)
        return True

    def _connect(self) -> None:
        try:
            from paho.mqtt.client import CallbackAPIVersion, Client
        except Exception:
            return
        # Distinct from the host vision-identify client so this agent does not
        # kick that session off the broker.
        client = Client(CallbackAPIVersion.VERSION2, client_id="utm-pi-agent")
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.reconnect_delay_set(2, 30)
        self._client = client
        self._apply_auth(client)
        with self._lock:
            host = self.config["mqtt_host"]
            port = int(self.config["mqtt_port"])
        try:
            client.connect_async(host, port, keepalive=30)
            client.loop_start()
        except Exception:
            self.connected = False

    def _apply_auth(self, client) -> None:
        with self._lock:
            username = self.config.get("mqtt_username") or ""
            password = self.config.get("mqtt_password") or ""
        if username:
            client.username_pw_set(username, password or None)

    def _reconnect(self) -> None:
        client = self._client
        if client is None:
            self._connect()
            return
        self._apply_auth(client)
        try:
            client.disconnect()
        except Exception:
            pass
        with self._lock:
            host = self.config["mqtt_host"]
            port = int(self.config["mqtt_port"])
        try:
            client.connect_async(host, port, keepalive=30)
        except Exception:
            self.connected = False

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:  # noqa: ANN001
        value = getattr(reason_code, "value", reason_code)
        try:
            ok = int(value) == 0
        except (TypeError, ValueError):
            ok = False
        self.connected = ok
        if not ok:
            self.stacklight.mirror_mode(self.grabber.mode, False)
            return
        with self._lock:
            topics = [
                self.config["topic_identify"],
                self.config["topic_master"],
                self.config["topic_control"],
            ]
            status_topic = self.config["topic_status"]
            mode = self.grabber.mode
        for topic in topics:
            client.subscribe(topic, qos=1)
        client.publish(status_topic, json.dumps({"mode": mode, "armed": mode == "responder", "mqtt": True, "timestamp": iso_now()}), qos=1)
        self.stacklight.mirror_mode(mode, True)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:  # noqa: ANN001
        self.connected = False
        self.stacklight.mirror_mode(self.grabber.mode, False)

    def _on_message(self, client, userdata, message) -> None:  # noqa: ANN001
        try:
            payload = json.loads(message.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        topic = message.topic
        with self._lock:
            master = self.config["topic_master"]
            control = self.config["topic_control"]
            identify = self.config["topic_identify"]
        if topic == master:
            self.merge_master_barcodes(payload if isinstance(payload, dict) else {})
            return
        if topic == control:
            mode = payload.get("mode")
            command = payload.get("command")
            if command == "arm":
                mode = "responder"
            elif command == "disarm":
                mode = "ui"
            if mode in ("ui", "responder"):
                self.grabber.set_mode(mode)
                self.stacklight.mirror_mode(mode, self.connected)
            return
        if topic == identify:
            if self.grabber.mode != "responder":
                return
            if payload.get("result") == 0 and not payload.get("barcode"):
                threading.Thread(target=self.handle_noread, args=(payload,), daemon=True).start()

    def handle_noread(self, request: dict) -> dict:
        import time

        with self._lock:
            delay = float(self.config.get("identify_delay") or 0)
            conf = float(self.config.get("inference_conf") or 0.4)
            topic = self.config["topic_ack"]
            config = dict(self.config)
        if delay:
            time.sleep(delay)
        frame, _bbox = self.grabber.latest()
        frame_bytes = len(frame or b"")
        started = time.perf_counter()
        scored = detect(frame, conf, config)
        detections = _slim_detections(scored.get("detections") or [])
        label = detections[0]["label"] if detections else None
        barcode = self.barcode_for(label) if label else None
        sku_match = barcode is not None
        error = scored.get("error") if isinstance(scored.get("error"), str) else None
        reason = trial_reason(frame_bytes, scored, label if isinstance(label, str) else None, sku_match)
        ack = {
            "id": request.get("id"),
            "result": 1 if barcode else 0,
            "barcode": barcode,
            "message": "identified" if barcode else "no read",
            "timestamp": iso_now(),
        }
        latency_ms = round((time.perf_counter() - started) * 1000 + delay * 1000, 1)
        client = self._client
        if client is not None and self.connected:
            client.publish(topic, json.dumps(ack), qos=1)
        self.remember(
            request,
            ack,
            latency_ms,
            error,
            detections=detections,
            label=label if isinstance(label, str) else None,
            sku_match=sku_match,
            barcode=barcode,
            device=scored.get("device"),
            model_name=scored.get("model_name"),
            model_loaded=scored.get("model_loaded") if isinstance(scored.get("model_loaded"), bool) else None,
            frame=frame if frame else b"",
            reason=reason,
        )
        return {
            "ack": ack,
            "detection": detections[0] if detections else None,
            "detections": detections,
            "label": label,
            "sku_match": sku_match,
            "latency_ms": latency_ms,
            "device": scored.get("device"),
            "model_name": scored.get("model_name"),
            "model_loaded": scored.get("model_loaded"),
            "frame_bytes": frame_bytes,
            "reason": reason,
            "error": error,
            "topic": topic,
        }
