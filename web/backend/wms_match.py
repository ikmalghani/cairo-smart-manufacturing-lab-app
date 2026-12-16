"""Pull from WMS: copy ASM SKU, UOM and description from the WMS into the console SKU database.

Reads the live WMS item list (List + Retrieve) for descriptions, UOM and new codes, and the latest WMS master
in the MQTT log for codes of barcodes already listed. If the WMS cannot be read, falls back to the master only
(plus logged wave descriptions for empty descriptions) and says so. Never publishes on MQTT and never calls the Pi.
"""

from __future__ import annotations

import json

import db

MASTER_TOPIC = "WMS/asm/master/barcode"
WAVE_TOPIC = "WMS/asm/wave/download"
NO_MASTER = "No WMS barcode list in the MQTT log yet"
SCAN_LIMIT = 5000


class NoMasterList(Exception):
    pass


def _text(value) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _parse(row) -> dict | None:
    if row["payload_base64"] or row["truncated"]:
        return None
    try:
        data = json.loads(row["payload_text"])
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _rows_for(topic: str):
    conn = db.get_conn()
    return conn.execute(
        """
        SELECT id, received_at, payload_text, payload_base64, truncated
        FROM mqtt_log WHERE topic = ? ORDER BY id DESC LIMIT ?
        """,
        (topic, SCAN_LIMIT),
    )


def latest_master() -> tuple[dict, list[dict]]:
    for row in _rows_for(MASTER_TOPIC):
        data = _parse(row)
        if data is None or not isinstance(data.get("barcodes"), list):
            continue
        entries: list[dict] = []
        seen: set[str] = set()
        for item in data["barcodes"]:
            if not isinstance(item, dict):
                continue
            barcode = _text(item.get("barcode"))
            if not barcode or barcode in seen:
                continue
            seen.add(barcode)
            entries.append({"asm_sku": _text(item.get("sku")), "barcode": barcode, "uom": _text(item.get("uom"))})
        source = {
            "log_id": int(row["id"]),
            "received_at": row["received_at"],
            "message_id": _text(data.get("id")) or None,
            "count": len(entries),
        }
        return source, entries
    raise NoMasterList(NO_MASTER)


def wave_descriptions() -> dict[str, str]:
    """Newest non-empty skuDescription per ASM SKU from logged WMS wave downloads."""
    found: dict[str, str] = {}
    for row in _rows_for(WAVE_TOPIC):
        data = _parse(row)
        if data is None or not isinstance(data.get("orders"), list):
            continue
        for order in data["orders"]:
            if not isinstance(order, dict) or not isinstance(order.get("items"), list):
                continue
            for item in order["items"]:
                if not isinstance(item, dict):
                    continue
                sku = _text(item.get("sku"))
                description = _text(item.get("skuDescription"))
                if sku and description and sku not in found:
                    found[sku] = description
    return found


def _live_entries() -> tuple[list[dict] | None, str | None]:
    import wms_sync

    try:
        data = wms_sync.fetch_barcodes(db.get_settings())
    except wms_sync.SyncError as exc:
        return None, exc.message
    except Exception as exc:  # noqa: BLE001
        return None, f"The WMS could not be read ({type(exc).__name__})"
    entries = [dict(e) for e in data["entries"]]
    latest, old = wms_sync._latest_master_full()
    wms_sync.assign_codes(entries, latest, old)
    return entries, None


