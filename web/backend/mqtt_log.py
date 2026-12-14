"""Read-only MQTT trace log for the console. This client never publishes."""

from __future__ import annotations

import base64
import json
import logging
import os
import queue
import threading
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import db

log = logging.getLogger("utm.mqtt_log")
PAYLOAD_CAP = 64 * 1024
KL = ZoneInfo("Asia/Kuala_Lumpur")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def mqtt_topic_match(pattern: str, topic: str) -> bool:
    if pattern == "#":
        return True
    parts = pattern.split("/")
    levels = topic.split("/")
    for index, part in enumerate(parts):
        if part == "#":
            return True
        if index >= len(levels):
            return False
        if part != "+" and part != levels[index]:
            return False
    return len(parts) == len(levels)


def _prepare(raw: bytes) -> dict:
    size = len(raw)
    truncated = 0
    try:
        raw.decode("utf-8")
        binary = False
        stored = raw
    except UnicodeDecodeError:
        binary = True
        stored = base64.b64encode(raw)
    if len(stored) > PAYLOAD_CAP:
        stored = stored[:PAYLOAD_CAP]
        truncated = 1
    text = stored.decode("ascii" if binary else "utf-8", errors="ignore")
    correlation = None
    if not binary and not truncated:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            ident = parsed.get("id")
            if isinstance(ident, (str, int, float)) and not isinstance(ident, bool):
                correlation = str(ident)[:200]
    return {
        "received_at": utc_now(),
        "payload_size": size,
        "payload_text": text,
        "payload_base64": 1 if binary else 0,
        "truncated": truncated,
        "correlation_id": correlation,
    }


def suback_warning(reason_code_list) -> str | None:
    codes = list(reason_code_list or [])
    refused = []
    for code in codes:
        value = getattr(code, "value", code)
        try:
            number = int(value)
        except (TypeError, ValueError):
            number = 128
        if number >= 128:
            refused.append(str(code))
    if not refused:
        return None
    return "MQTT log not listening: broker refused the subscription ({})".format(", ".join(refused))


def client_id() -> str:
    settings = db.get_settings()
    suffix = str(settings.get("mqtt_log_client_suffix") or "")
    if not suffix:
        suffix = uuid.uuid4().hex[:8]
        db.update_settings({"mqtt_log_client_suffix": suffix})
    return f"utm-console-log-{suffix}"


def _conn():
    conn = db.get_conn()
    conn.create_function(
        "mqtt_topic_match",
        2,
        lambda pattern, topic: 1 if mqtt_topic_match(str(pattern), str(topic)) else 0,
    )
    return conn


