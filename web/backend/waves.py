"""Send one wave to the ASM. This client publishes only WMS/asm/wave/download."""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import db
from mqtt_log import suback_warning, utc_now

WAVE_TOPIC = "WMS/asm/wave/download"
WAVE_ACK = "WMS/asm/wave/download/ack"
PROGRESS_TOPIC = "ASM/wms/#"
NO_REPLY = "No reply from ASM within 15 s"
KL = ZoneInfo("Asia/Kuala_Lumpur")
DEFAULT_CONSIGNEE = "CUST-101"
DEFAULT_ROUTE = "ALPHAA-1"
DEFAULT_STOP = "Stop A1"


class WaveError(Exception):
    pass


def ack_timeout() -> float:
    raw = os.environ.get("WAVE_ACK_TIMEOUT")
    if not raw:
        return 15.0
    try:
        return max(0.05, float(raw))
    except ValueError:
        return 15.0


APP_SEQ_START = 9001


def _app_seqs() -> tuple[set[int], set[int]]:
    """Sequence numbers this month's app waves and orders already used."""
    now = datetime.now(KL)
    wave_re = re.compile(rf"^WAVE-{now:%y%m}(\d{{4,}})$")
    order_re = re.compile(rf"^ORD-{now:%Y%m}-(\d{{4,}})$")
    waves_used: set[int] = set()
    orders_used: set[int] = set()
    conn = db.get_conn()
    for row in conn.execute("SELECT wave_no, payload FROM waves"):
        found = wave_re.match(str(row["wave_no"] or ""))
        if found:
            waves_used.add(int(found.group(1)))
        try:
            payload = json.loads(row["payload"] or "{}")
        except ValueError:
            continue
        for order in payload.get("orders") or []:
            hit = order_re.match(str(order.get("orderNo") or "")) if isinstance(order, dict) else None
            if hit:
                orders_used.add(int(hit.group(1)))
    return waves_used, orders_used


def _next(used: set[int]) -> int:
    number = max([APP_SEQ_START - 1, *used]) + 1
    return number


def new_wave_no() -> str:
    """WMS-style wave number, WAVE-YYMM####, counting from 9001 each month."""
    used, _ = _app_seqs()
    return f"WAVE-{datetime.now(KL):%y%m}{_next(used):04d}"


def new_order_nos(count: int = 1) -> list[str]:
    """WMS-style order numbers, ORD-YYYYMM-####, counting from 9001 each month."""
    _, used = _app_seqs()
    start = _next(used)
    month = f"{datetime.now(KL):%Y%m}"
    return [f"ORD-{month}-{start + offset:04d}" for offset in range(max(1, count))]


def client_id() -> str:
    settings = db.get_settings()
    suffix = str(settings.get("wave_client_suffix") or "")
    if not suffix:
        suffix = uuid.uuid4().hex[:8]
        db.update_settings({"wave_client_suffix": suffix})
    ident = f"utm-console-wave-{suffix}"
    log_suffix = str(settings.get("mqtt_log_client_suffix") or "")
    if log_suffix and ident == f"utm-console-log-{log_suffix}":
        suffix = uuid.uuid4().hex[:8]
        db.update_settings({"wave_client_suffix": suffix})
        ident = f"utm-console-wave-{suffix}"
    return ident


def _sku_map() -> dict[int, dict]:
    conn = db.get_conn()
    rows = conn.execute("SELECT * FROM skus").fetchall()
    return {int(row["id"]): dict(row) for row in rows}


