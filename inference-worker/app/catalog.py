"""Named weights in the worker volume.

Each model is ``/data/models/<name>.pt``. ``catalog.json`` records whether the
app produced the file (``trained``) or it arrived from outside training
(``imported``). A ``.pt`` file with no catalog entry, including a hand-copied
``detector.pt``, is imported and is never overwritten or deleted.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
_MODEL_FILE = Path(os.environ.get("MODEL_PATH", DATA_DIR / "models" / "detector.pt"))
MODELS_DIR = _MODEL_FILE.parent if _MODEL_FILE.suffix == ".pt" else _MODEL_FILE
CATALOG_PATH = MODELS_DIR / "catalog.json"
ORIGINS = ("trained", "imported", "backup")
EXISTING_POLICIES = ("protect-imported", "backup")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_lock = threading.RLock()
_class_cache: dict[tuple[str, int], list[str] | None] = {}


class ModelGuard(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def normalize_name(raw: str) -> str:
    name = (raw or "").strip()
    if name.lower().endswith(".pt"):
        name = name[:-3]
    if not _NAME.fullmatch(name):
        raise ModelGuard(400, "Model name must use letters, numbers, hyphens, or underscores")
    return name


def refuse_imported(name: str) -> str:
    return f"{name} is an imported model and will not be overwritten. Choose a different name."


def refuse_backup(name: str) -> str:
    return f"{name} is a backup and will not be overwritten. Choose a different name."


def import_exists(name: str) -> str:
    return f"A model named {name} already exists. Rename it and import again."


def model_file(name: str) -> Path:
    return MODELS_DIR / f"{name}.pt"


def _load() -> dict:
    if not CATALOG_PATH.is_file():
        return {"active": None, "models": {}}
    try:
        payload = json.loads(CATALOG_PATH.read_text())
    except (OSError, json.JSONDecodeError):
        return {"active": None, "models": {}}
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, dict):
        models = {}
    return {"active": payload.get("active") if isinstance(payload, dict) else None, "models": models}


def _save(data: dict) -> None:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    temp = CATALOG_PATH.with_suffix(".json.tmp")
    temp.write_text(json.dumps({"active": data.get("active"), "models": data.get("models") or {}}, indent=2))
    temp.replace(CATALOG_PATH)


def _reconcile_unlocked() -> dict:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    data = _load()
    models: dict = dict(data["models"])
    changed = False
    for name in list(models):
        origin = (models.get(name) or {}).get("origin")
        if origin not in ORIGINS or not model_file(name).is_file():
            # A missing file is not deleted here; the entry is only stale metadata.
            if not model_file(name).is_file():
                models.pop(name, None)
                changed = True
            elif origin not in ORIGINS:
                models[name] = {"origin": "imported"}
                changed = True
    for path in sorted(MODELS_DIR.glob("*.pt")):
        if not _NAME.fullmatch(path.stem):
            continue
        if path.stem not in models:
            models[path.stem] = {"origin": "imported"}
            changed = True
    active = data.get("active")
    if active not in models:
        chosen = "detector" if "detector" in models else None
        if chosen != active:
            active = chosen
            changed = True
        else:
            active = chosen
    if changed:
        data = {"active": active, "models": models}
        _save(data)
    else:
        data = {"active": active, "models": models}
    return data


def reconcile() -> dict:
    with _lock:
        return _reconcile_unlocked()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _modified(path: Path) -> str:
    stamp = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    return stamp.isoformat(timespec="seconds")


def read_classes(path: Path) -> list[str] | None:
    try:
        from ultralytics import YOLO
    except Exception:
        return None
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return None
    if key in _class_cache:
        return _class_cache[key]
    try:
        loaded = YOLO(str(path))
        names = getattr(loaded, "names", {}) or {}
        if isinstance(names, dict):
            classes = [str(names[item]) for item in sorted(names)]
        else:
            classes = [str(item) for item in names]
    except Exception:
        classes = None
    _class_cache[key] = classes
    return classes


def describe() -> dict:
    with _lock:
        data = _reconcile_unlocked()
        rows = []
        for name in sorted(data["models"]):
            path = model_file(name)
            if not path.is_file():
                continue
            stat = path.stat()
            entry = data["models"][name]
            rows.append(
                {
                    "name": name,
                    "origin": entry.get("origin") or "imported",
                    "trained_at": entry.get("trained_at"),
                    "backup_of": entry.get("backup_of"),
                    "size": stat.st_size,
                    "modified": _modified(path),
                    "classes": read_classes(path),
                    "active": name == data.get("active"),
                }
            )
        return {"active": data.get("active"), "models": rows}


def active_name() -> str | None:
    data = reconcile()
    name = data.get("active")
    if name and model_file(name).is_file():
        return name
    return None


def active_file() -> Path | None:
    name = active_name()
    if not name:
        return None
    path = model_file(name)
    return path if path.is_file() else None


def _check_existing(data: dict, name: str, existing: str) -> None:
    if existing not in EXISTING_POLICIES:
        raise ModelGuard(400, f"Unknown overwrite policy {existing}")
    current = data["models"].get(name)
    if not current:
        return
    origin = current.get("origin")
    if origin == "backup":
        raise ModelGuard(409, refuse_backup(name))
    if origin == "imported" and existing != "backup":
        raise ModelGuard(409, refuse_imported(name))


def assert_trainable(name: str, existing: str = "protect-imported") -> str:
    name = normalize_name(name)
    with _lock:
        _check_existing(_reconcile_unlocked(), name, existing)
    return name


def _backup_name(data: dict, name: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = f"{name}-bak-{stamp}"
    counter = 2
    while candidate in data["models"] or model_file(candidate).exists():
        candidate = f"{name}-bak-{stamp}-{counter}"
        counter += 1
    return candidate


def publish_trained(name: str, source: Path, existing: str = "protect-imported") -> str | None:
    """Copy trained weights to <name>.pt. Returns the backup name when a file was replaced."""
    name = normalize_name(name)
    with _lock:
        data = _reconcile_unlocked()
        _check_existing(data, name, existing)
        dest = model_file(name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        previous = data["models"].get(name) or {}
        backup: str | None = None
        if dest.is_file():
            backup = _backup_name(data, name)
            shutil.copy2(dest, model_file(backup))
            data["models"][backup] = {
                "origin": "backup",
                "backup_of": name,
                "was": previous.get("origin") or "imported",
                "created_at": _now(),
            }
            _save(data)
        temp = dest.with_suffix(".pt.partial")
        shutil.copyfile(source, temp)
        temp.replace(dest)
        # An imported model that was fine-tuned stays imported; the file has simply been trained further.
        entry = dict(previous) if previous else {}
        entry["origin"] = previous.get("origin") or "trained"
        entry["trained_at"] = _now()
        data["models"][name] = entry
        _save(data)
        _class_cache.clear()
        return backup


def import_weights(name: str, payload: bytes) -> dict:
    name = normalize_name(name)
    if not payload:
        raise ModelGuard(400, "Weights file is empty")
    with _lock:
        data = _reconcile_unlocked()
        if name in data["models"] or model_file(name).is_file():
            raise ModelGuard(409, import_exists(name))
        dest = model_file(name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        temp = dest.with_suffix(".pt.partial")
        temp.write_bytes(payload)
        temp.replace(dest)
        data["models"][name] = {"origin": "imported"}
        if not data.get("active"):
            data["active"] = "detector" if "detector" in data["models"] else name
        _save(data)
    listed = describe()
    return next(row for row in listed["models"] if row["name"] == name)


def activate(name: str) -> dict:
    name = normalize_name(name)
    with _lock:
        data = _reconcile_unlocked()
        if name not in data["models"] or not model_file(name).is_file():
            raise ModelGuard(404, f"Model {name} was not found")
        data["active"] = name
        _save(data)
    listed = describe()
    return next(row for row in listed["models"] if row["name"] == name)
