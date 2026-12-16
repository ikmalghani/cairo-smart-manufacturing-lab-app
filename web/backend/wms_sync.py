"""Force the WMS-to-ASM master barcode sync now ("Sync now").

Reads the barcode list from the WMS web API, compares it with the latest WMS master message in the MQTT log, and,
ONLY when the user confirms the Sync now dialog, publishes one full sync on WMS/asm/master/barcode.
This is the second approved exception to the rule that the console does not publish (the first is Waves).
Nothing here publishes unless publish_sync() is called by POST /api/wms/sync-now.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid

import db
import wms_client
import wms_match

log = logging.getLogger("uvicorn.error")

MASTER_TOPIC = "WMS/asm/master/barcode"
ACK_TOPIC = "WMS/asm/master/barcode/ack"
QOS = 1  # the lab tutorial (TUTORIAL-asm/wms.py) publishes the master sync at QoS 1
RETAIN = False
ACK_TIMEOUT = 10.0
LIST_PATH = "/Services/Material/MasterRecord/List"
RETRIEVE_PATH = "/Services/Material/MasterRecord/Retrieve"


class SyncError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _text(value) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _get(row: dict, *names):
    for name in names:
        if name in row and row[name] is not None:
            return row[name]
    lowered = {str(k).lower(): v for k, v in row.items()}
    for name in names:
        if lowered.get(name.lower()) is not None:
            return lowered[name.lower()]
    return None


def _children(row: dict) -> list | None:
    value = _get(row, "MaterialSku", "MaterialSkus")
    return value if isinstance(value, list) else None


def _entries_from_materials(materials: list) -> tuple[list[dict], int]:
    """One entry per SKU barcode. Returns the entries and how many materials had no SKU rows."""
    entries: list[dict] = []
    seen: set[str] = set()
    without_children = 0
    for material in materials:
        if not isinstance(material, dict):
            continue
        skus = _children(material)
        if skus is None:
            without_children += 1
            continue
        for sku in skus:
            if not isinstance(sku, dict):
                continue
            code = _text(_get(sku, "Sku"))
            uom = _text(_get(sku, "UomCode")) or "EA"
            qty = _get(sku, "QtyPerUom")
            try:
                qty = int(qty) if qty is not None and float(qty).is_integer() else (float(qty) if qty is not None else 1)
            except (TypeError, ValueError):
                qty = 1
            barcodes = _get(sku, "MaterialBarcode", "MaterialBarcodes")
            if not isinstance(barcodes, list):
                continue
            for item in barcodes:
                barcode = _text(_get(item, "Barcode")) if isinstance(item, dict) else _text(item)
                if not barcode or barcode in seen:
                    continue
                seen.add(barcode)
                entries.append({"sku": code, "uom": uom, "barcode": barcode, "qtyPerUom": qty})
    return entries, without_children


def fetch_barcodes(settings: dict) -> dict:
    """Read every material barcode from the WMS. Raises SyncError when the WMS cannot be read."""
    session = wms_client.session_for(settings)
    materials: list = []
    try:
        include: dict = {"IncludeColumns": ["MaterialSku", "MaterialBarcode"]}
        for take in (0, 100000):
            try:
                data = session.call(LIST_PATH, {"Take": take, **include})
            except wms_client.WmsError:
                if not include:
                    raise
                include = {}
                data = session.call(LIST_PATH, {"Take": take})
            rows = data.get("Entities")
            if isinstance(rows, list) and rows:
                materials = rows
                break
        if not materials:
            raise SyncError(502, "The WMS material list is empty, so nothing was read")
        entries, missing = _entries_from_materials(materials)
        source = "List"
        if missing:
            # The List response left out the child SKU and barcode rows. Read each material on its own.
            source = "Retrieve"
            entries = []
            detailed: list = []
            for material in materials:
                if not isinstance(material, dict):
                    continue
                entity_id = _get(material, "EntityId", "Id", "ID", "MaterialId")
                if entity_id is None:
                    raise SyncError(502, "The WMS material list has no ids, so its barcodes cannot be read")
                answer = session.call(RETRIEVE_PATH, {"EntityId": entity_id})
                entity = answer.get("Entity")
                detailed.append(entity if isinstance(entity, dict) else answer)
            entries, still_missing = _entries_from_materials(detailed)
            if still_missing == len(detailed):
                raise SyncError(502, "The WMS did not return the SKU and barcode rows of its materials")
    except wms_client.WmsError as exc:
        raise SyncError(exc.status if exc.status in (400, 401, 503) else 502, exc.message) from exc
    return {"entries": entries, "materials": len(materials), "source": source}


def _latest_master_full() -> tuple[dict | None, list[dict]]:
    """The newest logged WMS master message with its full entries (including qtyPerUom), or (None, [])."""
    conn = db.get_conn()
    rows = conn.execute(
        "SELECT id, received_at, payload_text, payload_base64, truncated FROM mqtt_log WHERE topic = ? ORDER BY id DESC LIMIT 5000",
        (MASTER_TOPIC,),
    )
    for row in rows:
        if row["payload_base64"] or row["truncated"]:
            continue
        try:
            data = json.loads(row["payload_text"])
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if not isinstance(data, dict) or not isinstance(data.get("barcodes"), list):
            continue
        entries = []
        for item in data["barcodes"]:
            if isinstance(item, dict) and _text(item.get("barcode")):
                entries.append(
                    {
                        "sku": _text(item.get("sku")),
                        "uom": _text(item.get("uom")),
                        "barcode": _text(item.get("barcode")),
                        "qtyPerUom": item.get("qtyPerUom", 1),
                    }
                )
        raw_id = data.get("id")
        try:
            message_id = int(raw_id)
        except (TypeError, ValueError):
            message_id = None
        return {"received_at": row["received_at"], "id": message_id, "count": len(entries)}, entries
    return None, []


def next_id(latest: dict | None) -> tuple[int, str]:
    """Assumption: the latest WMS master id + 1 when known, otherwise the epoch time in milliseconds."""
    if latest and isinstance(latest.get("id"), int):
        return latest["id"] + 1, "latest WMS master id + 1"
    return int(time.time() * 1000), "epoch milliseconds"


def _same(a, b) -> bool:
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return _text(a) == _text(b)


def build_plan() -> dict:
    settings = db.get_settings()
    fetched = fetch_barcodes(settings)
    entries = fetched["entries"]
    latest, old = _latest_master_full()
    old_by = {e["barcode"]: e for e in old}
    new_by = {e["barcode"]: e for e in entries}
    added = [e for e in entries if e["barcode"] not in old_by]
    removed = [e for e in old if e["barcode"] not in new_by]
    changed = []
    unchanged = 0
    for e in entries:
        before = old_by.get(e["barcode"])
        if before is None:
            continue
        if before["sku"] != e["sku"] or before["uom"] != e["uom"] or not _same(before["qtyPerUom"], e["qtyPerUom"]):
            changed.append({"barcode": e["barcode"], "before": before, "after": e})
        else:
            unchanged += 1
    sync_id, id_source = next_id(latest)
    payload = {"id": sync_id, "syncType": "full", "barcodes": entries}
    blockers = []
    if not entries:
        blockers.append("The WMS returned no barcodes, so nothing will be sent")
    return {
        "payload": payload,
        "id_source": id_source,
        "source": fetched["source"],
        "materials": fetched["materials"],
        "latest": latest,
        "counts": {
            "wms": len(entries),
            "latest": len(old) if latest else None,
            "added": len(added),
            "removed": len(removed),
            "changed": len(changed),
            "unchanged": unchanged,
        },
        "added": added,
        "removed": removed,
        "changed": changed,
        "needs_removal_confirm": bool(removed),
        "blocked": blockers[0] if blockers else None,
        "warning": "This replaces the ASM's barcode list with what the WMS has now.",
        "topic": MASTER_TOPIC,
        "qos": QOS,
        "retain": RETAIN,
        "history": history(),
    }


def ensure_table() -> None:
    conn = db.get_conn()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS wms_forced_syncs (
            id INTEGER PRIMARY KEY,
            sent_at TEXT NOT NULL,
            sync_id INTEGER,
            barcode_count INTEGER NOT NULL,
            added INTEGER NOT NULL,
            removed INTEGER NOT NULL,
            changed INTEGER NOT NULL,
            result TEXT NOT NULL,
            message TEXT NOT NULL DEFAULT '',
            ack TEXT
        )
        """
    )
    conn.commit()