def build_payload(body: dict) -> tuple[dict, dict]:
    wave_no = str(body.get("waveNo") or "").strip()
    warehouse = str(body.get("warehouseId") or "").strip()
    if not wave_no:
        raise WaveError("Wave number is required")
    if not warehouse:
        raise WaveError("Warehouse is required")
    orders_in = body.get("orders") or []
    if not isinstance(orders_in, list) or not orders_in:
        raise WaveError("Add at least one order with one line")
    seen: set[str] = set()
    skus = _sku_map()
    orders = []
    request_orders = []
    for order in orders_in:
        if not isinstance(order, dict):
            raise WaveError("Each order needs an order number and one line")
        order_no = str(order.get("orderNo") or "").strip()
        if not order_no:
            raise WaveError("Each order needs an order number")
        if order_no in seen:
            raise WaveError("Order numbers must be unique")
        seen.add(order_no)
        consignee = str(order.get("consigneeId") or "").strip() or DEFAULT_CONSIGNEE
        route = str(order.get("route") or "").strip() or DEFAULT_ROUTE
        stop = str(order.get("stop") or "").strip() or DEFAULT_STOP
        lines = order.get("lines") or []
        if not isinstance(lines, list) or not lines:
            raise WaveError("Add at least one order with one line")
        items = []
        request_lines = []
        for index, line in enumerate(lines, start=1):
            if not isinstance(line, dict):
                raise WaveError("Each line needs a product and a quantity")
            try:
                sku_id = int(line.get("sku_id"))
            except (TypeError, ValueError):
                raise WaveError("Each line needs a product from the SKU database") from None
            product = skus.get(sku_id)
            if product is None:
                raise WaveError("Product was not found")
            asm_sku = str(product.get("asm_sku") or "").strip()
            if not asm_sku:
                label = product.get("sku") or product.get("name") or str(sku_id)
                raise WaveError(f"ASM SKU code is missing for {label}")
            qty_raw = line.get("qty")
            if isinstance(qty_raw, bool) or not isinstance(qty_raw, int) or qty_raw < 1:
                raise WaveError("Quantity must be a positive integer")
            qty = qty_raw
            uom = str(line.get("uom") or product.get("uom") or "EA").strip() or "EA"
            description = str(product.get("asm_description") or "").strip() or str(product.get("name") or asm_sku)
            items.append(
                {
                    "orderLineNo": index,
                    "sku": asm_sku,
                    "skuDescription": description,
                    "qty": qty,
                    "uom": uom,
                    "volume": 0,
                }
            )
            request_lines.append({"sku_id": sku_id, "qty": qty, "uom": uom})
        orders.append(
            {
                "orderNo": order_no,
                "consigneeId": consignee,
                "route": route,
                "stop": stop,
                "items": items,
            }
        )
        request_orders.append(
            {
                "orderNo": order_no,
                "consigneeId": consignee,
                "route": route,
                "stop": stop,
                "lines": request_lines,
            }
        )
    payload = {"waveNo": wave_no, "warehouseId": warehouse, "orders": orders}
    request = {"waveNo": wave_no, "warehouseId": warehouse, "orders": request_orders}
    return payload, request


def collect_ids(value, wave_nos: set[str] | None = None, order_nos: set[str] | None = None) -> tuple[set[str], set[str]]:
    if wave_nos is None:
        wave_nos = set()
    if order_nos is None:
        order_nos = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ("waveNo", "wave_no") and isinstance(item, (str, int)) and not isinstance(item, bool):
                wave_nos.add(str(item))
            elif key in ("orderNo", "order_no") and isinstance(item, (str, int)) and not isinstance(item, bool):
                order_nos.add(str(item))
            else:
                collect_ids(item, wave_nos, order_nos)
    elif isinstance(value, list):
        for item in value:
            collect_ids(item, wave_nos, order_nos)
    return wave_nos, order_nos


def completes_order(topic: str, data: dict) -> bool:
    if topic.rstrip("/").endswith("order/complete"):
        return True
    status = str(data.get("status") or data.get("state") or "").lower()
    if status in {"complete", "completed", "done"}:
        return True
    return data.get("complete") is True


def _loads(raw: str | None):
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _order_view(row, events: list) -> list[dict]:
    payload = _loads(row["payload"]) or {}
    ack = _loads(row["ack"]) or {}
    grids = {}
    for item in ack.get("gridAssignments") or []:
        if isinstance(item, dict) and item.get("orderNo") is not None:
            grids[str(item["orderNo"])] = item.get("gridNo")
    finished: set[str] = set()
    for event in events:
        data = _loads(event["payload"]) or {}
        if completes_order(event["topic"], data if isinstance(data, dict) else {}):
            _, order_nos = collect_ids(data)
            finished.update(order_nos)
    orders = []
    for order in payload.get("orders") or []:
        order_no = str(order.get("orderNo") or "")
        orders.append(
            {
                "orderNo": order_no,
                "consigneeId": order.get("consigneeId") or "",
                "route": order.get("route") or "",
                "stop": order.get("stop") or "",
                "gridNo": grids.get(order_no),
                "complete": order_no in finished,
                "items": order.get("items") or [],
            }
        )
    return orders


