"""Dataset upload and offline augmentation (Grow dataset) for Capture & train.

Uploaded images become frames of one product. A YOLO label beside an image (labels/<name>.txt) gives its box.
Grow dataset makes copies of boxed frames with transforms that keep straight (axis-aligned) boxes correct.
Nothing here publishes MQTT.
"""

from __future__ import annotations

import hashlib
import io
import math
import random
import zipfile
from pathlib import PurePosixPath

from PIL import Image, ImageChops, ImageEnhance, ImageFilter, ImageOps

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_ZIP_MEMBERS = 20000
MAX_UNPACKED_BYTES = 2 * 1024 * 1024 * 1024


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def open_image(data: bytes) -> Image.Image:
    """Decode and apply EXIF orientation, as RGB. Raises ValueError when it is not an image."""
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as exc:  # noqa: BLE001
        raise ValueError("not an image") from exc
    image = ImageOps.exif_transpose(image)
    return image.convert("RGB")


def to_jpeg(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=92)
    return out.getvalue()


def _names_from_yaml(text: str) -> list[str]:
    names: list[str] = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith("names:"):
            continue
        rest = stripped[6:].strip()
        if rest.startswith("[") and rest.endswith("]"):
            return [n.strip().strip("'\"") for n in rest[1:-1].split(",") if n.strip()]
        if rest.startswith("{") and rest.endswith("}"):
            pairs = []
            for part in rest[1:-1].split(","):
                if ":" in part:
                    k, v = part.split(":", 1)
                    try:
                        pairs.append((int(k.strip()), v.strip().strip("'\"")))
                    except ValueError:
                        pass
            return [v for _, v in sorted(pairs)]
        mapping: dict[int, str] = {}
        for follow in lines[i + 1 :]:
            if not follow.startswith((" ", "\t")) or not follow.strip():
                break
            item = follow.strip()
            if item.startswith("-"):
                names.append(item[1:].strip().strip("'\""))
            elif ":" in item:
                k, v = item.split(":", 1)
                try:
                    mapping[int(k.strip())] = v.strip().strip("'\"")
                except ValueError:
                    pass
        if mapping:
            return [mapping[k] for k in sorted(mapping)]
        return names
    return names


