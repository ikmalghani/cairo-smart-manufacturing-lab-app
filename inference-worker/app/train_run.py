"""Child process for one training run: python -m app.train_run <spec.json>.

Everything it prints goes to the worker's job log, so print what is useful for diagnosis: the device, the torch
and CUDA versions, and whether this torch build has kernels for the GPU. Lines that start with "@@UTM " are
read by the worker and not shown.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path


def say(message: str) -> None:
    print(message, flush=True)


def marker(*parts: object) -> None:
    print("@@UTM " + " ".join(str(part) for part in parts), flush=True)


def stage_weights(names: list[str], weights_dir: Path) -> list[str]:
    """Link weights that ship with the image into this folder, where Ultralytics looks first."""
    found: list[str] = []
    for name in names:
        source = weights_dir / name
        target = Path.cwd() / name
        if source.is_file() and not target.exists():
            target.symlink_to(source)
        if target.exists():
            found.append(name)
    return found


def pick_device() -> tuple[str, bool]:
    """Return the Ultralytics device and whether it is a GPU. Prints what it found."""
    try:
        import torch
    except ImportError:
        say("torch is not installed, so this run uses the CPU")
        return "cpu", False

    say(f"torch {torch.__version__}, CUDA build {torch.version.cuda or 'none'}")
    if not torch.cuda.is_available():
        say("CUDA is not available to torch in this container, so this run uses the CPU")
        return "cpu", False
    name = torch.cuda.get_device_name(0)
    major, minor = torch.cuda.get_device_capability(0)
    arch = f"sm_{major}{minor}"
    archs = torch.cuda.get_arch_list()
    say(f"GPU {name}, compute capability {major}.{minor} ({arch})")
    say("This torch build has kernels for: " + (", ".join(archs) or "none listed"))
    if arch not in archs:
        say(
            f"WARNING: no precompiled kernels for {arch}. Training may fail or stall while the driver compiles them. "
            "Rebuild the worker with a CUDA 12.8 torch (./update.sh does this)."
        )
    started = time.monotonic()
    try:
        value = torch.zeros(8, device="cuda") + 1
        torch.cuda.synchronize()
        assert float(value.sum()) == 8.0
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            f"The GPU {name} ({arch}) cannot run this torch build: {exc}. Rebuild the worker with a CUDA 12.8 torch."
        ) from exc
    say(f"GPU check passed in {time.monotonic() - started:.1f} s")
    return "0", True


def main() -> int:
    spec = json.loads(Path(sys.argv[1]).read_text())
    weights_dir = Path(spec.get("weights_dir") or "/opt/weights")
    base = str(spec["base"])
    say(f"Python {sys.version.split()[0]}, working folder {Path.cwd()}")

    # No downloads while training when the weights ship with the image; a download that hangs looks like a stalled run.
    base_local = Path(base).is_file() or (weights_dir / Path(base).name).is_file()
    if base_local and not os.environ.get("TRAIN_ALLOW_DOWNLOADS"):
        os.environ["YOLO_OFFLINE"] = "true"
        say("Base weights are local, so Ultralytics runs offline")
    else:
        say("Base weights are not in the image, so Ultralytics may download them")

    staged = stage_weights(["yolo11n.pt", "yolov8n.pt"], weights_dir)
    device, on_gpu = pick_device()
    amp = bool(on_gpu and "yolo11n.pt" in staged)
    if on_gpu and not amp:
        say("AMP check skipped: yolo11n.pt is not in the image, so mixed precision is off")

    from ultralytics import YOLO, settings

    try:
        settings.update({"sync": False})
    except Exception as exc:  # noqa: BLE001
        say(f"Could not turn off Ultralytics sync: {exc}")

    model = YOLO(base)
    total = int(spec["epochs"])

    def on_epoch(trainer) -> None:  # noqa: ANN001
        marker("epoch", int(getattr(trainer, "epoch", 0)) + 1, int(getattr(trainer, "epochs", total)) or total)

    try:
        model.add_callback("on_fit_epoch_end", on_epoch)
    except Exception as exc:  # noqa: BLE001
        say(f"Epoch progress callback not available: {exc}")

    marker("start", total)
    say(f"Training {total} epochs on {'GPU' if on_gpu else 'CPU'}, workers 0, amp {'on' if amp else 'off'}")
    model.train(
        data=str(spec["data"]),
        epochs=total,
        imgsz=int(spec.get("imgsz", 640)),
        mosaic=float(spec["mosaic"]),
        mixup=float(spec["mixup"]),
        degrees=float(spec["degrees"]),
        project=str(spec["project"]),
        name=str(spec["name"]),
        exist_ok=True,
        plots=False,
        workers=0,
        device=device,
        amp=amp,
    )
    say("Training finished")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001
        traceback.print_exc()
        sys.stdout.flush()
        sys.exit(1)
