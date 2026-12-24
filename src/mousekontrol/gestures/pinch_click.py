"""gestures/pinch_click.py — hysteresis pinch detection + click/drag/quick-click state
machine. Ported 1:1 (algorithm-identical) from mouse_logic.PinchClickStateMachine (Faz 0),
adapted to the Gesture protocol and to emit Intent objects instead of the Faz-0-only Op type.

One pre-existing behavioral quirk is preserved on purpose, same as Faz 0 — see on_hand_lost().
"""

import logging
import math
from dataclasses import dataclass, field

from ..config_ui import ui
from ..intents import Intent
from .base import DiagValue, GestureConfigBase, GestureFrame
from ..cursor_mapper import calculate_dist

logger = logging.getLogger("mousekontrol")


@dataclass
class PinchClickGestureConfig(GestureConfigBase):
    # click_enter_threshold history (2026-08-15, real-world testing): 0.27 (too loose) ->
    # 0.20 (too tight, sometimes no reaction) -> 0.23 (better) -> 0.24, confirmed by the user
    # against their own [DIAG] ratio-range log output (see this module's docstring).
    # click_exit_threshold kept at a 0.08 hysteresis gap above it.
    priority: int = 100
    click_enter_threshold: float = field(default=0.24, metadata=ui(
        "Pinch threshold", min=0.10, max=0.40, step=0.01,
        help="Lower = the pinch must be tighter"))
    click_exit_threshold: float = field(default=0.32, metadata=ui(
        "Release threshold", min=0.15, max=0.60, step=0.01,
        help="Must be higher than the pinch threshold"))
    precision_threshold: float = field(default=0.42, metadata=ui(
        "Fist / middle finger rejection ratio", min=0.20, max=0.80, step=0.01,
        help="Ratio given to a rejected pinch; must be higher than the release threshold"))
    # DEPRECATED and ignored: the blend it controlled was mathematically a no-op. Still accepted
    # because config fail-fast must not break existing config files that set it.
    precision_damping: float = 0.20
    drag_hold_time: float = field(default=0.4, metadata=ui(
        "Hold time before dragging (s)", min=0.1, max=1.5, step=0.05))
    # A pinch younger than this never becomes a drag through movement alone. Log data
    # (2026-12-23): of 368 drags that started on the pinch's first frame, 263 were released
    # within 0.25 s, i.e. they were meant as clicks made with a moving hand.
    drag_min_hold_time: float = field(default=0.25, metadata=ui(
        "Shortest hold for dragging by movement (s)", min=0.0, max=1.0, step=0.05,
        help="A shorter pinch counts as a click even if the hand moves"))
    drag_dist_threshold: float = field(default=15.0, metadata=ui(
        "Drag distance (px)", min=5.0, max=60.0, step=1.0))
    release_debounce_frames: int = field(default=2, metadata=ui(
        "Release delay (frames)", min=1, max=6))

    def validate(self):
        from ..config import ConfigError

        if self.click_exit_threshold <= self.click_enter_threshold:
            raise ConfigError(
                "gestures.pinch_click.click_exit_threshold must be > click_enter_threshold "
                f"(got exit={self.click_exit_threshold}, enter={self.click_enter_threshold})"
            )
        if self.click_enter_threshold <= 0:
            raise ConfigError("gestures.pinch_click.click_enter_threshold must be > 0")
        # Fist / curled-middle rejection forces the ratio to precision_threshold + 0.01; that
        # only blocks a click (or releases one) if it lands ABOVE the exit threshold.
        if self.precision_threshold <= self.click_exit_threshold:
            raise ConfigError(
                "gestures.pinch_click.precision_threshold must be > click_exit_threshold "
                f"(got precision={self.precision_threshold}, exit={self.click_exit_threshold})"
            )
        if self.release_debounce_frames < 1:
            raise ConfigError("gestures.pinch_click.release_debounce_frames must be >= 1")
        if self.drag_hold_time <= 0:
            raise ConfigError("gestures.pinch_click.drag_hold_time must be > 0")
        if self.drag_min_hold_time < 0:
            raise ConfigError("gestures.pinch_click.drag_min_hold_time must be >= 0")
        if self.drag_dist_threshold <= 0:
            raise ConfigError("gestures.pinch_click.drag_dist_threshold must be > 0")
        if not (0.0 <= self.precision_damping <= 1.0):
            raise ConfigError("gestures.pinch_click.precision_damping must be within [0, 1]")

# Landmark indices (MediaPipe Hands, 21 points): 0=wrist, 10=middle PIP joint, 12=middle tip.
_WRIST = 0
_MIDDLE_PIP = 10
_MIDDLE_TIP = 12
_THUMB_TIP = 4


