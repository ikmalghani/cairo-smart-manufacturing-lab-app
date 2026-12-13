"""DHT11 via the kernel IIO sysfs, the dht11 CLI, or a labeled mock."""

from __future__ import annotations

import glob
import json
import math
import shutil
import subprocess
import time
from pathlib import Path


class DHT11:
    def __init__(self) -> None:
        self.backend = "mock"

    def read(self) -> dict:
        iio = self._read_iio()
        if iio:
            return iio
        cli = self._read_cli()
        if cli:
            return cli
        self.backend = "mock"
        now = time.time()
        return {
            "temp_c": round(24.0 + math.sin(now / 30) * 0.6, 2),
            "humidity": round(50 + math.cos(now / 40) * 3, 1),
            "simulated": True,
            "source": "mock",
        }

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
                        return {
                            "temp_c": round(temp, 2),
                            "humidity": round(hum, 1),
                            "simulated": False,
                            "source": "iio",
                        }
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
        return {"temp_c": round(temp, 2), "humidity": round(hum, 1), "simulated": False, "source": "cli"}
