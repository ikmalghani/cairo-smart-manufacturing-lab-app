"""One thread owns /dev/video0 for both UI preview and the NOREAD responder."""

from __future__ import annotations

import os
import threading

CAMERA_ERROR = "Camera not found: /dev/video0"


class FrameGrabber:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._frame = b""
        self._mode = "ui"
        self._cap = None
        self._using_device = False
        self._held = False
        self.error = CAMERA_ERROR
        self.releases = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="frame-grabber", daemon=True)

    def start(self) -> None:
        self._held = True
        if not self._thread.is_alive():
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

    def latest(self) -> tuple[bytes, None]:
        with self._lock:
            return self._frame, None

    def _open_camera(self) -> None:
        if not os.path.exists("/dev/video0"):
            self._using_device = False
            self.error = CAMERA_ERROR
            self._cap = None
            return
        try:
            import cv2
        except Exception:
            self._using_device = False
            self.error = f"{CAMERA_ERROR} (opencv is not installed)"
            self._cap = None
            return
        try:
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
                    self.error = ""
                    return
            cap.release()
        except Exception as exc:  # noqa: BLE001 — report why the camera did not open
            self._cap = None
            self._using_device = False
            detail = str(exc).strip() or "open failed"
            self.error = f"{CAMERA_ERROR} ({detail})"
            return
        self._cap = None
        self._using_device = False
        self.error = CAMERA_ERROR

    def _drop_camera(self) -> None:
        cap = self._cap
        self._cap = None
        self._using_device = False
        self.error = CAMERA_ERROR
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass
            self.releases += 1
        with self._lock:
            self._frame = b""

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
            if self._cap is None:
                self._open_camera()
                self._stop.wait(2.0)
                continue
            device_frame = self._read_device()
            if device_frame is None:
                self._drop_camera()
                continue
            with self._lock:
                self._frame = device_frame
            self._stop.wait(0.03)