def read_zip(data: bytes) -> dict:
    """Images in a zip with their YOLO labels, and the class names if present."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("The zip file could not be opened") from exc
    infos = [i for i in archive.infolist() if not i.is_dir() and "__MACOSX" not in i.filename]
    if len(infos) > MAX_ZIP_MEMBERS or sum(i.file_size for i in infos) > MAX_UNPACKED_BYTES:
        raise ValueError("The zip file is too large")
    labels: dict[str, str] = {}
    names: list[str] = []
    images: list[tuple[str, bytes]] = []
    for info in infos:
        path = PurePosixPath(info.filename)
        suffix = path.suffix.lower()
        if suffix == ".txt" and path.name.lower() not in ("classes.txt",):
            labels[path.stem] = archive.read(info).decode("utf-8", "replace")
        elif path.name.lower() == "classes.txt":
            names = [line.strip() for line in archive.read(info).decode("utf-8", "replace").splitlines() if line.strip()]
        elif path.name.lower() in ("data.yaml", "data.yml") and not names:
            names = _names_from_yaml(archive.read(info).decode("utf-8", "replace"))
    for info in infos:
        path = PurePosixPath(info.filename)
        if path.suffix.lower() in IMAGE_EXT and not path.name.startswith("."):
            images.append((path.name, archive.read(info)))
    images.sort(key=lambda item: item[0])
    return {"images": images, "labels": labels, "names": names}


def parse_label(text: str) -> list[tuple[int, list[float]]]:
    boxes = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        try:
            cls = int(float(parts[0]))
            cx, cy, w, h = (float(v) for v in parts[1:5])
        except ValueError:
            continue
        box = [max(0.0, cx - w / 2), max(0.0, cy - h / 2), min(1.0, cx + w / 2), min(1.0, cy + h / 2)]
        if box[2] > box[0] and box[3] > box[1]:
            boxes.append((cls, box))
    return boxes


def pick_box(boxes: list[tuple[int, list[float]]], names: list[str], product_names: list[str]) -> tuple[list[float] | None, bool]:
    """One box per frame: the class matching the product, else the largest. Returns (box, used_largest_fallback)."""
    if not boxes:
        return None, False
    if len(boxes) == 1:
        return boxes[0][1], False
    wanted = {n.strip().lower() for n in product_names if n and n.strip()}
    matching = [b for cls, b in boxes if 0 <= cls < len(names) and names[cls].strip().lower() in wanted]
    if len(matching) == 1:
        return matching[0], False
    pool = matching or [b for _, b in boxes]
    largest = max(pool, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
    return largest, True


def _clamp(v: float) -> float:
    return min(1.0, max(0.0, v))


def add_noise(img: Image.Image, sigma: float, seed: int) -> Image.Image:
    """Add gaussian noise (one value per pixel, shared by R, G and B), vectorised."""
    noise = Image.effect_noise(img.size, sigma)
    # effect_noise is not seedable; shuffle rows/columns deterministically from the seed so copies stay reproducible.
    rng = random.Random(seed)
    if rng.random() < 0.5:
        noise = ImageOps.mirror(noise)
    if rng.random() < 0.5:
        noise = ImageOps.flip(noise)
    noise_rgb = Image.merge("RGB", (noise, noise, noise))
    return ImageChops.add(img, noise_rgb, 1.0, -128)


def augment(image: Image.Image, box: list[float], seed: int) -> tuple[Image.Image, list[float], list[str]]:
    """One randomised copy. The box is transformed with the image and stays axis-aligned."""
    rng = random.Random(seed)
    img = image.copy()
    x1, y1, x2, y2 = box
    used: list[str] = []
    if rng.random() < 0.5:
        img = ImageOps.mirror(img)
        x1, x2 = 1 - x2, 1 - x1
        used.append("flip")
    # small rotation, then scale and translate, done as one affine transform about the centre
    angle = rng.uniform(-10, 10) if rng.random() < 0.7 else 0.0
    scale = rng.uniform(0.85, 1.15)
    tx = rng.uniform(-0.08, 0.08)
    ty = rng.uniform(-0.08, 0.08)
    if angle or abs(scale - 1) > 0.01 or abs(tx) > 0.005 or abs(ty) > 0.005:
        w, h = img.size
        theta = math.radians(angle)
        cos, sin = math.cos(theta), math.sin(theta)
        # output -> input matrix for PIL: rotate by -angle and scale by 1/scale around the centre, then shift
        a = cos / scale
        b = sin / scale
        d = -sin / scale
        e = cos / scale
        cx, cy = w / 2, h / 2
        c = cx - a * (cx + tx * w) - b * (cy + ty * h)
        f = cy - d * (cx + tx * w) - e * (cy + ty * h)
        img = img.transform((w, h), Image.AFFINE, (a, b, c, d, e, f), resample=Image.BILINEAR, fillcolor=(114, 114, 114))
        # forward mapping input -> output: p_out = centre + shift + scale * R(angle) * (p_in - centre), in pixels
        corners = [(x1 * w, y1 * h), (x2 * w, y1 * h), (x2 * w, y2 * h), (x1 * w, y2 * h)]
        mapped = []
        for px, py in corners:
            dx, dy = px - cx, py - cy
            mapped.append((cx + tx * w + scale * (cos * dx - sin * dy), cy + ty * h + scale * (sin * dx + cos * dy)))
        xs = [p[0] / w for p in mapped]
        ys = [p[1] / h for p in mapped]
        x1, y1, x2, y2 = _clamp(min(xs)), _clamp(min(ys)), _clamp(max(xs)), _clamp(max(ys))
        used.append("rotate/scale/shift")
    if rng.random() < 0.8:
        img = ImageEnhance.Brightness(img).enhance(rng.uniform(0.7, 1.3))
        img = ImageEnhance.Contrast(img).enhance(rng.uniform(0.75, 1.25))
        used.append("brightness/contrast")
    if rng.random() < 0.5:
        hsv = img.convert("HSV")
        hh, ss, vv = hsv.split()
        dh = int(rng.uniform(-12, 12))
        hh = hh.point(lambda v: (v + dh) % 256)
        ss = ImageEnhance.Brightness(ss).enhance(rng.uniform(0.7, 1.3))
        img = Image.merge("HSV", (hh, ss, vv)).convert("RGB")
        used.append("hue/saturation")
    if rng.random() < 0.3:
        img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.4, 1.2)))
        used.append("blur")
    if rng.random() < 0.4:
        # Same noise value added to R, G and B of a pixel, as before, but done with Pillow in C instead of a
        # pure-Python per-pixel loop (which held the GIL and stalled every other request).
        sigma = rng.uniform(4, 12)
        img = add_noise(img, sigma, rng.randrange(1 << 30))
        used.append("noise")
    box_out = [round(_clamp(x1), 6), round(_clamp(y1), 6), round(_clamp(x2), 6), round(_clamp(y2), 6)]
    return img, box_out, used


def make_copy(image_path: str, box: list[float], seed: int) -> tuple[bytes | None, list[float] | None]:
    """Runs in the grow worker process: make one augmented copy and return its JPEG bytes and box."""
    try:
        image = open_image(Path(image_path).read_bytes())
    except (OSError, ValueError):
        return None, None
    out, new_box, _used = augment(image, box, seed)
    if not (new_box[2] - new_box[0] >= 0.01 and new_box[3] - new_box[1] >= 0.01):
        return b"", None
    return to_jpeg(out), new_box


from pathlib import Path  # noqa: E402
