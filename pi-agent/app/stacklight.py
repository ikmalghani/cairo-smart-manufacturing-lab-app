"""Active-low stacklight outputs via the stacklight CLI or pinctrl."""

from __future__ import annotations

import shutil
import subprocess
import threading
import time

PINS = {"red": 7, "amber": 8, "green": 25, "buzzer": 16}


class Stacklight:
    def __init__(self) -> None:
        self.state = {"red": False, "amber": True, "green": False, "buzzer": False}
        self._lock = threading.Lock()
        if shutil.which("stacklight"):
            self.backend = "stacklight"
        elif shutil.which("pinctrl"):
            self.backend = "pinctrl"
        else:
            self.backend = "mock"
        self._blinking = False

    def snapshot(self) -> dict:
        with self._lock:
            return {**self.state, "blinking": self._blinking, "backend": self.backend}

    def set_many(self, values: dict) -> dict:
        for name, on in values.items():
            if name in PINS and on is not None:
                self._apply(name, bool(on))
        return self.snapshot()

    def all_off(self) -> dict:
        return self.set_many({name: False for name in PINS})

    def mirror_mode(self, mode: str, connected: bool) -> dict:
        if mode == "responder" and connected:
            return self.set_many({"green": True, "amber": False})
        return self.set_many({"green": False, "amber": True})

    def blink(self) -> None:
        with self._lock:
            if self._blinking:
                return
            self._blinking = True
            previous = dict(self.state)
        try:
            for i in range(6):
                on = i % 2 == 0
                self.set_many({"red": on, "amber": on, "green": on})
                time.sleep(0.35)
            self.set_many(previous)
        finally:
            with self._lock:
                self._blinking = False

    def _apply(self, name: str, on: bool) -> None:
        with self._lock:
            self.state[name] = on
            backend = self.backend
        pin = PINS[name]
        try:
            if backend == "stacklight":
                subprocess.run(["stacklight", name, "on" if on else "off"], check=False, timeout=2)
            elif backend == "pinctrl":
                # Active-low: drive low to light the lamp.
                level = "dl" if on else "dh"
                subprocess.run(["pinctrl", "set", str(pin), "op", level], check=False, timeout=2)
        except (OSError, subprocess.SubprocessError):
            with self._lock:
                self.backend = "mock"