def insert_messages(rows: list[dict]) -> list[dict]:
    if not rows:
        return []
    conn = _conn()
    saved = []
    for row in rows:
        cur = conn.execute(
            """
            INSERT INTO mqtt_log (
                received_at, topic, qos, retain, payload_size, payload_text,
                payload_base64, truncated, correlation_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["received_at"],
                row["topic"],
                int(row["qos"]),
                1 if row["retain"] else 0,
                int(row["payload_size"]),
                row["payload_text"],
                int(row["payload_base64"]),
                int(row["truncated"]),
                row.get("correlation_id"),
            ),
        )
        stored = dict(row)
        stored["id"] = int(cur.lastrowid)
        stored["retain"] = bool(stored["retain"])
        stored["payload_base64"] = bool(stored["payload_base64"])
        stored["truncated"] = bool(stored["truncated"])
        saved.append(stored)
    conn.commit()
    return saved


def record_payload(topic: str, qos: int, retain: bool, raw: bytes) -> dict:
    row = _prepare(raw)
    row.update({"topic": topic, "qos": qos, "retain": retain})
    saved = insert_messages([row])[0]
    listener.notify(saved)
    return saved


def _filters(topic: str | None, q: str | None, start: str | None, end: str | None, correlation_id: str | None):
    clauses = ["1=1"]
    args: list = []
    if topic:
        if any(mark in topic for mark in "#+"):
            clauses.append("mqtt_topic_match(?, topic)")
            args.append(topic)
        else:
            clauses.append("instr(topic, ?) > 0")
            args.append(topic)
    if q:
        clauses.append("instr(payload_text, ?) > 0")
        args.append(q)
    if start:
        clauses.append("received_at >= ?")
        args.append(start)
    if end:
        clauses.append("received_at <= ?")
        args.append(end)
    if correlation_id:
        clauses.append("correlation_id = ?")
        args.append(correlation_id)
    return " AND ".join(clauses), args


def _public(row) -> dict:
    item = dict(row)
    item["retain"] = bool(item["retain"])
    item["payload_base64"] = bool(item["payload_base64"])
    item["truncated"] = bool(item["truncated"])
    return item


def query_messages(
    topic: str | None = None,
    q: str | None = None,
    start: str | None = None,
    end: str | None = None,
    correlation_id: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict:
    limit = max(1, min(int(limit), 500))
    offset = max(0, int(offset))
    where, args = _filters(topic, q, start, end, correlation_id)
    conn = _conn()
    total = conn.execute(f"SELECT COUNT(*) AS n FROM mqtt_log WHERE {where}", args).fetchone()["n"]
    rows = conn.execute(
        f"SELECT * FROM mqtt_log WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
        (*args, limit, offset),
    ).fetchall()
    messages = [_public(row) for row in reversed(rows)]
    return {"messages": messages, "total": total, "limit": limit, "offset": offset}


def query_topics() -> dict:
    conn = _conn()
    rows = conn.execute(
        """
        SELECT topic, COUNT(*) AS count, MAX(received_at) AS last_seen
        FROM mqtt_log
        GROUP BY topic
        ORDER BY last_seen DESC
        """
    ).fetchall()
    return {"topics": [dict(row) for row in rows]}


def export_rows(fmt: str, topic: str | None, q: str | None, start: str | None, end: str | None, correlation_id: str | None):
    where, args = _filters(topic, q, start, end, correlation_id)
    conn = _conn()
    rows = conn.execute(
        f"SELECT * FROM mqtt_log WHERE {where} ORDER BY id ASC LIMIT 100000",
        args,
    ).fetchall()
    return [_public(row) for row in rows]


def prune() -> None:
    settings = db.get_settings()
    days = int(settings.get("mqtt_log_retain_days") or 30)
    max_rows = int(settings.get("mqtt_log_max_rows") or 500000)
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="milliseconds")
    conn = _conn()
    conn.execute("DELETE FROM mqtt_log WHERE received_at < ?", (cutoff,))
    conn.execute(
        """
        DELETE FROM mqtt_log WHERE id NOT IN (
            SELECT id FROM mqtt_log ORDER BY id DESC LIMIT ?
        )
        """,
        (max_rows,),
    )
    conn.commit()


def messages_today() -> int:
    start = datetime.now(KL).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    conn = _conn()
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM mqtt_log WHERE received_at >= ?",
        (start.isoformat(timespec="milliseconds"),),
    ).fetchone()
    return int(row["n"])


def last_message_at() -> str | None:
    conn = _conn()
    row = conn.execute("SELECT MAX(received_at) AS ts FROM mqtt_log").fetchone()
    return row["ts"] if row else None


class Listener:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._client = None
        self._queue: queue.Queue = queue.Queue()
        self._listeners: list = []
        self.connected = False
        self.subscribed = False
        self.warning: str | None = "MQTT log not listening: not started"
        self._stop = threading.Event()
        self._disabled_env = False
        self._applied: tuple | None = None
        self._writer = threading.Thread(target=self._flush_loop, name="mqtt-log-writer", daemon=True)
        self._pruner = threading.Thread(target=self._prune_loop, name="mqtt-log-prune", daemon=True)
        self._started = False

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._writer.start()
        self._pruner.start()
        if os.environ.get("MQTT_LOG_DISABLE") == "1":
            self._disabled_env = True
            self.warning = "MQTT log not listening: listener is off"
            return
        self._connect()

    def stop(self) -> None:
        self._stop.set()
        self._disconnect()

    def notify(self, row: dict) -> None:
        with self._lock:
            listeners = list(self._listeners)

        def send(callback, item) -> None:
            try:
                callback(item)
            except Exception:
                pass

        for callback in listeners:
            send(callback, row)

    def add_listener(self, callback) -> None:
        with self._lock:
            self._listeners.append(callback)

    def remove_listener(self, callback) -> None:
        with self._lock:
            self._listeners = [item for item in self._listeners if item is not callback]

    def status(self) -> dict:
        settings = db.get_settings()
        enabled = bool(settings.get("mqtt_log_enabled", True)) and not self._disabled_env
        warning = self.warning
        if not settings.get("mqtt_log_enabled", True):
            warning = "MQTT log not listening: listener is off"
        elif self._disabled_env:
            warning = "MQTT log not listening: listener is off"
        return {
            "listening": self.connected and self.subscribed and enabled,
            "connected": self.connected and enabled,
            "client_id": client_id(),
            "broker": f"{settings['mqtt_host']}:{int(settings['mqtt_port'])}",
            "warning": None if self.connected and self.subscribed and enabled else warning,
            "messages_today": messages_today(),
            "last_message_at": last_message_at(),
            "enabled": bool(settings.get("mqtt_log_enabled", True)),
            "retain_days": int(settings.get("mqtt_log_retain_days") or 30),
            "max_rows": int(settings.get("mqtt_log_max_rows") or 500000),
        }

    def reconfigure(self) -> None:
        if self._disabled_env or not self._started:
            return
        settings = db.get_settings()
        key = (
            str(settings.get("mqtt_host") or ""),
            int(settings.get("mqtt_port") or 0),
            str(settings.get("mqtt_username") or ""),
            str(settings.get("mqtt_password") or ""),
            bool(settings.get("mqtt_log_enabled", True)),
        )
        if key == self._applied and (self._client is not None or not key[4]):
            return
        self._applied = key
        self._disconnect()
        self._connect()

    def _disconnect(self) -> None:
        client = self._client
        self._client = None
        self.connected = False
        self.subscribed = False
        if client is None:
            return
        try:
            client.loop_stop()
            client.disconnect()
        except Exception:
            pass

    def _connect(self) -> None:
        settings = db.get_settings()
        if not settings.get("mqtt_log_enabled", True):
            self.warning = "MQTT log not listening: listener is off"
            self.connected = False
            self.subscribed = False
            self._applied = (
                str(settings.get("mqtt_host") or ""),
                int(settings.get("mqtt_port") or 0),
                str(settings.get("mqtt_username") or ""),
                str(settings.get("mqtt_password") or ""),
                False,
            )
            return
        try:
            from paho.mqtt.client import CallbackAPIVersion, Client
        except Exception as exc:  # noqa: BLE001
            self.warning = f"MQTT log not listening: {exc}"
            return
        ident = client_id()
        client = Client(CallbackAPIVersion.VERSION2, client_id=ident, clean_session=True)
        client.will_clear()
        client.reconnect_delay_set(1, 30)

        def _blocked_publish(*_args, **_kwargs):
            raise RuntimeError("MQTT log client does not publish")

        client.publish = _blocked_publish  # type: ignore[method-assign]
        username = settings.get("mqtt_username") or ""
        password = settings.get("mqtt_password") or ""
        if username:
            client.username_pw_set(username, password or None)
        client.on_connect = self._on_connect
        client.on_connect_fail = self._on_connect_fail
        client.on_disconnect = self._on_disconnect
        client.on_subscribe = self._on_subscribe
        client.on_message = self._on_message
        self._client = client
        host = settings["mqtt_host"]
        port = int(settings["mqtt_port"])
        try:
            client.connect_async(host, port, keepalive=30)
            client.loop_start()
            self._applied = (
                str(host),
                port,
                str(settings.get("mqtt_username") or ""),
                str(settings.get("mqtt_password") or ""),
                True,
            )
            self.warning = f"MQTT log not listening: connecting to {host}:{port}"
        except Exception as exc:  # noqa: BLE001
            self.connected = False
            self.subscribed = False
            self.warning = f"MQTT log not listening: {exc}"

    def _on_connect_fail(self, client, userdata) -> None:  # noqa: ANN001
        self.connected = False
        self.subscribed = False
        settings = db.get_settings()
        if not settings.get("mqtt_log_enabled", True) or self._disabled_env:
            self.warning = "MQTT log not listening: listener is off"
            return
        self.warning = f"MQTT log not listening: connection to {settings['mqtt_host']}:{int(settings['mqtt_port'])} failed"

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:  # noqa: ANN001
        value = getattr(reason_code, "value", reason_code)
        try:
            ok = int(value) == 0
        except (TypeError, ValueError):
            ok = False
        if not ok:
            self.connected = False
            self.subscribed = False
            self.warning = f"MQTT log not listening: broker refused the connection ({reason_code})"
            return
        self.connected = True
        self.warning = "MQTT log not listening: waiting for the subscription"
        client.subscribe("#", qos=0)

    def _on_subscribe(self, client, userdata, mid, reason_code_list, properties) -> None:  # noqa: ANN001
        refused = suback_warning(reason_code_list)
        if refused:
            self.subscribed = False
            self.warning = refused
            return
        self.subscribed = True
        self.warning = None

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:  # noqa: ANN001
        self.connected = False
        self.subscribed = False
        if self.warning and "refused the subscription" in self.warning:
            return
        settings = db.get_settings()
        if not settings.get("mqtt_log_enabled", True) or self._disabled_env:
            self.warning = "MQTT log not listening: listener is off"
            return
        value = getattr(reason_code, "value", reason_code)
        try:
            normal = int(value) == 0
        except (TypeError, ValueError):
            normal = False
        if not normal:
            self.warning = f"MQTT log not listening: disconnected ({reason_code})"

    def _on_message(self, client, userdata, message) -> None:  # noqa: ANN001
        raw = message.payload if isinstance(message.payload, (bytes, bytearray)) else bytes(message.payload)
        prepared = _prepare(bytes(raw))
        prepared.update({"topic": message.topic, "qos": int(message.qos), "retain": bool(message.retain)})
        self._queue.put(prepared)

    def _flush_loop(self) -> None:
        while not self._stop.is_set():
            try:
                first = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            batch = [first]
            while len(batch) < 200:
                try:
                    batch.append(self._queue.get_nowait())
                except queue.Empty:
                    break
            try:
                for row in insert_messages(batch):
                    self.notify(row)
            except Exception:
                log.exception("MQTT log insert failed")

    def _prune_loop(self) -> None:
        while not self._stop.wait(60):
            try:
                prune()
            except Exception:
                log.exception("MQTT log prune failed")


listener = Listener()
