"""Faz 6: gestures/scroll.py unit tests."""
import unittest
from dataclasses import dataclass

from mousekontrol.gestures.base import GestureFrame
from mousekontrol.gestures.scroll import ScrollGesture, ScrollGestureConfig


@dataclass
class Landmark:
    x: float
    y: float
    z: float = 0.0


def make_frame(cursor_y=500.0, now=0.0, ring_ext=False, pinky_ext=False, gap=0.05,
               index_ext=True, middle_ext=True, cursor_x=5.0):
    """Knuckles (MCP) of index/middle are 0.2 apart; PIP/tip x is `gap` apart for the
    fingertips. Straight finger = MCP, PIP, tip collinear (angle ~180); curled = tip folded
    back toward the MCP (angle ~0)."""
    lm = [Landmark(0, 0, 0) for _ in range(21)]

    def finger(idx, mcp_x, tip_x, extended):
        mcp, pip, tip = idx
        lm[mcp] = Landmark(mcp_x, 0.2)
        lm[pip] = Landmark(tip_x, 0.5)
        lm[tip] = Landmark(tip_x, 1.0 if extended else 0.25)

    finger((5, 6, 8), 0.0, 0.0, index_ext)
    finger((9, 10, 12), 0.2, gap, middle_ext)
    finger((13, 14, 16), 0.4, 0.4, ring_ext)
    finger((17, 18, 20), 0.6, 0.6, pinky_ext)
    for p in lm:   # image coordinates: y grows downward, so fingers pointing up have smaller y
        p.y = -p.y
    return GestureFrame(landmarks=lm, hand_size=1.0, cursor=(cursor_x, cursor_y), timestamp=now)


