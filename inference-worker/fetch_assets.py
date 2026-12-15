"""Download what training needs while the image is built, so a run never downloads anything.

yolov8n.pt is required: it is the base for training from scratch. yolo11n.pt (Ultralytics' AMP check) and the
Arial font (plot labels) are best effort; training copes without them.
"""

import sys
import urllib.request
from pathlib import Path

BASE = "https://github.com/ultralytics/assets/releases/download"
WEIGHTS = Path("/opt/weights")
CONFIG = Path("/opt/yolo")
ASSETS = [
    (WEIGHTS / "yolov8n.pt", BASE + "/v8.3.0/yolov8n.pt", True),
    (WEIGHTS / "yolo11n.pt", BASE + "/v8.3.0/yolo11n.pt", False),
    (CONFIG / "Arial.ttf", BASE + "/v0.0.0/Arial.ttf", False),
]

for target, url, required in ASSETS:
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        urllib.request.urlretrieve(url, target)
        print(f"fetched {target} ({target.stat().st_size} bytes)")
    except Exception as exc:  # noqa: BLE001
        target.unlink(missing_ok=True)
        print(f"could not fetch {url}: {exc}")
        if required:
            sys.exit(1)
