"""Stable fingerprint of the config pushed to the Pi.

The same rules live in pi-agent/app/configsync.py. Hashes cover the password
so a password change is visible as a broker change, but callers must not put
the password itself in an API response.
"""

from __future__ import annotations

import hashlib
import json

SECTION_FIELDS = {
    "broker": ("mqtt_host", "mqtt_port", "mqtt_username", "mqtt_password"),
    "topics": ("topic_identify", "topic_ack", "topic_master", "topic_control", "topic_status"),
    "identify_delay": ("identify_delay",),
    "inference": (
        "trainserver_url",
        "inference_mode",
        "inference_url",
        "inference_model",
        "inference_model_name",
        "inference_conf",
        "inference_timeout_ms",
        "inference_fallback",
    ),
    "barcodes": ("barcodes",),
}

SECTION_LABELS = {
    "broker": "Broker settings changed",
    "topics": "Topics changed",
    "identify_delay": "Identify delay changed",
    "inference": "Inference settings changed",
    "barcodes": "SKU list changed",
}


def _text(value: object) -> str:
    return "" if value is None else str(value)


def _round(value: object, places: int, default: float) -> float:
    try:
        return round(float(value), places)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _port(value: object) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def canonical_config(payload: dict) -> dict:
    barcodes = []
    for row in payload.get("barcodes") or []:
        if not isinstance(row, dict):
            continue
        barcodes.append(
            {
                "barcode": _text(row.get("barcode")),
                "qtyPerUom": _port(row.get("qtyPerUom") or 1) or 1,
                "sku": _text(row.get("sku")),
                "uom": _text(row.get("uom") or "EA") or "EA",
            }
        )
    barcodes.sort(key=lambda item: (item["sku"], item["uom"], item["barcode"]))
    return {
        "barcodes": barcodes,
        "identify_delay": _round(payload.get("identify_delay"), 3, 0.0),
        "inference_conf": _round(payload.get("inference_conf"), 4, 0.4),
        "inference_fallback": bool(payload.get("inference_fallback", True)),
        "inference_mode": _text(payload.get("inference_mode")),
        "inference_model": _text(payload.get("inference_model")),
        "inference_model_name": _text(payload.get("inference_model_name")),
        "inference_timeout_ms": _port(payload.get("inference_timeout_ms")),
        "inference_url": _text(payload.get("inference_url")),
        "mqtt_host": _text(payload.get("mqtt_host")),
        "mqtt_password": _text(payload.get("mqtt_password")),
        "mqtt_port": _port(payload.get("mqtt_port")),
        "mqtt_username": _text(payload.get("mqtt_username")),
        "topic_ack": _text(payload.get("topic_ack")),
        "topic_control": _text(payload.get("topic_control")),
        "topic_identify": _text(payload.get("topic_identify")),
        "topic_master": _text(payload.get("topic_master")),
        "topic_status": _text(payload.get("topic_status")),
        "trainserver_url": _text(payload.get("trainserver_url")),
    }


def _digest(value: object) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def fingerprint(payload: dict) -> dict:
    canon = canonical_config(payload)
    sections = {name: _digest({field: canon[field] for field in fields}) for name, fields in SECTION_FIELDS.items()}
    return {"hash": _digest(canon), "sections": sections}


def compare_push(local_payload: dict, remote_hash: str | None, remote_sections: dict | None, remote_at: str | None) -> dict:
    local = fingerprint(local_payload)
    if not remote_hash:
        return {
            "state": "not_pushed",
            "pushed_at": None,
            "differs": ["Pi has no saved config"],
            "detail": "Not pushed: Pi config was lost",
        }
    if remote_hash == local["hash"]:
        when = remote_at or ""
        detail = f"Up to date (pushed {when})" if when else "Up to date"
        return {"state": "up_to_date", "pushed_at": remote_at, "differs": [], "detail": detail}
    differs = []
    remote = remote_sections or {}
    for name, label in SECTION_LABELS.items():
        if remote.get(name) != local["sections"].get(name):
            differs.append(label)
    if not differs:
        differs = ["Config differs from the Pi"]
    when = remote_at or ""
    detail = f"Not pushed: changes since {when}" if when else "Not pushed: changes are not on the Pi"
    return {"state": "not_pushed", "pushed_at": remote_at, "differs": differs, "detail": detail}
