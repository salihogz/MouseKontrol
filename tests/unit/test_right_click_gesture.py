"""Faz 6: gestures/right_click.py unit tests."""
import unittest
from dataclasses import dataclass

from mousekontrol.gestures.base import GestureFrame
from mousekontrol.gestures.right_click import RightClickGesture, RightClickGestureConfig


@dataclass
class Landmark:
    x: float
    y: float
    z: float = 0.0


def make_frame(ratio, now, raw=(100.0, 100.0), index_ext=True, middle_ext=True, ring_pip_y=0.1):
    """thumb tip at origin, ring tip at distance `ratio` along x, hand_size=1."""
    lm = [Landmark(0, 0, 0) for _ in range(17)]
    lm[16] = Landmark(ratio, 0, 0)
    lm[14] = Landmark(0, ring_pip_y, 0)   # ring PIP; ring reach = ratio / ring_pip_y
    lm[6] = Landmark(0, 0.5, 0)
    lm[8] = Landmark(0, 1.0 if index_ext else 0.1, 0)
    lm[10] = Landmark(0, 0.5, 0)
    lm[12] = Landmark(0, 1.0 if middle_ext else 0.1, 0)
    return GestureFrame(landmarks=lm, hand_size=1.0, cursor=raw, timestamp=now)


class TestRightClickGesture(unittest.TestCase):
    def setUp(self):
        self.g = RightClickGesture(RightClickGestureConfig(
            click_enter_threshold=0.27, click_exit_threshold=0.35,
            release_debounce_frames=2, max_hold_time=1.0))

    def test_open_hand_emits_nothing(self):
        self.assertEqual(self.g.evaluate(make_frame(0.8, 0.0)), [])

    def test_pinch_freezes_cursor_at_lock_pos(self):
        intents = self.g.evaluate(make_frame(0.2, 0.0, raw=(100, 100)))
        self.assertEqual([(i.kind, i.x, i.y) for i in intents], [("move", 100, 100)])
        intents = self.g.evaluate(make_frame(0.2, 0.1, raw=(150, 150)))
        self.assertEqual([(i.kind, i.x, i.y) for i in intents], [("move", 100, 100)])

    def test_quick_release_emits_right_click_at_lock_pos(self):
        self.g.evaluate(make_frame(0.2, 0.0, raw=(100, 100)))
        self.g.evaluate(make_frame(0.5, 0.1, raw=(120, 120)))  # debounce frame 1, still pinched
        intents = self.g.evaluate(make_frame(0.5, 0.2, raw=(130, 130)))
        self.assertEqual(len(intents), 1)
        self.assertEqual((intents[0].kind, intents[0].x, intents[0].y, intents[0].button),
                         ("click", 100, 100, "right"))

    def test_long_hold_cancels_click(self):
        self.g.evaluate(make_frame(0.2, 0.0))
        self.g.evaluate(make_frame(0.5, 2.0))
        self.assertEqual(self.g.evaluate(make_frame(0.5, 2.1)), [])

    def test_fist_is_rejected(self):
        self.assertEqual(self.g.evaluate(make_frame(0.1, 0.0, middle_ext=False)), [])
        self.assertEqual(self.g.evaluate(make_frame(0.1, 0.1, index_ext=False)), [])
        self.assertFalse(self.g.is_click_state)

    def test_tucked_ring_scroll_pose_is_rejected(self):
        self.assertEqual(self.g.evaluate(make_frame(0.2, 0.0, ring_pip_y=1.0)), [])
        self.assertFalse(self.g.is_click_state)

    def test_reset_clears_state_without_click(self):
        self.g.evaluate(make_frame(0.2, 0.0))
        self.g.reset()
        self.assertEqual(self.g.evaluate(make_frame(0.8, 0.1)), [])

    def test_on_hand_lost_emits_nothing(self):
        self.g.evaluate(make_frame(0.2, 0.0))
        self.assertEqual(self.g.on_hand_lost(), [])

    def test_validate(self):
        from mousekontrol.config import ConfigError
        with self.assertRaises(ConfigError):
            RightClickGestureConfig(click_enter_threshold=0.3, click_exit_threshold=0.2).validate()

    def test_diagnostics_ring_ratio_and_reach(self):
        diag = self.g.diagnostics(make_frame(0.2, 0.0))
        self.assertTrue(diag["ring_pinch_ratio"].ok)
        self.assertTrue(diag["ring_reach"].ok)
        tucked = self.g.diagnostics(make_frame(0.2, 0.0, ring_pip_y=1.0))
        self.assertFalse(tucked["ring_reach"].ok)


if __name__ == "__main__":
    unittest.main()
