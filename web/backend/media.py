"""Synthetic benchtop frames for demo mode. Labeled as synthetic in the pixels."""

from __future__ import annotations

import io
import math
import threading

from PIL import Image, ImageDraw, ImageFont

WIDTH = 1280
HEIGHT = 720

_lock = threading.Lock()
_tick = 0
_bbox = [0.36, 0.42, 0.58, 0.68]
_font = None
_font_small = None


def _load_font(size: int):
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def current_bbox() -> list[float]:
    with _lock:
        return list(_bbox)


def render() -> tuple[bytes, list[float]]:
    global _tick, _bbox, _font, _font_small
    with _lock:
        _tick += 1
        tick = _tick
        if _font is None:
            _font = _load_font(18)
            _font_small = _load_font(14)
        shift = 0.012 * math.sin(tick / 14)
        x1 = 0.38 + shift
        bbox = [round(x1, 4), 0.28, round(x1 + 0.24, 4), 0.62]
        _bbox = bbox

    img = Image.new("RGB", (WIDTH, HEIGHT), (20, 20, 21))
    draw = ImageDraw.Draw(img)
    draw.rectangle([64, 420, 1216, 640], fill=(32, 32, 35))
    for x in range(88, 1180, 36):
        draw.rounded_rectangle([x, 450, x + 16, 590], radius=4, outline=(70, 70, 74))

    px1 = int(bbox[0] * WIDTH)
    py1 = int(bbox[1] * HEIGHT)
    px2 = int(bbox[2] * WIDTH)
    py2 = int(bbox[3] * HEIGHT)
    draw.rounded_rectangle([px1, py1, px2, py2], radius=6, fill=(186, 154, 104))
    draw.rectangle([px1 + 18, py1 + 16, px2 - 18, py1 + 28], fill=(150, 122, 78))

    bx = px1 + 28
    by = py1 + 48
    pattern = [2, 2, 4, 2, 2, 6, 2, 4, 2, 2, 8, 2, 4, 2, 2, 6, 2, 2, 4]
    for i, w in enumerate(pattern):
        if i % 2 == 0:
            draw.rectangle([bx, by, bx + w * 3, by + 78], fill=(20, 20, 21))
        bx += w * 3

    draw.text((px1 + 28, py2 - 36), "UTM-MAIL-300", fill=(48, 36, 22), font=_font_small)
    draw.text((24, HEIGHT - 32), "Synthetic", fill=(133, 133, 139), font=_font_small)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=82)
    return buf.getvalue(), bbox
