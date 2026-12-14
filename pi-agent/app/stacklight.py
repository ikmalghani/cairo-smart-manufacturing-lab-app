"""Active-low stacklight outputs on the Pi 5 RP1 gpiochip.

Lamps are driven from inside the container through the kernel GPIO character
device v2 (the same ioctl ABI libgpiod 2 uses). The chip is chosen by its
label (``pinctrl-rp1``), not by a fixed number: recent kernels expose it as
``/dev/gpiochip0``, older ones as ``/dev/gpiochip4``.

Lines are requested only when they are free. If another consumer already
holds them, the agent leaves them alone and reports that holder. The request
is released when the process exits so the host stacklight CLI can use the
pins again. Nothing on the Pi host is installed or edited.

Optional fallbacks, used only when no RP1 chip is present: the host
``stacklight on|off <name>`` CLI, then ``pinctrl set <pin> op dl|dh``.
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import glob
import os
import shutil
import subprocess
import threading
import time

PINS = {"red": 7, "amber": 8, "green": 25, "buzzer": 16}
ORDER = ("red", "amber", "green", "buzzer")
CONSUMER = b"utm-pi-agent"

# linux/gpio.h — GPIO character device v2
GPIO_V2_LINE_FLAG_USED = 1 << 0
GPIO_V2_LINE_FLAG_ACTIVE_LOW = 1 << 1
GPIO_V2_LINE_FLAG_OUTPUT = 1 << 3
GPIO_V2_LINE_ATTR_ID_OUTPUT_VALUES = 2

_IOC_WRITE = 1
_IOC_READ = 2


def _ioc(direction: int, nr: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (0xB4 << 8) | nr


class _GpiochipInfo(ctypes.Structure):
    _fields_ = [
        ("name", ctypes.c_char * 32),
        ("label", ctypes.c_char * 32),
        ("lines", ctypes.c_uint32),
    ]


class _LineValues(ctypes.Structure):
    _fields_ = [("bits", ctypes.c_uint64), ("mask", ctypes.c_uint64)]


class _LineAttribute(ctypes.Structure):
    _fields_ = [
        ("id", ctypes.c_uint32),
        ("padding", ctypes.c_uint32),
        ("flags", ctypes.c_uint64),
    ]


class _LineConfigAttribute(ctypes.Structure):
    _fields_ = [("attr", _LineAttribute), ("mask", ctypes.c_uint64)]


class _LineConfig(ctypes.Structure):
    _fields_ = [
        ("flags", ctypes.c_uint64),
        ("num_attrs", ctypes.c_uint32),
        ("padding", ctypes.c_uint32 * 5),
        ("attrs", _LineConfigAttribute * 10),
    ]


class _LineRequest(ctypes.Structure):
    _fields_ = [
        ("offsets", ctypes.c_uint32 * 64),
        ("consumer", ctypes.c_char * 32),
        ("config", _LineConfig),
        ("num_lines", ctypes.c_uint32),
        ("event_buffer_size", ctypes.c_uint32),
        ("padding", ctypes.c_uint32 * 5),
        ("fd", ctypes.c_int32),
    ]


class _LineInfo(ctypes.Structure):
    _fields_ = [
        ("name", ctypes.c_char * 32),
        ("consumer", ctypes.c_char * 32),
        ("offset", ctypes.c_uint32),
        ("num_attrs", ctypes.c_uint32),
        ("flags", ctypes.c_uint64),
        ("attrs", _LineAttribute * 10),
        ("padding", ctypes.c_uint32 * 4),
    ]


GPIO_GET_CHIPINFO_IOCTL = _ioc(_IOC_READ, 0x01, ctypes.sizeof(_GpiochipInfo))
GPIO_V2_GET_LINEINFO_IOCTL = _ioc(_IOC_READ | _IOC_WRITE, 0x05, ctypes.sizeof(_LineInfo))
GPIO_V2_GET_LINE_IOCTL = _ioc(_IOC_READ | _IOC_WRITE, 0x07, ctypes.sizeof(_LineRequest))
GPIO_V2_LINE_SET_VALUES_IOCTL = _ioc(_IOC_READ | _IOC_WRITE, 0x0F, ctypes.sizeof(_LineValues))


def gpio_abi_ok() -> bool:
    """True when the packed structs match the kernel GPIO v2 ABI."""
    return (
        ctypes.sizeof(_GpiochipInfo) == 68
        and ctypes.sizeof(_LineValues) == 16
        and ctypes.sizeof(_LineAttribute) == 16
        and ctypes.sizeof(_LineConfigAttribute) == 24
        and ctypes.sizeof(_LineConfig) == 272
        and ctypes.sizeof(_LineRequest) == 592
        and ctypes.sizeof(_LineInfo) == 256
        and GPIO_GET_CHIPINFO_IOCTL == 2151986177
        and GPIO_V2_GET_LINE_IOCTL == 3260068871
        and GPIO_V2_LINE_SET_VALUES_IOCTL == 3222320143
        and GPIO_V2_GET_LINEINFO_IOCTL == 3238048773
    )


def select_rp1(chips: list[tuple[str, str]]) -> str | None:
    """Pick the gpiochip whose label is the RP1 header controller.

    ``chips`` is ``(path, label)``. An exact ``pinctrl-rp1`` label wins.
    Otherwise any label containing ``rp1`` matches. Chip index is not hardcoded.
    """
    exact = [path for path, label in chips if label.strip().lower() == "pinctrl-rp1"]
    if exact:
        return sorted(exact, key=_chip_index)[0]
    fuzzy = [path for path, label in chips if "rp1" in label.lower()]
    if fuzzy:
        return sorted(fuzzy, key=_chip_index)[0]
    return None


def stacklight_command(name: str, on: bool) -> list[str]:
    """Host CLI: ``stacklight on|off <name>`` (logical, not ``stacklight <name> on``)."""
    return ["stacklight", "on" if on else "off", name]


def stacklight_set_command(name: str, on: bool) -> list[str]:
    """Host CLI alternate: ``stacklight set <name> 1|0`` with 1 meaning lamp on."""
    return ["stacklight", "set", name, "1" if on else "0"]


def pinctrl_command(pin: int, on: bool) -> list[str]:
    """Active-low: drive low to light the lamp, drive high to extinguish it."""
    return ["pinctrl", "set", str(pin), "op", "dl" if on else "dh"]


def _chip_index(path: str) -> int:
    digits = "".join(ch for ch in os.path.basename(path) if ch.isdigit())
    return int(digits) if digits else 0


def _ioctl(fd: int, request: int, struct: ctypes.Structure) -> None:
    buf = bytearray(ctypes.string_at(ctypes.addressof(struct), ctypes.sizeof(struct)))
    fcntl.ioctl(fd, ctypes.c_ulong(request).value, buf, True)
    ctypes.memmove(ctypes.addressof(struct), bytes(buf), len(buf))


def _reason_from_oserror(exc: OSError, path: str | None = None) -> str:
    err = exc.errno
    if err in (errno.EACCES, errno.EPERM):
        return "permission denied" if not path else f"permission denied opening {path}"
    if err == errno.EBUSY:
        return "GPIO lines busy"
    if err == errno.ENOENT:
        return "RP1 gpiochip not found"
    text = (exc.strerror or str(exc)).strip()
    return text or "GPIO request failed"


class _GpioHandle:
    """Held GPIO v2 line request. Logical 1 is lamp on (physical low)."""

    def __init__(self, fd: int) -> None:
        self._fd = fd

    def set(self, index: int, on: bool) -> None:
        values = _LineValues()
        values.mask = 1 << index
        values.bits = (1 << index) if on else 0
        _ioctl(self._fd, GPIO_V2_LINE_SET_VALUES_IOCTL, values)

    def close(self) -> None:
        fd = self._fd
        self._fd = -1
        if fd >= 0:
            os.close(fd)


def _read_chip_label(path: str) -> tuple[str, int] | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        info = _GpiochipInfo()
        _ioctl(fd, GPIO_GET_CHIPINFO_IOCTL, info)
        label = info.label.split(b"\x00", 1)[0].decode("utf-8", "replace")
        return label, int(info.lines)
    except OSError:
        return None
    finally:
        os.close(fd)


def _line_holder(path: str, offsets: list[int]) -> str | None:
    """Return the consumer holding any of ``offsets``, or None if all are free."""
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        for offset in offsets:
            info = _LineInfo()
            info.offset = offset
            _ioctl(fd, GPIO_V2_GET_LINEINFO_IOCTL, info)
            if info.flags & GPIO_V2_LINE_FLAG_USED:
                consumer = info.consumer.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
                return consumer or "another process"
        return None
    finally:
        os.close(fd)


def _request_lines(path: str, offsets: list[int]) -> _GpioHandle:
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        request = _LineRequest()
        for index, offset in enumerate(offsets):
            request.offsets[index] = offset
        request.consumer = CONSUMER
        request.num_lines = len(offsets)
        request.config.flags = GPIO_V2_LINE_FLAG_OUTPUT | GPIO_V2_LINE_FLAG_ACTIVE_LOW
        request.config.num_attrs = 1
        request.config.attrs[0].attr.id = GPIO_V2_LINE_ATTR_ID_OUTPUT_VALUES
        request.config.attrs[0].attr.flags = 0
        request.config.attrs[0].mask = (1 << len(offsets)) - 1
        _ioctl(fd, GPIO_V2_GET_LINE_IOCTL, request)
        if request.fd < 0:
            raise OSError(errno.EIO, "GPIO line request did not return a descriptor")
        return _GpioHandle(request.fd)
    except Exception:
        os.close(fd)
        raise
    else:
        os.close(fd)


def _gpiod_v2():
    try:
        import gpiod
        from gpiod.line import Direction, Value
    except ImportError:
        return None
    if not hasattr(gpiod.Chip, "request_lines"):
        return None
    return gpiod, Direction, Value


class Stacklight:
    def __init__(self) -> None:
        self.state = {"red": False, "amber": False, "green": False, "buzzer": False}
        self._lock = threading.Lock()
        self._blinking = False
        self.backend: str | None = None
        self.available = False
        self.reason = "RP1 gpiochip not found"
        self.chip: str | None = None
        self._handle: _GpioHandle | None = None
        self._gpiod_chip = None
        self._gpiod_request = None
        self._index = {name: index for index, name in enumerate(ORDER)}
        self._open()

    def close(self) -> None:
        handle = self._handle
        self._handle = None
        if handle is not None:
            handle.close()
        request = self._gpiod_request
        self._gpiod_request = None
        if request is not None:
            try:
                request.release()
            except Exception:
                pass
        chip = self._gpiod_chip
        self._gpiod_chip = None
        if chip is not None:
            try:
                chip.close()
            except Exception:
                pass

    @property
    def message(self) -> str | None:
        if self.available:
            return None
        return f"Stacklight not found: {self.reason}"

    def snapshot(self) -> dict:
        with self._lock:
            return {
                **self.state,
                "blinking": self._blinking,
                "available": self.available,
                "backend": self.backend,
                "error": None if self.available else f"Stacklight not found: {self.reason}",
                "chip": self.chip,
            }

    def set_many(self, values: dict) -> dict:
        if not self.available:
            return self.snapshot()
        for name, on in values.items():
            if name in PINS and on is not None:
                self._apply(name, bool(on))
        return self.snapshot()

    def all_off(self) -> dict:
        return self.set_many({name: False for name in PINS})

    def mirror_mode(self, mode: str, connected: bool) -> dict:
        if not self.available:
            return self.snapshot()
        if mode == "responder" and connected:
            return self.set_many({"green": True, "amber": False})
        return self.set_many({"green": False, "amber": True})

    def blink(self) -> None:
        if not self.available:
            return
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
            if not self.available:
                return
            backend = self.backend
            previous = self.state[name]
            self.state[name] = on
        try:
            if backend == "gpiod":
                self._apply_gpiod(name, on)
            elif backend == "gpiochip":
                handle = self._handle
                if handle is None:
                    raise OSError(errno.ENODEV, "GPIO request is closed")
                handle.set(self._index[name], on)
            elif backend == "stacklight":
                self._apply_stacklight_cli(name, on)
            elif backend == "pinctrl":
                self._run(pinctrl_command(PINS[name], on))
            else:
                raise OSError(errno.ENODEV, self.reason)
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            reason = _reason_from_oserror(exc) if isinstance(exc, OSError) else (str(exc).strip() or self.reason)
            with self._lock:
                self.state[name] = previous
                self.available = False
                self.reason = reason
            self.close()

    def _apply_stacklight_cli(self, name: str, on: bool) -> None:
        try:
            self._run(stacklight_command(name, on))
        except RuntimeError:
            self._run(stacklight_set_command(name, on))

    def _apply_gpiod(self, name: str, on: bool) -> None:
        from gpiod.line import Value

        request = self._gpiod_request
        if request is None:
            raise OSError(errno.ENODEV, "GPIO request is closed")
        request.set_value(PINS[name], Value.ACTIVE if on else Value.INACTIVE)

    def _run(self, argv: list[str]) -> None:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=2, check=False)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or f"{argv[0]} exited {proc.returncode}").strip()
            raise RuntimeError(detail)

    def _fail(self, reason: str, chip: str | None = None) -> None:
        self.available = False
        self.backend = None
        self.reason = reason
        self.chip = chip

    def _open(self) -> None:
        if _gpiod_v2() is not None:
            opened = self._open_gpiod()
        else:
            opened = self._open_gpiochip()
        if opened or self.chip:
            return
        if self._open_cli():
            return
        if not self.reason:
            self.reason = "RP1 gpiochip not found"

    def _scan(self) -> list[tuple[str, str, int]]:
        found: list[tuple[str, str, int]] = []
        denied: str | None = None
        for path in sorted(glob.glob("/dev/gpiochip*"), key=_chip_index):
            try:
                described = _read_chip_label(path)
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EPERM):
                    denied = path
                continue
            if described is None:
                try:
                    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
                    os.close(fd)
                except OSError as exc:
                    if exc.errno in (errno.EACCES, errno.EPERM):
                        denied = path
                continue
            found.append((path, described[0], described[1]))
        self._denied = denied
        return found

    def _open_gpiochip(self) -> bool:
        chips = self._scan()
        path = select_rp1([(item[0], item[1]) for item in chips])
        if path is None:
            if not chips and getattr(self, "_denied", None):
                self._fail(f"permission denied opening {self._denied}")
            else:
                self._fail("RP1 gpiochip not found")
            return False
        self.chip = path
        described = next(item for item in chips if item[0] == path)
        offsets = [PINS[name] for name in ORDER]
        if described[2] <= max(offsets):
            self._fail(f"RP1 gpiochip {path} has no header line {max(offsets)}", path)
            return False
        try:
            holder = _line_holder(path, offsets)
        except OSError as exc:
            self._fail(_reason_from_oserror(exc, path), path)
            return False
        if holder:
            self._fail(f"GPIO lines busy (held by {holder})", path)
            return False
        try:
            self._handle = _request_lines(path, offsets)
        except OSError as exc:
            self._fail(_reason_from_oserror(exc, path), path)
            return False
        self.backend = "gpiochip"
        self.available = True
        self.reason = ""
        return True

    def _open_gpiod(self) -> bool:
        loaded = _gpiod_v2()
        if loaded is None:
            return False
        gpiod, direction, value = loaded
        chips: list[tuple[str, str]] = []
        denied: str | None = None
        for path in sorted(glob.glob("/dev/gpiochip*"), key=_chip_index):
            try:
                chip = gpiod.Chip(path)
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EPERM):
                    denied = path
                continue
            try:
                info = chip.get_info()
                label = getattr(info, "label", "") or ""
                chips.append((path, label))
            finally:
                chip.close()
        path = select_rp1(chips)
        if path is None:
            self._fail(f"permission denied opening {denied}" if denied else "RP1 gpiochip not found")
            return False
        self.chip = path
        offsets = [PINS[name] for name in ORDER]
        try:
            chip = gpiod.Chip(path)
        except OSError as exc:
            self._fail(_reason_from_oserror(exc, path), path)
            return False
        try:
            for offset in offsets:
                info = chip.get_line_info(offset)
                if getattr(info, "used", False):
                    holder = (getattr(info, "consumer", "") or "another process").strip()
                    self._fail(f"GPIO lines busy (held by {holder})", path)
                    chip.close()
                    return False
            settings = gpiod.LineSettings(
                direction=direction.OUTPUT,
                active_low=True,
                output_value=value.INACTIVE,
            )
            request = chip.request_lines(
                consumer="utm-pi-agent",
                config={offset: settings for offset in offsets},
            )
        except OSError as exc:
            chip.close()
            self._fail(_reason_from_oserror(exc, path), path)
            return False
        except Exception as exc:  # noqa: BLE001 — surface the binding error, do not pretend success
            chip.close()
            self._fail(str(exc).strip() or "GPIO request failed", path)
            return False
        self._gpiod_chip = chip
        self._gpiod_request = request
        self.backend = "gpiod"
        self.available = True
        self.reason = ""
        return True

    def _open_cli(self) -> bool:
        if shutil.which("stacklight"):
            self.backend = "stacklight"
            self.available = True
            self.reason = ""
            self.chip = None
            return True
        if shutil.which("pinctrl"):
            self.backend = "pinctrl"
            self.available = True
            self.reason = ""
            self.chip = None
            return True
        return False