def _finger_extended(landmarks, tip_idx, pip_idx, wrist_idx=_WRIST):
    """True if a fingertip is farther from the wrist than that finger's PIP joint -- a
    standard, cheap heuristic for "this finger is extended" vs "curled into a fist"."""
    return calculate_dist(landmarks[wrist_idx], landmarks[tip_idx]) > calculate_dist(
        landmarks[wrist_idx], landmarks[pip_idx]
    )


class PinchClickGesture:
    name = "pinch_click"

    #: Frames between [DIAG] ratio-range log lines (~2s at 30fps). Added 2026-08-15: threshold
    #: tuning was happening blind (guessing numbers, waiting for the user's next test run) --
    #: this gives periodic visibility into the actual ratio values a user's hand/camera setup
    #: produces, so click_enter_threshold can be picked from data instead of guesswork.
    _DIAG_INTERVAL_FRAMES = 60

    def __init__(self, cfg):
        self.cfg = cfg
        self.priority = cfg.priority
        self.is_click_state = False
        self.click_lock_pos = None
        self._drag_offset = (0.0, 0.0)  # pointer minus hand cursor when the pinch began
        self.click_start_time = 0
        self.release_frame_count = 0
        self.is_dragging = False
        self._diag_frame_count = 0
        self._diag_min_ratio = None
        self._diag_max_ratio = None
        self._diag_min_edge = 1.0

    def reset(self):
        self.is_click_state = False
        self.click_lock_pos = None
        self._drag_offset = (0.0, 0.0)  # pointer minus hand cursor when the pinch began
        self.click_start_time = 0
        self.release_frame_count = 0
        self.is_dragging = False
        self._diag_frame_count = 0
        self._diag_min_ratio = None
        self._diag_max_ratio = None
        self._diag_min_edge = 1.0

    def _update_hysteresis(self, ratio):
        if self.is_click_state:
            if ratio > self.cfg.click_exit_threshold:
                self.release_frame_count += 1
                if self.release_frame_count >= self.cfg.release_debounce_frames:
                    self.is_click_state = False
                    self.release_frame_count = 0
            else:
                self.release_frame_count = 0
        else:
            if ratio < self.cfg.click_enter_threshold:
                self.is_click_state = True
                self.release_frame_count = 0

    def diagnostics(self, frame: GestureFrame):
        itip, ttip, mtip = frame.landmarks[8], frame.landmarks[4], frame.landmarks[_MIDDLE_TIP]
        index_dist = calculate_dist(itip, ttip)
        middle_dist = calculate_dist(mtip, ttip)
        size = frame.hand_size if frame.hand_size > 0 else 1.0
        pip_dist = calculate_dist(frame.landmarks[_WRIST], frame.landmarks[_MIDDLE_PIP])
        return {
            "pinch_ratio": DiagValue(index_dist / size, self.cfg.click_enter_threshold, "max"),
            "index_nearest": DiagValue(
                middle_dist / index_dist if index_dist > 0 else 99.0, 1.0, "min"),
            "middle_reach": DiagValue(
                calculate_dist(frame.landmarks[_WRIST], mtip) / pip_dist if pip_dist > 0 else 0.0,
                1.0, "min"),
            "edge_margin": DiagValue(frame.edge_margin, 0.0, "info"),
        }

    def evaluate(self, frame: GestureFrame):
        itip, ttip = frame.landmarks[8], frame.landmarks[4]
        pinch_dist = calculate_dist(itip, ttip)
        ratio = pinch_dist / frame.hand_size if frame.hand_size > 0 else 1.0

        self._diag_min_ratio = ratio if self._diag_min_ratio is None else min(self._diag_min_ratio, ratio)
        self._diag_max_ratio = ratio if self._diag_max_ratio is None else max(self._diag_max_ratio, ratio)
        self._diag_min_edge = min(self._diag_min_edge, frame.edge_margin)
        self._diag_frame_count += 1
        if self._diag_frame_count >= self._DIAG_INTERVAL_FRAMES:
            logger.info(
                f"[{self.name}] [DIAG] ratio range (last {self._diag_frame_count} frames): "
                f"min={self._diag_min_ratio:.3f} max={self._diag_max_ratio:.3f} "
                f"| enter<{self.cfg.click_enter_threshold} exit>{self.cfg.click_exit_threshold} "
                f"| edge_min={self._diag_min_edge:.2f}"
            )
            self._diag_frame_count = 0
            self._diag_min_ratio = None
            self._diag_max_ratio = None
            self._diag_min_edge = 1.0

        rejected = "pinch opened"  # why a held pinch would end on this frame, for the log
        # FIST REJECTION (found via real-world testing 2026-08-15): clenching the whole hand
        # into a fist also brings the index tip and thumb tip close together -- all fingers
        # curl toward the palm -- so index-thumb distance ALONE can't tell a fist from a
        # pinch. Require the middle finger to still be extended for the ratio to count;
        # a fist forces the effective ratio back above precision_threshold (i.e. "hand open,
        # not pinching"), same as if the fingers were actually apart.
        if not _finger_extended(frame.landmarks, _MIDDLE_TIP, _MIDDLE_PIP):
            ratio = max(ratio, self.cfg.precision_threshold + 0.01)
            rejected = "middle finger curled"

        # MIDDLE-FINGER REJECTION (user report 2026-10-03): a middle-finger+thumb pinch also
        # brought the index tip close to the thumb in the camera's projection and triggered a
        # left click. The index finger must be the fingertip nearest the thumb; if the middle
        # tip is nearer, the user is pinching with the middle finger, not the index.
        if calculate_dist(frame.landmarks[_THUMB_TIP], frame.landmarks[_MIDDLE_TIP]) < pinch_dist:
            ratio = max(ratio, self.cfg.precision_threshold + 0.01)
            rejected = "middle finger nearer to thumb"

        self._update_hysteresis(ratio)

        f_x, f_y = frame.cursor
        now = frame.timestamp
        intents = []

        if self.is_click_state:
            if self.click_lock_pos is None:
                # The FILTERED cursor, i.e. where the user sees the pointer. Locking the raw
                # position made the filter's lag alone count as drag distance below. During the
                # hold after a scroll the pointer is away from the hand: the click belongs at the
                # pointer, and a drag then moves it by as much as the hand moves.
                self.click_lock_pos = frame.pointer
                self._drag_offset = (frame.pointer[0] - f_x, frame.pointer[1] - f_y)
                self.click_start_time = now
                logger.info(f"[{self.name}] Locked at: {frame.pointer[0]:.0f}, {frame.pointer[1]:.0f}")

            f_x, f_y = f_x + self._drag_offset[0], f_y + self._drag_offset[1]

            hold_duration = now - self.click_start_time
            dist_moved = math.sqrt((f_x - self.click_lock_pos[0]) ** 2 + (f_y - self.click_lock_pos[1]) ** 2)
            moved = (hold_duration >= self.cfg.drag_min_hold_time
                     and dist_moved > self.cfg.drag_dist_threshold)
            # is_dragging latches: moving back near the lock point must not suspend a drag.
            should_drag = self.is_dragging or hold_duration > self.cfg.drag_hold_time or moved

            if should_drag:
                if not self.is_dragging:
                    logger.info(f"[{self.name}] Drag started (dist={dist_moved:.1f}, hold={hold_duration:.2f}s)")
                    intents.append(Intent("move", self.click_lock_pos[0], self.click_lock_pos[1]))
                    intents.append(Intent("button_down"))
                    self.is_dragging = True
                intents.append(Intent("move", f_x, f_y))
            else:
                intents.append(Intent("move", self.click_lock_pos[0], self.click_lock_pos[1]))

        else:
            if self.is_dragging:
                logger.info(f"[{self.name}] Drag Released ({rejected}, ratio={ratio:.2f})")
                intents.append(Intent("move", f_x + self._drag_offset[0], f_y + self._drag_offset[1]))
                intents.append(Intent("button_up"))
                self.is_dragging = False
            elif self.click_lock_pos is not None:
                logger.info(f"[{self.name}] Quick Click Executed")
                intents.append(Intent("click", self.click_lock_pos[0], self.click_lock_pos[1]))
            else:
                intents.append(Intent("move", f_x, f_y))

            self.click_lock_pos = None

        return intents

    def on_hand_lost(self):
        """Also called (via Daemon._release_and_reset_gestures) when the daemon is
        deactivated or shutting down, not only on an actual hand-tracking loss -- so the log
        line here stays generic rather than claiming "hand lost" every time.

        KNOWN QUIRK, preserved from Faz 0: does NOT reset is_click_state/click_lock_pos,
        only is_dragging. See mouse_logic.PinchClickStateMachine.on_hand_lost() (Faz 0) for
        the full explanation.

        RESOLVED at the daemon level (Faz 3): a 47-minute soak test found this quirk's real
        consequence -- a hand leaving the camera's view for 43-60s and returning replayed a
        stale click_lock_pos as an instant spurious click at the old screen position. Rather
        than change this method's own contract (some callers may still want the narrower
        "only release a held button" behavior), daemon.py's run() now always follows this call
        with gesture.reset() (see Daemon._release_and_reset_gestures, now used for every "hand
        is gone" case, not just shutdown/toggle-off/camera-stall). Callers of on_hand_lost()
        alone should not assume click_lock_pos/is_click_state get cleared -- they don't."""
        if self.is_dragging:
            logger.info(f"[{self.name}] Drag Released")
            self.is_dragging = False
            return [Intent("button_up")]
        return []


GESTURE_CLASS = PinchClickGesture
CONFIG_CLASS = PinchClickGestureConfig
