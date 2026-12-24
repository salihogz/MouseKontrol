"""Test rig: the real Daemon.run() loop, gestures and CursorMapper, driven by scripted hands.
Only the camera, the hand model and the mouse device are replaced. Not a test module itself."""
import logging
from unittest.mock import patch

import numpy as np

from mousekontrol.capture import CaptureState, Frame, FrameBufferStats
from mousekontrol.config import Config
from mousekontrol.cursor_mapper import Point, calculate_dist
from mousekontrol.daemon import Daemon
from mousekontrol.input_backend import PointerBackend
from mousekontrol.tracking import RawDetection

#: A step in which the camera delivers no frame within the stale-frame timeout.
STALL = "stall"

CANVAS = (1920, 1080)


def hand(x=0.5, y=0.5, pose="open", pinch=None, ring=None, size=0.2):
    """21 landmarks of an upright hand whose middle knuckle (the cursor point) is at x, y.
    `pinch`/`ring`: thumb distance of the index/ring tip, in hand sizes. pose="scroll": index and
    middle together, the others curled; pose="curled_middle": the middle finger folded."""
    def at(dx, dy):
        return Point(x + dx * size, y + dy * size, 0.0)

    lm = [None] * 21
    lm[0], lm[1], lm[2], lm[3], lm[4] = at(0, 1), at(-.35, .75), at(-.55, .5), at(-.7, .2), at(-.8, -.1)
    for knuckle, dx in {5: -.25, 9: 0, 13: .22, 17: .42}.items():
        lm[knuckle] = at(dx, .1 if knuckle == 17 else 0)
        lm[knuckle + 1], lm[knuckle + 2], lm[knuckle + 3] = at(dx, -.45), at(dx, -.7), at(dx, -.95)
        if pose == "scroll" and knuckle >= 13:
            lm[knuckle + 1], lm[knuckle + 2], lm[knuckle + 3] = at(dx, -.4), at(dx, -.1), at(dx + .02, .1)
    if pose == "scroll":
        lm[8], lm[12] = at(-.12, -.95), at(.02, -1.0)
    if pose == "curled_middle":
        lm[11], lm[12] = at(0, 0), at(0, .2)
    if pinch is not None:
        lm[8], lm[4] = at(-.5, -.5), at(-.5 - pinch, -.5)
    if ring is not None:
        lm[16] = Point(lm[4].x + ring * size, lm[4].y, 0.0)
    return lm


class RecordingBackend(PointerBackend):
    """`events` holds (step, kind, ...); `failures` makes that many button writes raise."""

    def __init__(self, cfg):
        super().__init__(cfg)
        self._move_settle_delay_s = self._click_hold_delay_s = 0
        self.events, self.step, self.failures, self.held = [], -1, 0, set()

    def create(self):
        pass

    def _move(self, nx, ny):
        self.events.append((self.step, "move", round(nx * CANVAS[0]), round(ny * CANVAS[1])))

    def _button(self, button, down):
        if self.failures > 0:
            self.failures -= 1
            raise OSError("simulated write failure")
        (self.held.add if down else self.held.discard)(button)
        self.events.append((self.step, "down" if down else "up", button))

    def _wheel(self, delta):
        self.events.append((self.step, "wheel", delta))


def fixed_config():
    """Every threshold these tests depend on, pinned: re-tuned defaults must not break them."""
    cfg = Config()
    cfg.input.virtual_width, cfg.input.virtual_height = CANVAS
    cfg.daemon.start_active = True
    cfg.control.enabled = False
    cfg.tracking.aspect_correction = False
    m = cfg.motion
    m.roi_margin_x, m.roi_margin_y = 0.32, 0.36
    m.max_delta, m.max_jump_frames, m.min_cutoff, m.smooth_beta = 0.3, 3, 1.5, 0.05
    p = cfg.gestures["pinch_click"]
    p.click_enter_threshold, p.click_exit_threshold, p.precision_threshold = 0.24, 0.32, 0.42
    p.drag_hold_time, p.drag_min_hold_time, p.drag_dist_threshold = 0.4, 0.25, 15.0
    p.release_debounce_frames = 2
    r = cfg.gestures["right_click"]
    r.click_enter_threshold, r.click_exit_threshold = 0.24, 0.32
    r.release_debounce_frames, r.max_hold_time, r.ring_curl_min = 2, 1.0, 0.75
    s = cfg.gestures["scroll"]
    s.enter_frames, s.exit_frames, s.notches_per_pixel, s.invert = 2, 2, 0.02, False
    s.reengage_radius, s.reengage_timeout = 150.0, 0.8
    return cfg


class Rig:
    def __init__(self, config=None, sink=None):
        self.config = config or fixed_config()
        self.sink = sink
        self.dt = 1 / 30       # time between two camera frames
        self.capture_state = CaptureState.RUNNING
        self.detect_calls = 0
        self.images = []       # what the hand model was given
        self.image = np.zeros((48, 64, 3), np.uint8)
        logger = logging.getLogger("mousekontrol.test_rig")
        logger.disabled = True
        with patch("mousekontrol.daemon.setup_logging", return_value=logger), \
                patch("mousekontrol.daemon.create_backend", RecordingBackend), \
                patch("mousekontrol.daemon.HandTracker", return_value=self):
            self.daemon = Daemon(self.config, preview_sink=sink)
        self.backend = self.daemon.backend

    # --- hand model
    def detect(self, image):
        self.detect_calls += 1
        self.images.append(image)
        if isinstance(self._hand, Exception):
            raise self._hand
        if self._hand is None:
            return None
        return RawDetection(self._hand, calculate_dist(self._hand[0], self._hand[9]))

    def close(self):
        pass

    # --- run
    def run(self, *groups):
        """Plays the steps (each group: one step or a list of them) and returns the events up to
        the end of the script; the shutdown that follows is not included. A step is landmarks,
        None (no hand), an exception (the hand model raises it), STALL, or a function to call."""
        steps = [s for g in groups
                 for s in (g if isinstance(g, list) and not isinstance(g[0], Point) else [g])]
        position, now = [0], [10.0]
        self.events_at_end = None

        def get(seq, timeout=None):
            while position[0] < len(steps):
                step = steps[position[0]]
                self.backend.step = position[0]
                position[0] += 1
                if callable(step):
                    step()
                    continue
                if step is STALL:
                    now[0] += 0.5
                    return None, seq
                now[0] += self.dt
                self._hand = step
                return Frame(self.image, int(now[0] * 1e9), 1), seq + 1
            if self.events_at_end is None:
                self.events_at_end = list(self.backend.events)
                self.held_at_end = set(self.backend.held)
            self.daemon.cmd_queue.put("shutdown")
            return None, seq

        with patch("mousekontrol.daemon.CameraCapture") as capture:
            capture.return_value.state = self.capture_state
            capture.return_value.buffer.get.side_effect = get
            capture.return_value.buffer.stats.return_value = FrameBufferStats(1, 1, 0)
            self.daemon.run()
        return self.events_at_end


def buttons(events):
    return [(e[1], e[2]) for e in events if e[1] in ("down", "up")]


def moves(events):
    return [e[2:] for e in events if e[1] == "move"]


def position_at(events, kind):
    """Pointer position at the first `kind` ("down"/"up") event."""
    index = next(i for i, e in enumerate(events) if e[1] == kind)
    return moves(events[:index])[-1]
