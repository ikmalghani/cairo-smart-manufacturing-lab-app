"""DHT11 via the kernel IIO sysfs, or the host dht11 CLI when that binary is present."""

from __future__ import annotations

import glob
import json
import shutil
import subprocess
import time
from pathlib import Path


class DHT11:
    def __init__(self) -> None:
        self.backend: str | None = None
        self.error = "DHT11 not found"

    @property
    def available(self) -> bool:
        return self.backend in ("iio", "cli")

    def read(self) -> dict:
        iio = self._read_iio()
        if iio:
            self.error = None
            return iio
        cli = self._read_cli()
        if cli:
            self.error = None
            return cli
        self.backend = None
        self.error = "DHT11 not found"
        return {"temp_c": None, "humidity": None, "source": None, "error": self.error}

    def _read_iio(self) -> dict | None:
        for base in sorted(glob.glob("/sys/bus/iio/devices/iio:device*")):
            temp_path = Path(base) / "in_temp_input"
            hum_path = Path(base) / "in_humidityrelative_input"
            if not (temp_path.exists() and hum_path.exists()):
                continue
            for _attempt in range(3):
                try:
                    temp = int(temp_path.read_text().strip()) / 1000.0
                    hum = int(hum_path.read_text().strip()) / 1000.0
                    if -40 <= temp <= 85 and 0 <= hum <= 100:
                        self.backend = "iio"
                        return {"temp_c": round(temp, 2), "humidity": round(hum, 1), "source": "iio"}
                except (OSError, ValueError):
                    time.sleep(0.05)
        return None

    def _read_cli(self) -> dict | None:
        if not shutil.which("dht11"):
            return None
        try:
            proc = subprocess.run(["dht11"], capture_output=True, text=True, timeout=3, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        text = proc.stdout.strip()
        if not text:
            return None
        try:
            if text.startswith("{"):
                payload = json.loads(text)
                temp = float(payload["temp_c"])
                hum = float(payload["humidity"])
            else:
                parts = text.replace(",", " ").split()
                temp = float(parts[0])
                hum = float(parts[1])
        except (ValueError, KeyError, IndexError, json.JSONDecodeError):
            return None
        self.backend = "cli"
        return {"temp_c": round(temp, 2), "humidity": round(hum, 1), "source": "cli"}
