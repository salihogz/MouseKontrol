"""cursor_mapper.py — ROI mapping, anti-teleport rejection, median outlier removal, OneEuro
smoothing. Owns cursor coordinates ONLY (Mimari İlke #5: Tracking/CursorMapper/Gesture never
merge — see the plan). Ported from mouse_logic.py (Faz 0), config now reads from MotionConfig
dataclass instead of a raw dict.
"""

import math
from collections import deque
from typing import NamedTuple

from .filters import OneEuroFilter


def calculate_dist(p1, p2):
    """3D-weighted Euclidean distance between two landmark-like objects with .x/.y/.z."""
    return math.sqrt((p1.x - p2.x) ** 2 + (p1.y - p2.y) ** 2 + (abs(p1.z - p2.z) * 2) ** 2)


class Point(NamedTuple):
    x: float
    y: float
    z: float


def square_landmarks(landmarks, width, height):
    """Landmarks with y rescaled to x's unit (image widths). MediaPipe normalizes x by the image
    width and y by its height, so on a 640x480 frame the same pinch measured 0.19 with the hand
    upright and 0.33 with it sideways; after this, distances and angles do not depend on roll."""
    scale = height / width
    return [Point(p.x, p.y * scale, p.z) for p in landmarks]


#: Fingertips the gestures measure: thumb, index, middle, ring.
_TIPS = (4, 8, 12, 16)


def edge_margin(landmarks) -> float:
    """Distance of the outermost fingertip to the nearest image edge (normalized). Negative =
    a tip is outside the camera image, where MediaPipe only guesses its position."""
    return min(min(p.x, p.y, 1 - p.x, 1 - p.y) for p in (landmarks[i] for i in _TIPS))


class CursorMapper:
    """Maps the hand position to virtual-canvas pixels and smooths it."""

    def __init__(self, motion_cfg, screen_w, screen_h):
        self.cfg = motion_cfg
        self.screen_w, self.screen_h = screen_w, screen_h
        self.filter_x = OneEuroFilter(freq=30, mincutoff=motion_cfg.min_cutoff, beta=motion_cfg.smooth_beta)
        self.filter_y = OneEuroFilter(freq=30, mincutoff=motion_cfg.min_cutoff, beta=motion_cfg.smooth_beta)
        self.x_history = deque(maxlen=5)
        self.y_history = deque(maxlen=5)
        self.last_stable_x, self.last_stable_y = screen_w // 2, screen_h // 2
        self.jump_count = 0
        self._pending = None   # last rejected jump target
        self._swiping = False  # a jump was confirmed as real motion and is still going on
        self.is_first_frame = True

    def _is_swipe(self, x, y):
        """True if a jump is a fast hand rather than a misdetection: the target keeps moving the
        way it jumped. A misdetection comes back or stays put, so it still has to persist for
        max_jump_frames. Without this a fast swipe froze and teleported every few frames."""
        sx, sy = self.last_stable_x, self.last_stable_y
        if self._swiping:
            px, py = self._swipe_dir
            return (x - sx) / self.screen_w * px + (y - sy) / self.screen_h * py > 0
        if self._pending is None:
            return False
        px, py = (self._pending[0] - sx) / self.screen_w, (self._pending[1] - sy) / self.screen_h
        jump = math.hypot(px, py)
        progress = ((x - self._pending[0]) / self.screen_w * px
                    + (y - self._pending[1]) / self.screen_h * py) / jump
        self._swipe_dir = (px, py)
        return progress > 0.25 * self.cfg.max_delta

    def reset(self):
        self.is_first_frame = True
        self.jump_count = 0
        self._pending, self._swiping = None, False
        self.x_history.clear()
        self.y_history.clear()
        # The filters must restart too: during the 2 warm-up frames process() returns raw
        # coordinates without feeding them, so a surviving x_prev is the PRE-loss position and
        # surfaces as a stale prev_cursor -- a hand returning already pinching then blended
        # its click-lock toward the old spot and started a spurious drag.
        self.filter_x.reset()
        self.filter_y.reset()

    def process(self, mcp_x, mcp_y, fps):
        """Returns (filtered_x, filtered_y, raw_x, raw_y)."""
        mx, my = self.cfg.roi_margin_x, self.cfg.roi_margin_y
        raw_nx = max(0, min(1, (mcp_x - mx) / (1 - 2 * mx)))
        raw_ny = max(0, min(1, (mcp_y - my) / (1 - 2 * my)))
        target_x, target_y = raw_nx * self.screen_w, raw_ny * self.screen_h

        if self.is_first_frame:
            self.last_stable_x, self.last_stable_y = target_x, target_y
            self.is_first_frame = False

        dx = abs(target_x - self.last_stable_x) / self.screen_w
        dy = abs(target_y - self.last_stable_y) / self.screen_h

        if dx > self.cfg.max_delta or dy > self.cfg.max_delta:
            self.jump_count += 1
            if self._is_swipe(target_x, target_y):
                self.last_stable_x, self.last_stable_y = target_x, target_y
                self.jump_count, self._pending, self._swiping = 0, None, True
            elif self.jump_count < self.cfg.max_jump_frames:
                self._pending, self._swiping = (target_x, target_y), False
                target_x, target_y = self.last_stable_x, self.last_stable_y
            else:
                self.last_stable_x, self.last_stable_y = target_x, target_y
                self.jump_count, self._pending, self._swiping = 0, None, False
        else:
            self.last_stable_x, self.last_stable_y = target_x, target_y
            self.jump_count, self._pending, self._swiping = 0, None, False

        self.x_history.append(target_x)
        self.y_history.append(target_y)

        if len(self.x_history) < 3:
            return target_x, target_y, target_x, target_y

        tx = sorted(self.x_history)[len(self.x_history) // 2]
        ty = sorted(self.y_history)[len(self.y_history) // 2]
        return self.filter_x(tx, freq=fps), self.filter_y(ty, freq=fps), target_x, target_y
