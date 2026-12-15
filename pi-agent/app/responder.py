"""ASM MQTT NOREAD responder. Shares the frame grabber with the UI."""

from __future__ import annotations

import json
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


class Responder:
    def __init__(self, grabber, stacklight) -> None:
        self.grabber = grabber
        self.stacklight = stacklight
        self.config = dict(DEFAULTS)
        self.connected = False
        self.trials = deque(maxlen=50)
        # The WMS broadcasts its master barcode list every ~30 min. Keep it apart
        # from the SKU list the console pushes, so a WMS sync can't wipe the
        # label -> barcode mapping the responder relies on.
        self.master_barcodes: list = []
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
            master = list(self.master_barcodes)
        for source in (rows, master):
            for row in source:
                if isinstance(row, dict) and row.get("sku") == sku and row.get("barcode"):
                    return row.get("barcode")
        return None

    def remember(
        self,
        request: dict,
        response: dict,
        latency_ms: float,
        error: str | None = None,
        detections: list | None = None,
        frame_bytes: int = 0,
    ) -> None:
        self.trials.appendleft(
            {
                "ts": iso_now(),
                "request": request,
                "response": response,
                "latency_ms": latency_ms,
                "error": error,
                # What the worker saw on the frame used for this answer.
                "frame_bytes": frame_bytes,
                "detections": [
                    {"label": d.get("label"), "conf": d.get("conf", d.get("confidence"))}
                    for d in (detections or [])
                    if isinstance(d, dict)
                ][:10],
            }
        )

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
            with self._lock:
                self.master_barcodes = payload.get("barcodes") or []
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
        started = time.perf_counter()
        scored = detect(frame, conf, config)
        detections = scored.get("detections") or []

        def score(item: dict) -> float:
            try:
                return float(item.get("conf", item.get("confidence", 0)) or 0)
            except (TypeError, ValueError):
                return 0.0

        ranked = sorted((d for d in detections if isinstance(d, dict)), key=score, reverse=True)
        barcode = None
        best = None
        for item in ranked:
            found = self.barcode_for(item.get("label")) if item.get("label") else None
            if found:
                barcode, best = found, item
                break
        if best is None and ranked:
            best = ranked[0]
        error = scored.get("error")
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
            error if isinstance(error, str) else None,
            detections=ranked,
            frame_bytes=len(frame or b""),
        )
        return {
            "ack": ack,
            "detection": best,
            "latency_ms": latency_ms,
            "device": scored.get("device"),
            "error": error,
            "topic": topic,
        }
