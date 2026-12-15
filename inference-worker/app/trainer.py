"""Run one training in a child process and keep everything it prints.

The child is `app.train_run`. Its output (Ultralytics, PyTorch, Python tracebacks) is merged into one
stream and read here, so the job log shows what a terminal would show. This module also owns the two ways a run
can be stopped from outside: a stall watchdog and a cancel request. Both kill the child's whole process group.
"""

from __future__ import annotations

import collections
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

APP_ROOT = Path(__file__).resolve().parent.parent
MARKER = "@@UTM "
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_SPLIT = re.compile(r"(\r\n|\n|\r)")


class LogTail:
    """The last lines of a stream. A carriage return rewrites the line, as a progress bar does in a terminal."""

    def __init__(self, keep: int = 400, on_marker: Callable[[list[str]], None] | None = None) -> None:
        self.lines: collections.deque[str] = collections.deque(maxlen=keep)
        self._pending = ""
        self._live = False
        self._on_marker = on_marker
        self._lock = threading.Lock()

    def add(self, line: str) -> None:
        """Append one finished line of our own, such as a status note."""
        with self._lock:
            self._commit(line, "\n")

    def feed(self, text: str) -> None:
        text = _ANSI.sub("", text)
        with self._lock:
            parts = _SPLIT.split(self._pending + text)
            self._pending = parts.pop()
            for index in range(0, len(parts), 2):
                self._commit(parts[index], parts[index + 1])

    def _commit(self, segment: str, sep: str) -> None:
        segment = segment.rstrip()
        if segment.startswith(MARKER):
            if self._on_marker:
                self._on_marker(segment[len(MARKER):].split())
            return
        if not segment:
            if sep != "\r":
                self._live = False
            return
        if self._live and self.lines:
            self.lines[-1] = segment
        else:
            self.lines.append(segment)
        self._live = sep == "\r"

    def tail(self, count: int = 40) -> list[str]:
        with self._lock:
            lines = list(self.lines)
            pending = _ANSI.sub("", self._pending).rstrip()
            if pending and not pending.startswith(MARKER):
                if self._live and lines:
                    lines[-1] = pending
                else:
                    lines.append(pending)
        return lines[-count:]

    def text(self, count: int = 40) -> str:
        return "\n".join(self.tail(count))


@dataclass
class Outcome:
    kind: str  # ok, failed, cancelled or stalled
    returncode: int | None
    message: str = ""


def describe_seconds(seconds: float) -> str:
    seconds = int(seconds)
    if seconds >= 120 and seconds % 60 == 0:
        return f"{seconds // 60} min"
    if seconds >= 60:
        return f"{seconds / 60:.1f} min"
    return f"{seconds} s"


def _die_with_parent() -> None:
    try:
        import ctypes

        ctypes.CDLL("libc.so.6").prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
    except Exception:  # noqa: BLE001
        pass


class TrainRun:
    def __init__(
        self,
        spec: dict,
        work: Path,
        tail: LogTail,
        cancel: threading.Event,
        stall_seconds: float,
        on_output: Callable[[], None] | None = None,
        module: str = "app.train_run",
    ) -> None:
        self.spec = spec
        self.work = work
        self.tail = tail
        self.cancel = cancel
        self.stall_seconds = stall_seconds
        self.on_output = on_output
        self.module = module
        self.last_output = time.monotonic()
        self.proc: subprocess.Popen | None = None

    def idle_seconds(self) -> float:
        return time.monotonic() - self.last_output

    def _kill(self) -> None:
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            try:
                proc.kill()
            except OSError:
                pass

    def run(self) -> Outcome:
        if self.cancel.is_set():
            return Outcome("cancelled", None, "Training cancelled")
        spec_path = self.work / "train_spec.json"
        spec_path.write_text(json.dumps(self.spec))
        env = dict(os.environ)
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(APP_ROOT), env.get("PYTHONPATH", "")]))
        self.last_output = time.monotonic()
        self.proc = subprocess.Popen(
            [sys.executable, "-u", "-m", self.module, str(spec_path)],
            cwd=self.work,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            preexec_fn=_die_with_parent,
        )
        log_file = (self.work / "train.log").open("ab")

        def pump() -> None:
            assert self.proc is not None and self.proc.stdout is not None
            fd = self.proc.stdout.fileno()
            decoder_tail = b""
            while True:
                try:
                    chunk = os.read(fd, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                log_file.write(chunk)
                log_file.flush()
                data = decoder_tail + chunk
                try:
                    text = data.decode("utf-8")
                    decoder_tail = b""
                except UnicodeDecodeError as exc:
                    if exc.start >= len(data) - 3:
                        text = data[: exc.start].decode("utf-8", errors="replace")
                        decoder_tail = data[exc.start:]
                    else:
                        text = data.decode("utf-8", errors="replace")
                        decoder_tail = b""
                self.last_output = time.monotonic()
                self.tail.feed(text)
                if self.on_output:
                    self.on_output()

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        reason = ""
        while self.proc.poll() is None:
            if self.cancel.is_set():
                reason = "cancelled"
                self._kill()
                break
            if self.stall_seconds > 0 and self.idle_seconds() > self.stall_seconds:
                reason = "stalled"
                self._kill()
                break
            time.sleep(0.2)
        self.proc.wait()
        reader.join(timeout=5)
        log_file.close()
        code = self.proc.returncode
        if reason == "cancelled":
            return Outcome("cancelled", code, "Training cancelled")
        if reason == "stalled":
            return Outcome("stalled", code, f"Training stalled: no progress for {describe_seconds(self.stall_seconds)}")
        if code == 0:
            return Outcome("ok", code)
        return Outcome("failed", code, f"Training process ended with exit code {code}")
