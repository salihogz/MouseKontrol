"""gestures/right_click.py — ring-finger + thumb pinch = right click (Faz 6).

Same hysteresis idea as pinch_click, but simpler: no drag. The cursor is frozen at the position
where the pinch started (the hand always moves a little while pinching), and the right click
fires once on release. A pinch held longer than max_hold_time is treated as accidental and
cancelled (no click). Runs after pinch_click (lower priority), so its frozen-cursor move
intents win the cursor for the frame.

Fist rejection: index AND middle must be extended, otherwise a clenched fist (every fingertip
close to the thumb) would count as a pinch.
"""

import logging
from dataclasses import dataclass, field

from ..config_ui import ui
from ..cursor_mapper import calculate_dist
from ..intents import Intent
from .base import DiagValue, GestureConfigBase, GestureFrame

logger = logging.getLogger("mousekontrol")

_WRIST = 0
_THUMB_TIP = 4
_INDEX_PIP, _INDEX_TIP = 6, 8
_MIDDLE_PIP, _MIDDLE_TIP = 10, 12
_RING_PIP, _RING_TIP = 14, 16


@dataclass
class RightClickGestureConfig(GestureConfigBase):
    priority: int = 50
    click_enter_threshold: float = field(default=0.24, metadata=ui(
        "Pinch threshold", min=0.10, max=0.40, step=0.01))
    click_exit_threshold: float = field(default=0.32, metadata=ui(
        "Release threshold", min=0.15, max=0.60, step=0.01))
    release_debounce_frames: int = field(default=2, metadata=ui(
        "Release delay (frames)", min=1, max=6))
    max_hold_time: float = field(default=1.0, metadata=ui(
        "Longest hold (s)", min=0.3, max=3.0, step=0.1,
        help="A longer pinch cancels the click"))
    # ring wrist->tip / wrist->PIP below this = ring tucked into the palm (scroll pose: thumb rests over the curled ring finger), not a pinch
    ring_curl_min: float = field(default=0.75, metadata=ui(
        "Ring finger extension minimum", min=0.30, max=1.00, step=0.05,
        help="Below this it counts as the scroll pose, not a right click"))

    def validate(self):
        from ..config import ConfigError

        if self.click_exit_threshold <= self.click_enter_threshold:
            raise ConfigError(
                "gestures.right_click.click_exit_threshold must be > click_enter_threshold "
                f"(got exit={self.click_exit_threshold}, enter={self.click_enter_threshold})"
            )
        if self.release_debounce_frames < 1:
            raise ConfigError("gestures.right_click.release_debounce_frames must be >= 1")
        if self.max_hold_time <= 0:
            raise ConfigError("gestures.right_click.max_hold_time must be > 0")


def _reach(landmarks, tip_idx, pip_idx):
    pip = calculate_dist(landmarks[_WRIST], landmarks[pip_idx])
    return calculate_dist(landmarks[_WRIST], landmarks[tip_idx]) / pip if pip > 0 else 0.0


def _extended(landmarks, tip_idx, pip_idx):
    return _reach(landmarks, tip_idx, pip_idx) > 1.0


class RightClickGesture:
    name = "right_click"

    def __init__(self, cfg):
        self.cfg = cfg
        self.priority = cfg.priority
        self.is_click_state = False
        self.click_lock_pos = None
        self.click_start_time = 0
        self.release_frame_count = 0
        self._cancelled = False

    def reset(self):
        self.is_click_state = False
        self.click_lock_pos = None
        self.click_start_time = 0
        self.release_frame_count = 0
        self._cancelled = False

    def cancel_click(self):
        """The left click or drag owns the mouse: the current ring pinch, however long it lasts,
        no longer clicks. The ring finger must open before the next right click."""
        if self.is_click_state:
            self._cancelled = True
            self.click_lock_pos = None

    def _update_hysteresis(self, ratio):
        if self.is_click_state:
            if ratio > self.cfg.click_exit_threshold:
                self.release_frame_count += 1
                if self.release_frame_count >= self.cfg.release_debounce_frames:
                    self.is_click_state = False
                    self.release_frame_count = 0
            else:
                self.release_frame_count = 0
        elif ratio < self.cfg.click_enter_threshold:
            self.is_click_state = True
            self.release_frame_count = 0

    def diagnostics(self, frame: GestureFrame):
        lm = frame.landmarks
        size = frame.hand_size if frame.hand_size > 0 else 1.0
        return {
            "ring_pinch_ratio": DiagValue(
                calculate_dist(lm[_RING_TIP], lm[_THUMB_TIP]) / size,
                self.cfg.click_enter_threshold, "max"),
            "ring_reach": DiagValue(
                _reach(lm, _RING_TIP, _RING_PIP), self.cfg.ring_curl_min, "min"),
        }

    def evaluate(self, frame: GestureFrame):
        lm = frame.landmarks
        ratio = (
            calculate_dist(lm[_RING_TIP], lm[_THUMB_TIP]) / frame.hand_size
            if frame.hand_size > 0
            else 1.0
        )
        if not (_extended(lm, _INDEX_TIP, _INDEX_PIP) and _extended(lm, _MIDDLE_TIP, _MIDDLE_PIP)):
            ratio = max(ratio, self.cfg.click_exit_threshold + 0.01)

        # SCROLL-POSE REJECTION (found in logs 2026-10-03): in the scroll pose the thumb rests
        # on the tightly curled ring finger, which also looked like a ring+thumb pinch and
        # fired spurious right clicks. A genuine ring pinch keeps the ring tip reaching out.
        if _reach(lm, _RING_TIP, _RING_PIP) < self.cfg.ring_curl_min:
            ratio = max(ratio, self.cfg.click_exit_threshold + 0.01)

        self._update_hysteresis(ratio)
        now = frame.timestamp

        if not self.is_click_state:
            self._cancelled = False
        elif self._cancelled:
            return []

        if self.is_click_state:
            if self.click_lock_pos is None:
                self.click_lock_pos = frame.pointer
                self.click_start_time = now
                logger.info(
                    f"[{self.name}] Locked at: {frame.pointer[0]:.0f}, {frame.pointer[1]:.0f} "
                    f"[DIAG] ring_reach={_reach(lm, _RING_TIP, _RING_PIP):.2f}"
                )
            return [Intent("move", *self.click_lock_pos)]

        if self.click_lock_pos is not None:
            x, y = self.click_lock_pos
            held = now - self.click_start_time
            self.click_lock_pos = None
            if held <= self.cfg.max_hold_time:
                logger.info(f"[{self.name}] Right Click Executed")
                return [Intent("click", x, y, button="right")]
            logger.info(f"[{self.name}] Pinch held {held:.2f}s > max_hold_time, click cancelled")
        return []

    def on_hand_lost(self):
        return []


GESTURE_CLASS = RightClickGesture
CONFIG_CLASS = RightClickGestureConfig
