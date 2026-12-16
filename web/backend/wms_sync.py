"""Force the WMS-to-ASM master barcode sync now ("Push to ASM").

Reads the barcode list from the WMS web API, compares it with the latest WMS master message in the MQTT log, and,
ONLY when the user confirms the Push to ASM dialog, publishes one full sync on WMS/asm/master/barcode.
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


def _int(value) -> int | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


CODE_FACTOR = 10010


def assign_codes(entries: list[dict], latest: dict | None, old: list[dict]) -> dict:
    """Give every entry its numeric ASM sku code.

    A barcode already in the latest WMS master keeps that master's code. A new barcode gets a code worked out from
    the WMS id only when one id rule (material EntityId or MaterialSku Id, times 10010) reproduces every known code.
    Otherwise the code stays unknown.
    """
    old_by = {e["barcode"]: e for e in old}
    for e in entries:
        before = old_by.get(e["barcode"])
        e["code_source"] = "unknown"
        e["code_note"] = ""
        if before is not None:
            e["sku"] = before["sku"]
            e["code_source"] = "master"
            if e["uom_missing"] and before["uom"]:
                e["uom"] = before["uom"]
            if e["qty_missing"] and before.get("qtyPerUom") is not None:
                e["qtyPerUom"] = before["qtyPerUom"]

    known = [e for e in entries if e["barcode"] in old_by]
    rules = {}
    for rule, key in (("material", "material_id"), ("sku", "sku_id")):
        checked = 0
        ok = True
        for e in known:
            ident = e[key]
            if ident is None:
                ok = False
                break
            checked += 1
            if str(ident * CODE_FACTOR) != old_by[e["barcode"]]["sku"]:
                ok = False
                break
        rules[rule] = {"matches": bool(ok and checked > 0 and latest is not None), "checked": checked}

    matching = [rule for rule in ("material", "sku") if rules[rule]["matches"]]
    new_entries = [e for e in entries if e["barcode"] not in old_by]
    chosen = None
    if len(matching) == 1:
        chosen = matching[0]
    elif len(matching) == 2:
        # Both rules fit the known codes. Use them only if they agree on every new barcode too.
        key_a, key_b = "material_id", "sku_id"
        if all(e[key_a] is not None and e[key_a] == e[key_b] for e in new_entries):
            chosen = "material"
        elif not new_entries:
            chosen = "material"

    label = {"material": "material id", "sku": "MaterialSku id"}
    for e in new_entries:
        if chosen is None:
            continue
        ident = e["material_id" if chosen == "material" else "sku_id"]
        if ident is None:
            continue
        e["sku"] = str(ident * CODE_FACTOR)
        e["code_source"] = "derived"
        e["code_note"] = f"new code (worked out from WMS {label[chosen]} {ident})"

    if latest is None:
        rule_text = "No WMS barcode list is in the MQTT log, so the code rule cannot be checked."
    elif not known:
        rule_text = "No barcode is in both the WMS and the latest WMS sync, so the code rule cannot be checked."
    elif chosen is None and len(matching) == 2:
        rule_text = "Both id rules fit the known codes but give different codes for the new barcodes, so new codes are not guessed."
    elif chosen is None:
        rule_text = (
            "Neither id rule (material id or MaterialSku id, times 10010) reproduces the known codes "
            f"(checked against {len(known)} known codes), so new codes are not guessed."
        )
    else:
        rule_text = (
            f"Code rule confirmed: ASM code = WMS {label[chosen]} x 10010, "
            f"checked against {rules[chosen]['checked']} known code{'s' if rules[chosen]['checked'] != 1 else ''}."
        )
    return {"rule": chosen, "rules": rules, "text": rule_text, "known": len(known)}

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
            # The WMS "Sku" field is a name, not the numeric ASM code, so it is kept only for display.
            name = _text(_get(sku, "Sku"))
            # The description is the SKU's own Description, else the material's MaterialDescription. Never the Sku name.
            sku_description = _text(_get(sku, "Description"))
            material_description = _text(_get(material, "MaterialDescription"))
            description = sku_description or material_description
            description_field = "WMS SKU description" if sku_description else ("WMS material description" if material_description else "")
            material_id = _int(_get(material, "EntityId", "Id", "ID", "MaterialId"))
            sku_id = _int(_get(sku, "Id", "ID", "MaterialSkuId", "EntityId"))
            uom_raw = _text(_get(sku, "UomCode"))
            uom = uom_raw or "EA"
            qty_raw = _get(sku, "QtyPerUom")
            qty = qty_raw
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
                entries.append(
                    {
                        "sku": "",
                        "name": name,
                        "description": description,
                        "description_field": description_field,
                        "raw_fields": {
                            "Sku": name,
                            "Description": sku_description,
                            "MaterialDescription": material_description,
                            "MaterialNumber": _text(_get(material, "MaterialNumber")),
                        },
                        "uom": uom,
                        "barcode": barcode,
                        "qtyPerUom": qty,
                        "material_id": material_id,
                        "sku_id": sku_id,
                        "uom_missing": not uom_raw,
                        "qty_missing": qty_raw is None,
                    }
                )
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
        # Always read each material with Retrieve. The List answer can leave out the child rows, and its child rows
        # may carry older or shorter text than the material's own record. If a Retrieve fails, the List row is kept.
        source = "Retrieve"
        detailed: list = []
        retrieve_failed = 0
        for material in materials:
            if not isinstance(material, dict):
                continue
            entity_id = _get(material, "EntityId", "Id", "ID", "MaterialId")
            entity = None
            if entity_id is not None:
                try:
                    answer = session.call(RETRIEVE_PATH, {"EntityId": entity_id})
                    entity = answer.get("Entity")
                    entity = dict(entity) if isinstance(entity, dict) else dict(answer)
                except wms_client.WmsError:
                    entity = None
            if entity is None or _children(entity) is None:
                retrieve_failed += 1
                entity = dict(material)
            if entity_id is not None and _get(entity, "EntityId", "Id", "ID", "MaterialId") is None:
                entity["EntityId"] = entity_id
            if not _text(_get(entity, "MaterialDescription")):
                listed = _text(_get(material, "MaterialDescription"))
                if listed:
                    entity["MaterialDescription"] = listed
            detailed.append(entity)
        if retrieve_failed:
            source = "List" if retrieve_failed == len(detailed) else "Retrieve (some from List)"
        entries, still_missing = _entries_from_materials(detailed)
        if detailed and still_missing == len(detailed):
            raise SyncError(502, "The WMS did not return the SKU and barcode rows of its materials")
        if log.isEnabledFor(logging.DEBUG):
            for e in entries:
                log.debug("WMS fields for barcode %s (material #%s, %s): %s", e["barcode"], e["material_id"], source, e.get("raw_fields"))
    except wms_client.WmsError as exc:
        raise SyncError(exc.status if exc.status in (400, 401, 503) else 502, exc.message) from exc
    listed = []
    for material in detailed:
        listed.append(
            {
                "material_id": _int(_get(material, "EntityId", "Id", "ID", "MaterialId")),
                "material_number": _text(_get(material, "MaterialNumber")),
                "skus": [
                    {
                        "barcodes": [
                            _text(_get(b, "Barcode")) if isinstance(b, dict) else _text(b)
                            for b in (_get(sku, "MaterialBarcode", "MaterialBarcodes") or [])
                        ]
                        if isinstance(_get(sku, "MaterialBarcode", "MaterialBarcodes"), list)
                        else None,
                    }
                    for sku in (_children(material) or [])
                    if isinstance(sku, dict)
                ],
            }
        )
    return {"entries": entries, "materials": len(materials), "source": source, "material_list": listed}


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


def _public(e: dict) -> dict:
    return {
        "sku": e["sku"],
        "uom": e["uom"],
        "barcode": e["barcode"],
        "qtyPerUom": e["qtyPerUom"],
        "name": e.get("name", ""),
        "code_source": e.get("code_source", ""),
        "code_note": e.get("code_note", ""),
    }


def build_plan() -> dict:
    settings = db.get_settings()
    fetched = fetch_barcodes(settings)
    entries = fetched["entries"]
    latest, old = _latest_master_full()
    codes = assign_codes(entries, latest, old)
    old_by = {e["barcode"]: e for e in old}
    new_by = {e["barcode"]: e for e in entries}
    added = [_public(e) for e in entries if e["barcode"] not in old_by]
    removed = [dict(e) for e in old if e["barcode"] not in new_by]
    changed = []
    code_changes = []
    unchanged = 0
    for e in entries:
        before = old_by.get(e["barcode"])
        if before is None:
            continue
        differs = before["sku"] != e["sku"] or before["uom"] != e["uom"] or not _same(before["qtyPerUom"], e["qtyPerUom"])
        if differs:
            item = {"barcode": e["barcode"], "before": before, "after": _public(e)}
            changed.append(item)
            if before["sku"] != e["sku"]:
                code_changes.append(item)
        else:
            unchanged += 1
    sync_id, id_source = next_id(latest)
    unknown = [e for e in entries if not e["sku"] or not str(e["sku"]).isdigit()]
    payload = {
        "id": sync_id,
        "syncType": "full",
        "barcodes": [{"sku": e["sku"], "uom": e["uom"], "barcode": e["barcode"], "qtyPerUom": e["qtyPerUom"]} for e in entries],
    }
    blockers = []
    if not entries:
        blockers.append("The WMS returned no barcodes, so nothing will be sent")
    elif unknown:
        names = ", ".join((e["barcode"] + (f" ({e['name']})" if e.get("name") else "")) for e in unknown[:5])
        more = f" and {len(unknown) - 5} more" if len(unknown) > 5 else ""
        blockers.append(
            f"The ASM code is unknown for {len(unknown)} barcode{'s' if len(unknown) != 1 else ''}: {names}{more}. "
            + codes["text"]
            + " Nothing will be sent, because a name must never be used as the ASM code."
        )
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
        "code_changes": code_changes,
        "unknown_codes": [{"barcode": e["barcode"], "name": e.get("name", "")} for e in unknown],
        "code_rule": codes,
        "needs_removal_confirm": bool(removed),
        "needs_code_change_confirm": bool(code_changes),
        "blocked": blockers[0] if blockers else None,
        "warning": "This replaces the ASM's barcode list with what the WMS has now.",
        "topic": MASTER_TOPIC,
        "qos": QOS,
        "retain": RETAIN,
        "history": history(),
    }


def suggest_asm_code(barcode: str, entries: list[dict] | None) -> dict:
    """Suggest the ASM SKU code for a barcode.

    Returns {asm_sku, source, hint, rule_confirmed}. source is master, wms, not_in_wms, unknown or no_barcode.
    entries is the live WMS item list from fetch_barcodes, or None when the WMS could not be read.
    Reuses assign_codes, so the id rule is the one confirmed against the latest master.
    """
    barcode = (barcode or "").strip()
    if not barcode:
        return {"asm_sku": "", "source": "no_barcode", "hint": "", "rule_confirmed": False}
    latest, old = _latest_master_full()
    for item in old:
        if item["barcode"] == barcode and item["sku"]:
            return {
                "asm_sku": item["sku"],
                "source": "master",
                "hint": "From the latest WMS sync in the MQTT log.",
                "rule_confirmed": True,
            }
    if entries is None:
        return {
            "asm_sku": "",
            "source": "unknown",
            "hint": "The WMS could not be checked, so the ASM SKU was not filled in.",
            "rule_confirmed": False,
        }
    if not any(e["barcode"] == barcode for e in entries):
        return {"asm_sku": "", "source": "not_in_wms", "hint": "Filled in after Create in WMS", "rule_confirmed": False}
    work = [dict(e) for e in entries]
    codes = assign_codes(work, latest, old)
    found = next(e for e in work if e["barcode"] == barcode)
    if found.get("code_source") == "derived" and found["sku"]:
        return {
            "asm_sku": found["sku"],
            "source": "wms",
            "hint": "Worked out from the WMS id: " + found["code_note"].replace("new code (", "").rstrip(")") + ".",
            "rule_confirmed": True,
        }
    return {
        "asm_sku": "",
        "source": "unknown",
        "hint": "In the WMS, but the ASM code could not be worked out. " + codes["text"],
        "rule_confirmed": False,
    }


def code_after_create(barcode: str, entity_id: int, entries: list[dict] | None) -> str:
    """ASM code for a product just created in the WMS.

    The master code if the latest master already lists the barcode. Otherwise EntityId x 10010, but only when the
    material id rule is confirmed against the latest master (checked with assign_codes). Empty when unknown.
    """
    latest, old = _latest_master_full()
    for item in old:
        if item["barcode"] == barcode and item["sku"]:
            return item["sku"]
    if entries is None or latest is None:
        return ""
    work = [dict(e) for e in entries]
    # Make sure the new material is present so the rule is judged with it.
    if not any(e["barcode"] == barcode for e in work):
        work.append(
            {
                "sku": "",
                "name": "",
                "uom": "EA",
                "barcode": barcode,
                "qtyPerUom": 1,
                "material_id": entity_id,
                "sku_id": None,
                "uom_missing": True,
                "qty_missing": True,
            }
        )
    codes = assign_codes(work, latest, old)
    if codes["rule"] != "material":
        return ""
    return str(int(entity_id) * CODE_FACTOR)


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


def send(confirm_removals: bool, confirm_code_changes: bool = False) -> dict:
    plan = build_plan()
    if plan["blocked"]:
        raise SyncError(409, plan["blocked"])
    if plan["needs_code_change_confirm"] and not confirm_code_changes:
        n = len(plan["code_changes"])
        raise SyncError(409, f"{n} existing ASM code{'s' if n != 1 else ''} would change. Tick the code change confirmation to send.")
    if plan["needs_removal_confirm"] and not confirm_removals:
        n = plan["counts"]["removed"]
        raise SyncError(409, f"{n} barcode{'s' if n != 1 else ''} would be removed from the ASM. Tick the removal confirmation to send.")
    outcome = publish_sync(plan["payload"])
    _save(plan, outcome["result"], outcome["message"], outcome["ack"])
    return {"ok": outcome["result"] == "accepted", **outcome, "payload": plan["payload"], "counts": plan["counts"], "history": history()}
