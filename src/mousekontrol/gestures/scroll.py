"""gestures/scroll.py — two-finger scroll (Faz 6): index + middle extended and held together,
ring + pinky curled. While the pose is held, moving the hand up/down scrolls and the cursor is
frozen at the pose's entry position (this gesture runs after pinch_click, so its frozen-cursor
move wins the frame).

Vertical hand travel (CursorMapper's filtered cursor y, virtual-canvas pixels) is accumulated
and converted to whole wheel notches; hand up = scroll up unless invert is set. Pose entry and
exit are both debounced so a one-frame misdetection neither starts nor ends a scroll.
"""

import logging
import math
from dataclasses import dataclass, field

from ..config_ui import ui
from ..cursor_mapper import calculate_dist
from ..intents import Intent
from .base import DiagValue, GestureConfigBase, GestureFrame

logger = logging.getLogger("mousekontrol")

# MediaPipe landmark indices per finger: (MCP knuckle, PIP joint, fingertip).
_INDEX = (5, 6, 8)
_MIDDLE = (9, 10, 12)
_RING = (13, 14, 16)
_PINKY = (17, 18, 20)

#: While scrolling, every pose condition is relaxed by this much (exit hysteresis): angles by
#: EXIT_SLACK_DEG degrees, the together ratio by EXIT_SLACK_RATIO times.
EXIT_SLACK_DEG = 15.0
EXIT_SLACK_RATIO = 1.15


@dataclass
class ScrollGestureConfig(GestureConfigBase):
    priority: int = 75
    # Finger features are hand-ANGLE-INVARIANT on purpose (tilting the hand toward the camera
    # foreshortened wrist->tip distances and broke the old ratios), then max_tilt_deg
    # deliberately limits how far the hand may tilt at all: finger
    # straightness is the 3D angle at the PIP joint, and "together" is fingertip spacing
    # relative to knuckle spacing (both foreshorten alike when the hand rotates).
    # index/middle PIP angle must be at least this (180 = straight)
    straight_min_deg: float = field(default=140.0, metadata=ui(
        "Index/middle straightness (deg)", min=100.0, max=175.0, step=1.0,
        help="The finger joint angle must be at least this"))
    # ring/pinky PIP angle must be at most this (curled)
    curl_max_deg: float = field(default=105.0, metadata=ui(
        "Ring/little finger curl (deg)", min=60.0, max=150.0, step=1.0,
        help="The finger joint angle must be at most this"))
    # index-tip/middle-tip distance / index-MCP/middle-MCP distance
    together_threshold: float = field(default=1.35, metadata=ui(
        "Finger spacing", min=0.8, max=2.5, step=0.05,
        help="Lower = index and middle fingers must be closer together"))
    # index and middle finger directions (knuckle -> tip) may diverge by at most this much (a V / spread is rejected)
    max_finger_angle_deg: float = field(default=15.0, metadata=ui(
        "Finger spread angle (deg)", min=5.0, max=45.0, step=1.0))
    # palm may tilt at most this far from facing the camera (user request: scroll only while the hand is parallel to the camera)
    max_tilt_deg: float = field(default=35.0, metadata=ui(
        "Maximum tilt (deg)", min=10.0, max=90.0, step=1.0,
        help="How far the palm may turn away from the camera"))
    # wrist->middle-fingertip may lean at most this far from straight up in the image (a sideways/horizontal hand is rejected)
    max_roll_deg: float = field(default=66.0, metadata=ui(
        "Maximum roll (deg)", min=20.0, max=120.0, step=1.0,
        help="Fingers must point up; a sideways hand is rejected"))
    enter_frames: int = field(default=2, metadata=ui(
        "Frames to start", min=1, max=8))
    exit_frames: int = field(default=2, metadata=ui(
        "Frames to stop", min=1, max=10))
    # 40 virtual-canvas pixels of hand travel per notch
    notches_per_pixel: float = field(default=0.025, metadata=ui(
        "Scroll speed", min=0.005, max=0.2, step=0.005,
        help="Wheel steps per pixel of hand movement"))
    # virtual-canvas px; cursor stays put after a scroll until the hand is this close again
    reengage_radius: float = field(default=300.0, metadata=ui(
        "Cursor re-engage radius (px)", min=0.0, max=800.0, step=10.0))
    # s; give up holding after this long
    reengage_timeout: float = field(default=0.8, metadata=ui(
        "Cursor hold time (s)", min=0.0, max=3.0, step=0.1))
    # hand up = scroll down, hand down = scroll up (user preference)
    invert: bool = field(default=True, metadata=ui(
        "Invert direction", help="On: hand up scrolls down"))

    def validate(self):
        from ..config import ConfigError

        if not (0 < self.curl_max_deg < self.straight_min_deg <= 180):
            raise ConfigError("gestures.scroll needs 0 < curl_max_deg < straight_min_deg <= 180")
        if not (0 < self.max_finger_angle_deg <= 90):
            raise ConfigError("gestures.scroll.max_finger_angle_deg must be within (0, 90]")
        if not (0 < self.max_roll_deg <= 180):
            raise ConfigError("gestures.scroll.max_roll_deg must be within (0, 180]")
        if not (0 < self.max_tilt_deg <= 90):
            raise ConfigError("gestures.scroll.max_tilt_deg must be within (0, 90]")
        if self.together_threshold <= 0:
            raise ConfigError("gestures.scroll.together_threshold must be > 0")
        if self.enter_frames < 1 or self.exit_frames < 1:
            raise ConfigError("gestures.scroll.enter_frames/exit_frames must be >= 1")
        if self.reengage_radius < 0 or self.reengage_timeout < 0:
            raise ConfigError("gestures.scroll.reengage_radius/reengage_timeout must be >= 0")
        if self.notches_per_pixel <= 0:
            raise ConfigError("gestures.scroll.notches_per_pixel must be > 0")


