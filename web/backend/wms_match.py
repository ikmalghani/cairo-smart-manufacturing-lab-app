"""Match the console SKU database against the WMS barcode list captured in the MQTT log.

Reads only the local SQLite database (mqtt_log and skus). Never publishes on MQTT
and never calls the Pi.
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


def build_preview() -> dict:
    source, entries = latest_master()
    by_barcode = {entry["barcode"]: entry for entry in entries}
    descriptions = wave_descriptions()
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
        if not current_desc.strip():
            proposed_desc = descriptions.get(proposed_asm, "") if proposed_asm else ""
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
            }
        )
    not_in_app = [entry for entry in entries if entry["barcode"] not in used]
    return {
        "available": True,
        "detail": None,
        "source": source,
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
