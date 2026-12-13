"""Synthetic frames used when /dev/video0 is not available."""

from __future__ import annotations

import io
import math

from PIL import Image, ImageDraw

WIDTH = 1280
HEIGHT = 720
_tick = 0


def render() -> tuple[bytes, list[float]]:
    global _tick
    _tick += 1
    shift = 0.015 * math.sin(_tick / 14)
    x1 = 0.36 + shift
    bbox = [round(x1, 4), 0.42, round(x1 + 0.22, 4), 0.68]
    img = Image.new("RGB", (WIDTH, HEIGHT), (20, 20, 21))
    draw = ImageDraw.Draw(img)
    draw.rectangle([48, 470, 1232, 620], fill=(32, 32, 35))
    px1, py1 = int(bbox[0] * WIDTH), int(bbox[1] * HEIGHT)
    px2, py2 = int(bbox[2] * WIDTH), int(bbox[3] * HEIGHT)
    draw.rectangle([px1, py1, px2, py2], fill=(186, 154, 104))
    draw.text((24, 24), "Synthetic frame", fill=(133, 133, 139))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue(), bbox