def _public(row, events: list | None = None) -> dict:
    if events is None:
        conn = db.get_conn()
        events = conn.execute(
            "SELECT * FROM wave_events WHERE wave_id = ? ORDER BY id",
            (row["id"],),
        ).fetchall()
        events = [dict(item) for item in events]
    orders = _order_view(row, events)
    return {
        "id": row["id"],
        "wave_no": row["wave_no"],
        "warehouse_id": row["warehouse_id"],
        "sent_at": row["sent_at"],
        "status": row["status"],
        "message": row["message"],
        "payload": _loads(row["payload"]),
        "ack": _loads(row["ack"]),
        "request": _loads(row["request"]),
        "orders": orders,
        "order_count": len(orders),
        "complete_count": sum(1 for order in orders if order["complete"]),
        "events": [
            {
                "id": event["id"],
                "received_at": event["received_at"],
                "topic": event["topic"],
                "payload": _loads(event["payload"]),
            }
            for event in events
        ],
    }


def list_waves() -> dict:
    conn = db.get_conn()
    rows = conn.execute("SELECT * FROM waves ORDER BY id DESC").fetchall()
    events = [dict(item) for item in conn.execute("SELECT * FROM wave_events ORDER BY id")]
    grouped: dict[int, list] = {}
    for event in events:
        grouped.setdefault(int(event["wave_id"]), []).append(event)
    return {"waves": [_public(row, grouped.get(int(row["id"]), [])) for row in rows]}


def get_wave(wave_id: int) -> dict | None:
    conn = db.get_conn()
    row = conn.execute("SELECT * FROM waves WHERE id = ?", (wave_id,)).fetchone()
    if row is None:
        return None
    return _public(row)


