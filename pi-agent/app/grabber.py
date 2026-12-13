"""One thread owns /dev/video0 for both UI preview and the NOREAD responder."""

from __future__ import annotations

import threading

from .frames import render


class FrameGrabber:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._frame = b""
        self._bbox = [0.36, 0.42, 0.58, 0.68]
        self._mode = "ui"
        self._cap = None
        self._using_device = False
        self._held = False
        self.releases = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="frame-grabber", daemon=True)

    def start(self) -> None:
        self._held = True
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    @property
    def mode(self) -> str:
        with self._lock:
            return self._mode

    @property
    def using_device(self) -> bool:
        return self._using_device

    @property
    def held(self) -> bool:
        return self._held

    def set_mode(self, mode: str) -> None:
        if mode not in ("ui", "responder"):
            raise ValueError(mode)
        # Mode is a flag. The capture device stays open.
        with self._lock:
            self._mode = mode

    def latest(self) -> tuple[bytes, list[float]]:
        with self._lock:
            if not self._frame:
                frame, bbox = render()
                self._frame = frame
                self._bbox = bbox
            return self._frame, list(self._bbox)

    def _open_camera(self) -> None:
        self._held = True
        try:
            import cv2

            cap = cv2.VideoCapture(0, cv2.CAP_V4L2)
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
            cap.set(cv2.CAP_PROP_FPS, 30)
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            if cap.isOpened():
                ok, _frame = cap.read()
                if ok:
                    self._cap = cap
                    self._using_device = True
                    return
            cap.release()
            self.releases += 1
        except Exception:
            self._cap = None
            self._using_device = False

    def _read_device(self) -> bytes | None:
        cap = self._cap
        if cap is None:
            return None
        try:
            import cv2

            ok, frame = cap.read()
            if not ok:
                return None
            ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if not ok:
                return None
            return buf.tobytes()
        except Exception:
            return None

    def _loop(self) -> None:
        self._open_camera()
        while not self._stop.is_set():
            device_frame = self._read_device()
            if device_frame is not None:
                frame, bbox = device_frame, [0.0, 0.0, 1.0, 1.0]
            else:
                frame, bbox = render()
            with self._lock:
                self._frame = frame
                self._bbox = bbox
            self._stop.wait(0.03 if self._using_device else 0.1)
