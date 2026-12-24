"""input_backend.py — the platform-independent half of mouse output: button tracking, click timing
and turning gesture Intents into calls. evdev_backend.py (Linux) and win32_backend.py (Windows)
supply the actual writes; create_backend() picks one, so neither is imported on the other system.
"""

import logging
import math
import sys
import time
from typing import Set

logger = logging.getLogger("mousekontrol")

BUTTONS = ("left", "right", "middle")

# Found during Faz 2 real-world testing: clicks sometimes didn't register in GNOME. A
# move -> button_down -> button_up sequence written back-to-back with zero delay between
# events is a well-known reliability gotcha for synthetic input (same issue affects xdotool/
# ydotool without --delay) -- the compositor's input stack can drop or miscoalesce an
# ABS position change and a button press/release that land in the same processing tick.
# Small fixed delays make each event distinguishable; still imperceptible to a human.
_MOVE_SETTLE_DELAY_S = 0.015   # before any button press, let the preceding move's SYN land
_CLICK_HOLD_DELAY_S = 0.03    # between press and release within click(), specifically


class InputBackendUnavailable(Exception):
    """Raised when the virtual pointer cannot be created (e.g. no /dev/uinput access). Fatal at
    daemon startup -- see daemon.main()."""


class PointerBackend:
    """Base class. Coordinates are in a "virtual canvas" of input_cfg.virtual_width x
    virtual_height, NOT real screen pixels; subclasses receive them as 0..1 fractions of the
    screen. Subclasses implement _move/_button/_wheel, which raise on failure."""

    def __init__(self, input_cfg):
        self.cfg = input_cfg
        self.pressed_buttons: Set[str] = set()
        # Instance attributes so tests can zero them without patching time.sleep globally.
        self._move_settle_delay_s = _MOVE_SETTLE_DELAY_S
        self._click_hold_delay_s = _CLICK_HOLD_DELAY_S

    def create(self) -> None:
        raise NotImplementedError

    def _move(self, nx: float, ny: float) -> None:
        raise NotImplementedError

    def _button(self, button: str, down: bool) -> None:
        raise NotImplementedError

    def _wheel(self, delta: int) -> None:
        raise NotImplementedError

    def move_abs(self, x: float, y: float) -> None:
        try:
            self._move(max(0.0, min(1.0, x / self.cfg.virtual_width)),
                       max(0.0, min(1.0, y / self.cfg.virtual_height)))
        except Exception as exc:
            logger.error(f"input move error: {exc}")

    def button_down(self, button: str = "left") -> None:
        if button not in BUTTONS:
            logger.error(f"input: unknown button {button!r}")
            return
        # Optimistic add (Mimari İlke #1, no stuck button): if the write below raises, we
        # can't be sure the press didn't still register, so assume it might have and keep it
        # tracked for release_all() to retry -- symmetric with button_up()'s "only clear on
        # confirmed success" below.
        self.pressed_buttons.add(button)
        time.sleep(self._move_settle_delay_s)  # see _MOVE_SETTLE_DELAY_S comment above
        try:
            self._button(button, True)
        except Exception as exc:
            logger.error(f"input button_down error: {exc}")

    def button_up(self, button: str = "left") -> None:
        if button not in BUTTONS:
            logger.error(f"input: unknown button {button!r}")
            return
        try:
            self._button(button, False)
            self.pressed_buttons.discard(button)  # only clear on confirmed success
        except Exception as exc:
            logger.error(f"input button_up error: {exc}")

    def click(self, x: float, y: float, button: str = "left") -> None:
        self.move_abs(x, y)
        self.button_down(button)  # already sleeps self._move_settle_delay_s before pressing
        time.sleep(self._click_hold_delay_s)
        self.button_up(button)

    def scroll(self, delta: int) -> None:
        """Positive = up, in wheel notches."""
        try:
            self._wheel(delta)
        except Exception as exc:
            logger.error(f"input scroll error: {exc}")

    def release_all(self) -> None:
        """Mimari İlke #1 (no stuck button): called from every shutdown/failure path."""
        for button in list(self.pressed_buttons):
            self.button_up(button)

    def close(self) -> None:
        self.release_all()


def create_backend(input_cfg, platform: str = sys.platform) -> PointerBackend:
    """The backend for this system, not yet create()d."""
    name = input_cfg.backend
    if name == "auto":
        name = "win32" if platform == "win32" else "evdev"
    if name == "win32" and platform == "win32":
        from .win32_backend import Win32Backend
        return Win32Backend(input_cfg)
    if name == "evdev" and platform.startswith("linux"):
        from .evdev_backend import EvdevBackend
        return EvdevBackend(input_cfg)
    raise InputBackendUnavailable(f"input backend {name!r} does not work on this system ({platform})")


def _finite_point(intent) -> bool:
    return (intent.x is not None and intent.y is not None
            and math.isfinite(intent.x) and math.isfinite(intent.y))


def collapse_moves(intents) -> list:
    """Drops each move whose position is replaced by the very next intent (a move, or a click,
    which positions the cursor itself). Moves around button events are kept: a drag must press at
    its lock position before following the hand."""
    return [
        intent for intent, following in zip(intents, [*intents[1:], None])
        if not (intent.kind == "move" and following is not None
                and following.kind in ("move", "click") and _finite_point(following))
    ]


def apply_intents(backend: PointerBackend, intents) -> None:
    for intent in intents:
        if intent.kind in ("move", "click") and not _finite_point(intent):
            # NaN/inf would be clamped to a screen corner (cursor jump) by move_abs; a corrupt
            # coordinate is dropped instead of acted on.
            logger.warning(f"input: dropped {intent.kind} intent with invalid coordinates")
            continue
        if intent.kind == "move":
            backend.move_abs(intent.x, intent.y)
        elif intent.kind == "button_down":
            backend.button_down(intent.button)
        elif intent.kind == "button_up":
            backend.button_up(intent.button)
        elif intent.kind == "click":
            backend.click(intent.x, intent.y, intent.button)
        elif intent.kind == "scroll":
            backend.scroll(intent.scroll_delta)