def _insert_wave(payload: dict, request: dict) -> int:
    conn = db.get_conn()
    cur = conn.execute(
        """
        INSERT INTO waves (wave_no, warehouse_id, request, payload, sent_at, ack, status, message)
        VALUES (?, ?, ?, ?, ?, NULL, 'sending', '')
        """,
        (
            payload["waveNo"],
            payload["warehouseId"],
            json.dumps(request, ensure_ascii=False),
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            utc_now(),
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def _update_wave(wave_id: int, status: str, message: str, ack: dict | None) -> None:
    conn = db.get_conn()
    conn.execute(
        "UPDATE waves SET status = ?, message = ?, ack = ? WHERE id = ?",
        (status, message, json.dumps(ack, ensure_ascii=False) if ack is not None else None, wave_id),
    )
    conn.commit()


def _apply_ack(ack: dict) -> tuple[str, str]:
    try:
        result = int(ack.get("result"))
    except (TypeError, ValueError):
        result = 0
    if result == 1:
        return "accepted", ""
    return "rejected", str(ack.get("message") or "ASM rejected the wave")


def attach_progress(topic: str, data: dict) -> None:
    if not topic.startswith("ASM/wms/"):
        return
    wave_nos, order_nos = collect_ids(data)
    if not wave_nos and not order_nos:
        return
    conn = db.get_conn()
    if wave_nos:
        marks = ",".join("?" for _ in wave_nos)
        rows = conn.execute(
            f"SELECT id, payload FROM waves WHERE wave_no IN ({marks})",
            tuple(wave_nos),
        ).fetchall()
    else:
        rows = conn.execute("SELECT id, payload FROM waves ORDER BY id DESC").fetchall()
        chosen = None
        for row in rows:
            payload = _loads(row["payload"]) or {}
            orders = {str(order.get("orderNo")) for order in payload.get("orders") or []}
            if orders & order_nos:
                chosen = row
                break
        rows = [chosen] if chosen is not None else []
    raw = json.dumps(data, ensure_ascii=False)
    for row in rows:
        payload = _loads(row["payload"]) or {}
        orders = {str(order.get("orderNo")) for order in payload.get("orders") or []}
        if order_nos and wave_nos and not (orders & order_nos):
            continue
        conn.execute(
            "INSERT INTO wave_events (wave_id, received_at, topic, payload) VALUES (?, ?, ?, ?)",
            (row["id"], utc_now(), topic, raw),
        )
    conn.commit()


class Sender:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._client = None
        self._started = False
        self._disabled = False
        self._stop = threading.Event()
        self.ack_subscribed = False
        self.progress_subscribed = False
        self.warning: str | None = "Wave sender not listening: not started"
        self._ack_event = threading.Event()
        self._waiters: dict[str, tuple[threading.Event, dict]] = {}
        self._applied: tuple | None = None
        self._ack_mid: int | None = None
        self._progress_mid: int | None = None
        self.published: list[dict] = []

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        if os.environ.get("WAVES_DISABLE") == "1":
            self._disabled = True
            self.ack_subscribed = True
            self.warning = None
            return
        self._connect()

    def stop(self) -> None:
        self._stop.set()
        self._disconnect()

    def reconfigure(self) -> None:
        if self._disabled or not self._started:
            return
        settings = db.get_settings()
        key = (
            str(settings.get("mqtt_host") or ""),
            int(settings.get("mqtt_port") or 0),
            str(settings.get("mqtt_username") or ""),
            str(settings.get("mqtt_password") or ""),
        )
        if key == self._applied and self._client is not None:
            return
        self._applied = key
        self._disconnect()
        self._connect()

    def status(self) -> dict:
        settings = db.get_settings()
        listening = self.ack_subscribed and not self._disabled and self._client is not None
        warning = None if listening else self.warning
        if self._disabled:
            warning = None
        return {
            "listening": listening,
            "client_id": client_id(),
            "broker": f"{settings['mqtt_host']}:{int(settings['mqtt_port'])}",
            "warning": warning,
            "warehouse_id": str(settings.get("wave_warehouse_id") or "WH01"),
        }

    def publish_and_wait(self, payload: dict, timeout: float) -> dict | None:
        if not self._disabled:
            self._ensure_ack()
        if not self.ack_subscribed:
            raise WaveError(self.warning or "MQTT wave sender not listening: ack subscription is not active")
        wave_no = str(payload["waveNo"])
        event = threading.Event()
        bucket: dict = {"ack": None}
        with self._lock:
            self._waiters[wave_no] = (event, bucket)
        try:
            self._publish_wave(payload)
            event.wait(timeout)
            return bucket["ack"]
        finally:
            with self._lock:
                self._waiters.pop(wave_no, None)

    def deliver(self, topic: str, raw: bytes) -> None:
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        if topic == WAVE_ACK or topic.endswith("/wave/download/ack"):
            wave_no = str(data.get("waveNo") or "")
            with self._lock:
                waiter = self._waiters.get(wave_no)
            if waiter is not None:
                waiter[1]["ack"] = data
                waiter[0].set()
            return
        if topic.startswith("ASM/wms/"):
            attach_progress(topic, data)

    def _publish_wave(self, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if self._disabled:
            self.published.append({"topic": WAVE_TOPIC, "qos": 1, "payload": payload})
            return
        client = self._client
        if client is None:
            raise WaveError(self.warning or "MQTT wave sender not listening: not connected")
        client.publish(WAVE_TOPIC, body, qos=1, retain=False)

    def _ensure_ack(self) -> None:
        if self.ack_subscribed:
            return
        if self._client is None:
            self._connect()
        self._ack_event.wait(5)

    def _disconnect(self) -> None:
        client = self._client
        self._client = None
        self.ack_subscribed = False
        self.progress_subscribed = False
        self._ack_event.clear()
        if client is None:
            return
        try:
            client.loop_stop()
            client.disconnect()
        except Exception:
            pass

    def _connect(self) -> None:
        settings = db.get_settings()
        try:
            from paho.mqtt.client import CallbackAPIVersion, Client
        except Exception as exc:  # noqa: BLE001
            self.warning = f"MQTT wave sender not listening: {exc}"
            return
        ident = client_id()
        client = Client(CallbackAPIVersion.VERSION2, client_id=ident, clean_session=True)
        client.will_clear()
        client.reconnect_delay_set(1, 30)
        raw_publish = client.publish

        def only_wave(topic, payload=None, qos=0, retain=False, properties=None):
            if topic != WAVE_TOPIC:
                raise RuntimeError("The wave client only publishes WMS/asm/wave/download")
            return raw_publish(topic, payload, qos, retain, properties)

        client.publish = only_wave  # type: ignore[method-assign]
        username = settings.get("mqtt_username") or ""
        password = settings.get("mqtt_password") or ""
        if username:
            client.username_pw_set(username, password or None)
        client.on_connect = self._on_connect
        client.on_connect_fail = self._on_connect_fail
        client.on_message = self._on_message
        client.on_subscribe = self._on_subscribe
        client.on_disconnect = self._on_disconnect
        self._client = client
        host = settings["mqtt_host"]
        port = int(settings["mqtt_port"])
        try:
            client.connect_async(host, port, keepalive=30)
            client.loop_start()
            self._applied = (str(host), port, str(username), str(password))
            self.warning = f"MQTT wave sender not listening: connecting to {host}:{port}"
        except Exception as exc:  # noqa: BLE001
            self.warning = f"MQTT wave sender not listening: {exc}"

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:  # noqa: ANN001
        value = getattr(reason_code, "value", reason_code)
        try:
            ok = int(value) == 0
        except (TypeError, ValueError):
            ok = False
        if not ok:
            self.ack_subscribed = False
            self.warning = f"MQTT wave sender not listening: broker refused the connection ({reason_code})"
            return
        self.warning = "MQTT wave sender not listening: waiting for the subscription"
        _result, ack_mid = client.subscribe(WAVE_ACK, qos=1)
        self._ack_mid = ack_mid
        _result, progress_mid = client.subscribe(PROGRESS_TOPIC, qos=0)
        self._progress_mid = progress_mid

    def _on_subscribe(self, client, userdata, mid, reason_code_list, properties) -> None:  # noqa: ANN001
        refused = suback_warning(reason_code_list)
        if mid == self._ack_mid:
            if refused:
                self.ack_subscribed = False
                self.warning = refused.replace("MQTT log not listening", "MQTT wave sender not listening", 1)
            else:
                self.ack_subscribed = True
                self.warning = None
            self._ack_event.set()
            return
        if mid == self._progress_mid and not refused:
            self.progress_subscribed = True

    def _on_message(self, client, userdata, message) -> None:  # noqa: ANN001
        topic = message.topic if isinstance(message.topic, str) else message.topic.decode("utf-8")
        raw = message.payload if isinstance(message.payload, (bytes, bytearray)) else bytes(message.payload)
        self.deliver(str(topic), bytes(raw))

    def _on_connect_fail(self, client, userdata) -> None:  # noqa: ANN001
        self.ack_subscribed = False
        self._ack_event.clear()
        settings = db.get_settings()
        self.warning = f"MQTT wave sender not listening: connection to {settings['mqtt_host']}:{int(settings['mqtt_port'])} failed"

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:  # noqa: ANN001
        self.ack_subscribed = False
        self.progress_subscribed = False
        self._ack_event.clear()
        if self._disabled:
            return
        value = getattr(reason_code, "value", reason_code)
        try:
            normal = int(value) == 0
        except (TypeError, ValueError):
            normal = False
        if not normal:
            self.warning = f"MQTT wave sender not listening: disconnected ({reason_code})"


sender = Sender()


def remember_warehouse(warehouse_id: str) -> None:
    db.update_settings({"wave_warehouse_id": warehouse_id})


def preview(body: dict) -> dict:
    payload, _request = build_payload(body)
    return {"payload": payload}


def send(body: dict) -> dict:
    payload, request = build_payload(body)
    remember_warehouse(payload["warehouseId"])
    wave_id = _insert_wave(payload, request)
    try:
        ack = sender.publish_and_wait(payload, ack_timeout())
    except WaveError as exc:
        _update_wave(wave_id, "failed", str(exc), None)
        found = get_wave(wave_id)
        assert found is not None
        return found
    if ack is None:
        _update_wave(wave_id, "no_reply", NO_REPLY, None)
    else:
        status, message = _apply_ack(ack)
        _update_wave(wave_id, status, message, ack)
    found = get_wave(wave_id)
    assert found is not None
    return found


def copy_wave(wave_id: int) -> dict | None:
    current = get_wave(wave_id)
    if current is None or not current.get("request"):
        return None
    draft = dict(current["request"])
    draft["waveNo"] = new_wave_no()
    orders = [dict(order) for order in draft.get("orders") or []]
    for order, number in zip(orders, new_order_nos(len(orders))):
        order["orderNo"] = number
    draft["orders"] = orders
    return draft