def build_preview() -> dict:
    try:
        source, master = latest_master()
    except NoMasterList:
        source, master = None, []
    master_by = {entry["barcode"]: entry for entry in master}
    live, reason = _live_entries()
    if live is None and source is None:
        raise NoMasterList(NO_MASTER + ", and the WMS could not be read" + (f" ({reason})" if reason else ""))
    descriptions = wave_descriptions() if live is None else {}
    by_barcode: dict[str, dict] = {}
    if live is not None:
        for entry in live:
            code = master_by.get(entry["barcode"], {}).get("asm_sku") or entry.get("sku") or ""
            by_barcode[entry["barcode"]] = {
                "asm_sku": code,
                "uom": entry.get("uom") or "",
                "description": entry.get("description") or "",
                "description_field": entry.get("description_field") or "",
            }
        for barcode, entry in master_by.items():
            by_barcode.setdefault(barcode, {"asm_sku": entry["asm_sku"], "uom": entry["uom"], "description": "", "description_field": ""})
    else:
        for barcode, entry in master_by.items():
            by_barcode[barcode] = {"asm_sku": entry["asm_sku"], "uom": entry["uom"], "description": "", "description_field": ""}
    conn = db.get_conn()
    app_rows = [dict(row) for row in conn.execute("SELECT * FROM skus ORDER BY sku")]
    matched: list[dict] = []
    unmatched_app: list[dict] = []
    used: set[str] = set()
    for row in app_rows:
        barcode = _text(row["barcode"])
        entry = by_barcode.get(barcode) if barcode else None
        if entry is None:
            unmatched_app.append(
                {"id": row["id"], "sku": row["sku"], "name": row["name"], "barcode": row["barcode"], "asm_sku": row["asm_sku"] or ""}
            )
            continue
        used.add(barcode)
        current_asm = row["asm_sku"] or ""
        current_uom = row["uom"] or ""
        current_desc = row["asm_description"] or ""
        proposed_asm = entry["asm_sku"] or current_asm
        proposed_uom = entry["uom"] or current_uom
        proposed_desc = current_desc
        desc_field = entry["description_field"]
        if live is not None:
            if entry["description"]:
                proposed_desc = entry["description"]
        elif not current_desc.strip():
            proposed_desc = descriptions.get(proposed_asm, "") if proposed_asm else ""
            desc_field = "logged WMS wave" if proposed_desc else ""
        changes = {
            "asm_sku": proposed_asm != current_asm,
            "uom": proposed_uom != current_uom,
            "asm_description": proposed_desc != current_desc,
        }
        matched.append(
            {
                "id": row["id"],
                "sku": row["sku"],
                "name": row["name"],
                "barcode": row["barcode"],
                "current": {"asm_sku": current_asm, "uom": current_uom, "asm_description": current_desc},
                "proposed": {"asm_sku": proposed_asm, "uom": proposed_uom, "asm_description": proposed_desc},
                "changes": changes,
                "changed": any(changes.values()),
                "description_field": desc_field,
            }
        )
    not_in_app = [{"asm_sku": e["asm_sku"], "barcode": b, "uom": e["uom"]} for b, e in by_barcode.items() if b not in used]
    note = None
    if live is None:
        note = "The WMS could not be read" + (f" ({reason})" if reason else "") + ". Only the latest WMS master in the MQTT log was used, so descriptions come only from logged WMS waves and only fill empty ones."
    return {
        "available": True,
        "detail": None,
        "source": source,
        "live_wms": live is not None,
        "note": note,
        "matched": matched,
        "not_in_app": not_in_app,
        "unmatched_app": unmatched_app,
        "change_count": sum(1 for item in matched if item["changed"]),
    }


def unavailable(message: str) -> dict:
    return {
        "available": False,
        "detail": message,
        "source": None,
        "live_wms": False,
        "note": None,
        "matched": [],
        "not_in_app": [],
        "unmatched_app": [],
        "change_count": 0,
    }


def apply() -> dict:
    plan = build_preview()
    conn = db.get_conn()
    applied = 0
    ts = db.now_iso()
    for item in plan["matched"]:
        if not item["changed"]:
            continue
        proposed = item["proposed"]
        cur = conn.execute(
            """
            UPDATE skus SET asm_sku = ?, uom = ?, asm_description = ?, updated_at = ?
            WHERE id = ?
            """,
            (proposed["asm_sku"], proposed["uom"], proposed["asm_description"], ts, item["id"]),
        )
        applied += max(cur.rowcount, 0)
    conn.commit()
    result = build_preview()
    result["applied"] = applied
    return result
