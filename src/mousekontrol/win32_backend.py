"""win32_backend.py — Windows mouse output through SendInput (user32, no extra dependency).

Absolute coordinates run 0..65535 over the primary monitor, so neither the resolution nor the DPI
scaling is needed. Windows ignores injected input over windows that run as administrator unless
MouseKontrol does too, and over the UAC prompt.
"""

import ctypes
import logging

from .input_backend import InputBackendUnavailable, PointerBackend

logger = logging.getLogger("mousekontrol")

ABS_MAX = 65535
WHEEL_DELTA = 120  # one wheel notch

_INPUT_MOUSE = 0
_MOVE_ABSOLUTE = 0x0001 | 0x8000
_WHEEL = 0x0800
_BUTTON_FLAGS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}

# Fixed-size types: ctypes.wintypes.DWORD is 8 bytes outside Windows, which the tests would miss.
_DWORD, _LONG = ctypes.c_uint32, ctypes.c_int32


class _MouseInput(ctypes.Structure):
    _fields_ = [("dx", _LONG), ("dy", _LONG), ("mouseData", _DWORD),
                ("dwFlags", _DWORD), ("time", _DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class _Input(ctypes.Structure):
    # The real struct holds a union; MOUSEINPUT is its largest member, so the size is the same.
    _fields_ = [("type", _DWORD), ("mi", _MouseInput)]


class Win32Backend(PointerBackend):
    def __init__(self, input_cfg):
        super().__init__(input_cfg)
        self._send_input = None

    def create(self) -> None:
        try:
            send_input = ctypes.WinDLL("user32", use_last_error=True).SendInput
        except (AttributeError, OSError) as exc:
            raise InputBackendUnavailable(f"SendInput is not available: {exc}") from exc
        send_input.argtypes = (ctypes.c_uint, ctypes.POINTER(_Input), ctypes.c_int)
        send_input.restype = ctypes.c_uint
        self._send_input = send_input
        logger.info("[OK] SendInput mouse output ready")

    def _send(self, flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> None:
        event = _Input(_INPUT_MOUSE, _MouseInput(dx, dy, data & 0xFFFFFFFF, flags, 0, 0))
        if self._send_input(1, ctypes.byref(event), ctypes.sizeof(_Input)) != 1:
            raise OSError("SendInput was blocked by the system")

    def _move(self, nx: float, ny: float) -> None:
        self._send(_MOVE_ABSOLUTE, int(nx * ABS_MAX), int(ny * ABS_MAX))

    def _button(self, button: str, down: bool) -> None:
        self._send(_BUTTON_FLAGS[button][0 if down else 1])

    def _wheel(self, delta: int) -> None:
        self._send(_WHEEL, data=delta * WHEEL_DELTA)