class TestScrollGesture(unittest.TestCase):
    def setUp(self):
        self.g = ScrollGesture(ScrollGestureConfig(
            enter_frames=2, exit_frames=2, notches_per_pixel=0.1, together_threshold=1.35,
            invert=False, reengage_radius=150.0, reengage_timeout=2.0))

    def _enter(self, y=500.0):
        self.g.evaluate(make_frame(y))
        return self.g.evaluate(make_frame(y))

    def test_open_hand_emits_nothing(self):
        self.assertEqual(self.g.evaluate(make_frame(ring_ext=True, pinky_ext=True)), [])

    def test_pose_needs_enter_frames(self):
        self.assertEqual(self.g.evaluate(make_frame()), [])
        self.assertFalse(self.g.is_scrolling)
        self._enter()
        self.assertTrue(self.g.is_scrolling)

    def test_hand_up_scrolls_up_and_freezes_cursor(self):
        self._enter(500)
        intents = self.g.evaluate(make_frame(450, cursor_x=300.0))   # 50px up -> 5 notches
        self.assertEqual(intents[0].kind, "move")
        self.assertEqual((intents[0].x, intents[0].y), (5.0, 500.0))
        self.assertEqual([(i.kind, i.scroll_delta) for i in intents[1:]], [("scroll", 5)])

    def test_hand_down_scrolls_down(self):
        self._enter(500)
        intents = self.g.evaluate(make_frame(540))
        self.assertEqual(intents[1].scroll_delta, -4)

    def test_invert(self):
        g = ScrollGesture(ScrollGestureConfig(enter_frames=1, notches_per_pixel=0.1, invert=True))
        g.evaluate(make_frame(500))
        intents = g.evaluate(make_frame(450))
        self.assertEqual(intents[1].scroll_delta, -5)

    def test_sub_notch_movement_accumulates(self):
        self._enter(500)
        a = self.g.evaluate(make_frame(496))   # 0.4 notch
        b = self.g.evaluate(make_frame(492))   # 0.8
        c = self.g.evaluate(make_frame(488))   # 1.2 -> 1 notch
        self.assertEqual(len(a), 1)
        self.assertEqual(len(b), 1)
        self.assertEqual(c[1].scroll_delta, 1)

    def test_extra_fingers_or_apart_reject_pose(self):
        for kw in ({"ring_ext": True}, {"pinky_ext": True}, {"gap": 0.9},
                   {"index_ext": False}, {"middle_ext": False}):
            g = ScrollGesture(ScrollGestureConfig(enter_frames=1))
            self.assertEqual(g.evaluate(make_frame(**kw)), [], kw)
            self.assertFalse(g.is_scrolling, kw)

    def test_exit_is_debounced(self):
        self._enter()
        self.g.evaluate(make_frame(ring_ext=True))
        self.assertTrue(self.g.is_scrolling)
        self.g.evaluate(make_frame(ring_ext=True))
        self.assertFalse(self.g.is_scrolling)

    def _end_scroll(self, y=500.0, now=0.0):
        self._enter(y)
        out = []
        for i in range(2):
            out = self.g.evaluate(make_frame(y, now + i * 0.03, ring_ext=True, cursor_x=300.0))
        return out

    def test_cursor_held_after_scroll_until_hand_returns(self):
        self._enter(500)
        out = self._end_scroll(500)
        self.assertEqual([(i.kind, i.x, i.y) for i in out], [("move", 5.0, 500.0)])
        far = self.g.evaluate(make_frame(900, 1.0, ring_ext=True))
        self.assertEqual((far[0].x, far[0].y), (5.0, 500.0))
        # hand comes back near the held cursor (cursor coords are (5, y)): released
        near = self.g.evaluate(make_frame(450, 1.1, ring_ext=True))
        self.assertEqual(near, [])
        self.assertIsNone(self.g._hold_pos)

    def test_hold_times_out(self):
        self._enter(500)
        self._end_scroll(500, now=0.0)
        out = self.g.evaluate(make_frame(900, 5.0, ring_ext=True))
        self.assertEqual(out, [])

    def test_exit_debounce_frames_keep_cursor_frozen(self):
        self._enter(500)
        out = self.g.evaluate(make_frame(500, 0.5, ring_ext=True, cursor_x=300.0))
        self.assertEqual([(i.kind, i.x, i.y) for i in out], [("move", 5.0, 500.0)])

    def test_reentering_during_hold_keeps_held_position(self):
        self._enter(500)
        self._end_scroll(500)
        self.g.evaluate(make_frame(900, 0.5, cursor_x=700.0))
        out = self.g.evaluate(make_frame(900, 0.55, cursor_x=700.0))
        self.assertTrue(self.g.is_scrolling)
        self.assertEqual((out[0].x, out[0].y), (5.0, 500.0))

    def _tilted_frame(self, deg):
        import math
        frame = make_frame()
        c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        for p in frame.landmarks:   # rotate about the x axis: tilts the palm toward the camera
            p.y, p.z = p.y * c, p.y * s
        return frame

    def test_pose_accepted_when_hand_nearly_parallel_to_camera(self):
        g = ScrollGesture(ScrollGestureConfig(enter_frames=1, max_tilt_deg=35))
        g.evaluate(self._tilted_frame(20))
        self.assertTrue(g.is_scrolling)

    def test_pose_rejected_when_hand_tilted_toward_camera(self):
        g = ScrollGesture(ScrollGestureConfig(enter_frames=1, max_tilt_deg=35))
        g.evaluate(self._tilted_frame(65))
        self.assertFalse(g.is_scrolling)
        self.assertIn("tilt", g._last_failed)

    def test_sideways_hand_is_rejected(self):
        """Hand turned ~90 degrees in the image plane (fingers pointing sideways)."""
        frame = make_frame()
        for p in frame.landmarks:
            p.x, p.y = p.y, p.x
        g = ScrollGesture(ScrollGestureConfig(enter_frames=1, max_roll_deg=60))
        g.evaluate(frame)
        self.assertFalse(g.is_scrolling)
        self.assertIn("roll", g._last_failed)

    def test_upright_hand_slightly_leaning_is_accepted(self):
        import math
        frame = make_frame()
        c, s = math.cos(math.radians(20)), math.sin(math.radians(20))
        for p in frame.landmarks:   # rotate 20 degrees in the image plane
            p.x, p.y = p.x * c - p.y * s, p.x * s + p.y * c
        g = ScrollGesture(ScrollGestureConfig(enter_frames=1, max_roll_deg=60))
        g.evaluate(frame)
        self.assertTrue(g.is_scrolling)

    def test_spread_fingers_rejected_by_divergence_angle(self):
        frame = make_frame()
        frame.landmarks[12].x -= 0.12   # fan the middle fingertip away from the index; knuckle ratio still passes
        g = ScrollGesture(ScrollGestureConfig(enter_frames=1, together_threshold=3.0,
                                              max_finger_angle_deg=15))
        g.evaluate(frame)
        self.assertFalse(g.is_scrolling)
        self.assertIn("spread", g._last_failed)

    def test_reset_and_hand_lost(self):
        self._enter()
        self.assertEqual(self.g.on_hand_lost(), [])
        self.g.reset()
        self.assertFalse(self.g.is_scrolling)

    def test_validate(self):
        from mousekontrol.config import ConfigError
        with self.assertRaises(ConfigError):
            ScrollGestureConfig(notches_per_pixel=0).validate()

    def test_diagnostics_all_ok_in_pose(self):
        diag = self.g.diagnostics(make_frame())
        self.assertEqual(set(diag), {
            "index_angle", "middle_angle", "ring_angle", "pinky_angle",
            "together", "spread_deg", "tilt_deg", "roll_deg"})
        self.assertTrue(all(v.ok for v in diag.values()), diag)

    def test_diagnostics_flags_the_failing_measure_and_has_no_side_effects(self):
        diag = self.g.diagnostics(make_frame(ring_ext=True))
        self.assertFalse(diag["ring_angle"].ok)
        self.assertEqual(diag["ring_angle"].kind, "max")
        self.assertFalse(self.g.is_scrolling)
        self.assertEqual(self.g._pose_frames, 0)


if __name__ == "__main__":
    unittest.main()