def _vec(a, b):
    return (a.x - b.x, a.y - b.y, a.z - b.z)


def _pip_angle(landmarks, finger):
    """3D angle in degrees at the PIP joint (MCP-PIP-tip): ~180 straight, small when curled."""
    mcp, pip, tip = finger
    u, v = _vec(landmarks[mcp], landmarks[pip]), _vec(landmarks[tip], landmarks[pip])
    nu = math.sqrt(sum(c * c for c in u))
    nv = math.sqrt(sum(c * c for c in v))
    if nu == 0 or nv == 0:
        return 0.0
    cos = max(-1.0, min(1.0, sum(a * b for a, b in zip(u, v)) / (nu * nv)))
    return math.degrees(math.acos(cos))


def _palm_tilt_deg(landmarks):
    """Angle in degrees between the palm's normal (wrist, index MCP, pinky MCP) and the camera
    axis: 0 = palm squarely facing (or turned away from) the camera, 90 = palm edge-on."""
    u, v = _vec(landmarks[5], landmarks[0]), _vec(landmarks[17], landmarks[0])
    n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    norm = math.sqrt(sum(c * c for c in n))
    if norm == 0:
        return 90.0
    return math.degrees(math.acos(min(1.0, abs(n[2]) / norm)))


def _roll_deg(landmarks):
    """Angle in degrees between image-up and the wrist->middle-fingertip direction (image y
    grows downward): 0 = fingers pointing straight up, 90 = hand horizontal."""
    dx = landmarks[12].x - landmarks[0].x
    dy = landmarks[0].y - landmarks[12].y
    if dx == 0 and dy == 0:
        return 180.0
    return abs(math.degrees(math.atan2(dx, dy)))


def _finger_divergence_deg(landmarks):
    """Angle in degrees between the index and middle finger directions (MCP -> tip): ~0 when
    the two fingers are pressed together and parallel, grows as they spread into a V."""
    u = _vec(landmarks[_INDEX[2]], landmarks[_INDEX[0]])
    v = _vec(landmarks[_MIDDLE[2]], landmarks[_MIDDLE[0]])
    nu = math.sqrt(sum(c * c for c in u))
    nv = math.sqrt(sum(c * c for c in v))
    if nu == 0 or nv == 0:
        return 180.0
    cos = max(-1.0, min(1.0, sum(a * b for a, b in zip(u, v)) / (nu * nv)))
    return math.degrees(math.acos(cos))


