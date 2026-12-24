"""evdev_backend.py — Linux virtual pointer via evdev/uinput.

Display-server agnostic by construction: events are written at the kernel input subsystem level
(/dev/uinput), so it works identically under X11 and Wayland, with no XWayland, xhost or DISPLAY
dependency. The device has INPUT_PROP_POINTER, so libinput treats it as an absolute pointer and
scales its axis range to the active output; the real screen size is never needed.

scripts/verify_evdev_backend.py checks this by eye on a real desktop; README.md has the one-time
udev rule it requires.
"""

import logging
from typing import Optional

from evdev import AbsInfo, UInput
from evdev import ecodes as e

from .input_backend import InputBackendUnavailable, PointerBackend

logger = logging.getLogger("mousekontrol")

ABS_MAX = 65535  # axis resolution; libinput scales 0..ABS_MAX to the real output

_BUTTON_CODES = {"left": e.BTN_LEFT, "right": e.BTN_RIGHT, "middle": e.BTN_MIDDLE}


class EvdevBackend(PointerBackend):
    def __init__(self, input_cfg):
        super().__init__(input_cfg)
        self._ui: Optional[UInput] = None

    def create(self) -> None:
        capabilities = {
            e.EV_KEY: list(_BUTTON_CODES.values()),
            e.EV_ABS: [
                (e.ABS_X, AbsInfo(value=0, min=0, max=ABS_MAX, fuzz=0, flat=0, resolution=0)),
                (e.ABS_Y, AbsInfo(value=0, min=0, max=ABS_MAX, fuzz=0, flat=0, resolution=0)),
            ],
            e.EV_REL: [e.REL_WHEEL],
        }
        try:
            self._ui = UInput(capabilities, name=self.cfg.device_name, input_props=[e.INPUT_PROP_POINTER])
        except Exception as exc:
            raise InputBackendUnavailable(
                f"Could not create virtual pointer device via evdev/uinput: {exc}. "
                "One-time setup needed: install udev/60-mousekontrol-uinput.rules (see README.md)."
            ) from exc
        logger.info(f"[OK] evdev virtual pointer created: {self.cfg.device_name}")

    def _move(self, nx: float, ny: float) -> None:
        self._ui.write(e.EV_ABS, e.ABS_X, int(nx * ABS_MAX))
        self._ui.write(e.EV_ABS, e.ABS_Y, int(ny * ABS_MAX))
        self._ui.syn()

    def _button(self, button: str, down: bool) -> None:
        self._ui.write(e.EV_KEY, _BUTTON_CODES[button], int(down))
        self._ui.syn()

    def _wheel(self, delta: int) -> None:
        self._ui.write(e.EV_REL, e.REL_WHEEL, delta)
        self._ui.syn()

    def close(self) -> None:
        super().close()
        if self._ui is not None:
            try:
                self._ui.close()
            except Exception as exc:
                logger.error(f"evdev close error: {exc}")
            self._ui = None