def history(limit: int = 10) -> list[dict]:
    ensure_table()
    rows = db.get_conn().execute("SELECT * FROM wms_forced_syncs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["ack"] = json.loads(item["ack"]) if item["ack"] else None
        out.append(item)
    return out


def _save(plan: dict, result: str, message: str, ack: dict | None) -> None:
    ensure_table()
    counts = plan["counts"]
    conn = db.get_conn()
    conn.execute(
        """
        INSERT INTO wms_forced_syncs (sent_at, sync_id, barcode_count, added, removed, changed, result, message, ack)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            db.now_iso(),
            plan["payload"]["id"],
            counts["wms"],
            counts["added"],
            counts["removed"],
            counts["changed"],
            result,
            message,
            json.dumps(ack) if ack is not None else None,
        ),
    )
    conn.commit()


def publish_sync(payload: dict, timeout: float = ACK_TIMEOUT) -> dict:
    """Publish one full master sync and wait for the ASM ack. Returns {result, message, ack}.

    Uses its own MQTT connection with a unique client id, subscribes to the ack topic before publishing,
    publishes at QoS 1 without retain, and disconnects afterwards.
    """
    from paho.mqtt.client import CallbackAPIVersion, Client

    settings = db.get_settings()
    ident = "utm-console-sync-" + uuid.uuid4().hex[:10]
    client = Client(CallbackAPIVersion.VERSION2, client_id=ident, clean_session=True)
    client.will_clear()
    username = settings.get("mqtt_username") or ""
    if username:
        client.username_pw_set(username, settings.get("mqtt_password") or None)
    connected = threading.Event()
    subscribed = threading.Event()
    acked = threading.Event()
    state: dict = {"ack": None, "refused": None}
    want_id = str(payload["id"])

    def on_connect(c, _u, _f, reason_code, _p=None):
        value = getattr(reason_code, "value", reason_code)
        if int(value) != 0:
            state["refused"] = str(reason_code)
            connected.set()
            return
        connected.set()
        c.subscribe(ACK_TOPIC, qos=1)

    def on_subscribe(_c, _u, _mid, _codes, _p=None):
        subscribed.set()

    def on_message(_c, _u, message):
        try:
            data = json.loads(message.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if isinstance(data, dict) and (data.get("id") is None or str(data.get("id")) == want_id):
            state["ack"] = data
            acked.set()

    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    host = settings["mqtt_host"]
    port = int(settings["mqtt_port"])
    try:
        client.connect(host, port, keepalive=30)
    except Exception as exc:  # noqa: BLE001
        raise SyncError(503, f"Could not connect to the MQTT broker at {host}:{port} ({type(exc).__name__}). Nothing was sent.") from exc
    client.loop_start()
    try:
        if not connected.wait(5) or state["refused"]:
            raise SyncError(503, f"The MQTT broker at {host}:{port} did not accept the connection. Nothing was sent.")
        subscribed.wait(5)
        if not subscribed.is_set():
            raise SyncError(503, "The MQTT broker did not confirm the ack subscription. Nothing was sent.")
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        info = client.publish(MASTER_TOPIC, body, qos=QOS, retain=RETAIN)
        info.wait_for_publish(5)
        acked.wait(timeout)
    finally:
        client.loop_stop()
        client.disconnect()
    ack = state["ack"]
    if ack is None:
        return {"result": "no_reply", "message": f"Sent, but no ack from the ASM within {int(timeout)} s", "ack": None}
    if ack.get("result") in (1, "1", True):
        return {"result": "accepted", "message": "The ASM accepted the sync", "ack": ack}
    return {"result": "rejected", "message": "The ASM rejected the sync" + (f": {ack.get('message')}" if ack.get("message") else ""), "ack": ack}


def send(confirm_removals: bool) -> dict:
    plan = build_plan()
    if plan["blocked"]:
        raise SyncError(409, plan["blocked"])
    if plan["needs_removal_confirm"] and not confirm_removals:
        n = plan["counts"]["removed"]
        raise SyncError(409, f"{n} barcode{'s' if n != 1 else ''} would be removed from the ASM. Tick the removal confirmation to send.")
    outcome = publish_sync(plan["payload"])
    _save(plan, outcome["result"], outcome["message"], outcome["ack"])
    return {"ok": outcome["result"] == "accepted", **outcome, "payload": plan["payload"], "counts": plan["counts"], "history": history()}