def _together_ratio(landmarks):
    knuckles = calculate_dist(landmarks[_INDEX[0]], landmarks[_MIDDLE[0]])
    return calculate_dist(landmarks[_INDEX[2]], landmarks[_MIDDLE[2]]) / knuckles if knuckles > 0 else 99.0


class ScrollGesture:
    name = "scroll"

    def __init__(self, cfg):
        self.cfg = cfg
        self.priority = cfg.priority
        self.is_scrolling = False
        self.lock_pos = None
        self._last_y = None
        self._accum = 0.0
        self._pose_frames = 0
        self._lost_frames = 0
        self._last_failed = []
        self._hold_pos = None
        self._hold_start = 0.0
        self._last_veto_log = -1e9

    def reset(self):
        self.is_scrolling = False
        self.lock_pos = None
        self._last_y = None
        self._accum = 0.0
        self._pose_frames = 0
        self._lost_frames = 0
        self._hold_pos = None

    @property
    def held_pointer(self):
        """Where the pointer is being kept, away from the hand; None when it follows the hand."""
        return self.lock_pos if self.is_scrolling else self._hold_pos

    def _failed_conditions(self, frame):
        """Names of the pose conditions currently failing (empty = pose present). Hysteresis:
        once scrolling, conditions are loosened (fingers must be CLEARLY wrong to end the
        scroll) because per-frame landmark jitter otherwise cuts scrolls short mid-motion."""
        lm = frame.landmarks
        slack_deg = EXIT_SLACK_DEG if self.is_scrolling else 0.0
        slack_ratio = EXIT_SLACK_RATIO if self.is_scrolling else 1.0
        failed = []
        if _pip_angle(lm, _INDEX) < self.cfg.straight_min_deg - slack_deg:
            failed.append("index")
        if _pip_angle(lm, _MIDDLE) < self.cfg.straight_min_deg - slack_deg:
            failed.append("middle")
        if _pip_angle(lm, _RING) > self.cfg.curl_max_deg + slack_deg:
            failed.append("ring")
        if _pip_angle(lm, _PINKY) > self.cfg.curl_max_deg + slack_deg:
            failed.append("pinky")
        if _together_ratio(lm) >= self.cfg.together_threshold * slack_ratio:
            failed.append("together")
        if _finger_divergence_deg(lm) > self.cfg.max_finger_angle_deg + slack_deg * 0.5:
            failed.append("spread")
        if _palm_tilt_deg(lm) > self.cfg.max_tilt_deg + slack_deg:
            failed.append("tilt")
        if _roll_deg(lm) > self.cfg.max_roll_deg + slack_deg:
            failed.append("roll")
        return failed

    def _hold_intents(self, frame):
        """Re-engage hold: after a scroll ends the cursor stays where the scroll started until
        the hand travels back within reengage_radius of it (or reengage_timeout passes).
        Without this the absolute hand->cursor mapping makes the cursor fling to wherever the
        hand ended up (user report 2026-10-03: "mouse flies to the other end of the screen")."""
        if self._hold_pos is None:
            return []
        near = (
            (frame.cursor[0] - self._hold_pos[0]) ** 2 + (frame.cursor[1] - self._hold_pos[1]) ** 2
            <= self.cfg.reengage_radius ** 2
        )
        if near or frame.timestamp - self._hold_start > self.cfg.reengage_timeout:
            logger.info(f"[{self.name}] Cursor released ({'hand back' if near else 'timeout'})")
            self._hold_pos = None
            return []
        return [Intent("move", *self._hold_pos)]

    def diagnostics(self, frame: GestureFrame):
        lm, c = frame.landmarks, self.cfg
        return {
            "index_angle": DiagValue(_pip_angle(lm, _INDEX), c.straight_min_deg, "min"),
            "middle_angle": DiagValue(_pip_angle(lm, _MIDDLE), c.straight_min_deg, "min"),
            "ring_angle": DiagValue(_pip_angle(lm, _RING), c.curl_max_deg, "max"),
            "pinky_angle": DiagValue(_pip_angle(lm, _PINKY), c.curl_max_deg, "max"),
            "together": DiagValue(_together_ratio(lm), c.together_threshold, "max"),
            "spread_deg": DiagValue(_finger_divergence_deg(lm), c.max_finger_angle_deg, "max"),
            "tilt_deg": DiagValue(_palm_tilt_deg(lm), c.max_tilt_deg, "max"),
            "roll_deg": DiagValue(_roll_deg(lm), c.max_roll_deg, "max"),
        }

    def evaluate(self, frame: GestureFrame):
        failed = self._failed_conditions(frame)
        self._last_failed = failed
        # Rate-limited visibility into "fingers are right but the hand orientation vetoed it"
        # (otherwise a too-tight tilt/roll limit looks like the gesture silently never fires).
        if failed and set(failed) <= {"tilt", "roll"} and not self.is_scrolling:
            if frame.timestamp - self._last_veto_log >= 1.0:
                self._last_veto_log = frame.timestamp
                lm = frame.landmarks
                logger.info(
                    f"[{self.name}] [DIAG] orientation veto {failed}: "
                    f"tilt={_palm_tilt_deg(lm):.0f} (max {self.cfg.max_tilt_deg:.0f}) "
                    f"roll={_roll_deg(lm):.0f} (max {self.cfg.max_roll_deg:.0f})"
                )
        if not failed:
            self._lost_frames = 0
            self._pose_frames += 1
            if not self.is_scrolling and self._pose_frames >= self.cfg.enter_frames:
                self.is_scrolling = True
                # Re-entering during a hold keeps the held cursor position, not the hand's.
                # The FILTERED cursor, where the user sees the pointer: the unfiltered one is ahead
                # of it while the hand moves (measured 20-110 px) and made the pointer hop.
                self.lock_pos = self._hold_pos or frame.cursor
                self._hold_pos = None
                self._last_y = frame.cursor[1]
                self._accum = 0.0
                lm = frame.landmarks
                logger.info(
                    f"[{self.name}] Scroll started [DIAG] together={_together_ratio(lm):.2f} "
                    f"idx={_pip_angle(lm, _INDEX):.0f} mid={_pip_angle(lm, _MIDDLE):.0f} "
                    f"ring={_pip_angle(lm, _RING):.0f} pinky={_pip_angle(lm, _PINKY):.0f} tilt={_palm_tilt_deg(lm):.0f} roll={_roll_deg(lm):.0f}"
                )
        else:
            self._pose_frames = 0
            if self.is_scrolling:
                self._lost_frames += 1
                if self._lost_frames >= self.cfg.exit_frames:
                    lm = frame.landmarks
                    logger.info(
                        f"[{self.name}] Scroll ended (last failing: {self._last_failed}) [DIAG] "
                        f"together={_together_ratio(lm):.2f} spread={_finger_divergence_deg(lm):.0f} idx={_pip_angle(lm, _INDEX):.0f} "
                        f"mid={_pip_angle(lm, _MIDDLE):.0f} ring={_pip_angle(lm, _RING):.0f} "
                        f"pinky={_pip_angle(lm, _PINKY):.0f} tilt={_palm_tilt_deg(lm):.0f} roll={_roll_deg(lm):.0f}"
                    )
                    hold = self.lock_pos
                    self.reset()
                    self._hold_pos, self._hold_start = hold, frame.timestamp
                    return self._hold_intents(frame)
                return [Intent("move", *self.lock_pos)]
            return self._hold_intents(frame)

        if not self.is_scrolling:
            return self._hold_intents(frame)

        y = frame.cursor[1]
        dy_up = self._last_y - y
        self._last_y = y
        self._accum += dy_up * self.cfg.notches_per_pixel * (-1 if self.cfg.invert else 1)
        notches = int(self._accum)
        self._accum -= notches
        intents = [Intent("move", *self.lock_pos)]
        if notches:
            intents.append(Intent("scroll", scroll_delta=notches))
        return intents

    def on_hand_lost(self):
        return []


GESTURE_CLASS = ScrollGesture
CONFIG_CLASS = ScrollGestureConfig
