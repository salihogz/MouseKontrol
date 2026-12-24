"""Faz 1: gestures/pinch_click.py unit tests (moved/adapted from Faz 0's
tests/unit/test_mouse_logic.py TestPinchClickStateMachine, now exercised through the
Gesture protocol's evaluate()/on_hand_lost() instead of the Faz-0-only decide() method).
"""
import unittest
from dataclasses import dataclass

from mousekontrol.gestures.pinch_click import PinchClickGestureConfig
from mousekontrol.gestures.base import GestureFrame
from mousekontrol.gestures.pinch_click import PinchClickGesture


@dataclass
class Landmark:
    x: float
    y: float
    z: float = 0.0


def make_frame(ratio, cursor, now, middle_extended=True):
    """landmarks[4]=thumb tip at origin, landmarks[8]=index tip at distance `ratio` along x,
    hand_size=1.0 -> calculate_dist(index, thumb) / hand_size == ratio exactly.

    landmarks[0]=wrist, landmarks[10]=middle PIP, landmarks[12]=middle tip, positioned along
    y so middle_extended controls whether the tip is farther from the wrist than the PIP
    (extended, the default -- matches a real pinch) or closer (curled, simulates a fist)."""
    landmarks = [Landmark(0, 0, 0) for _ in range(13)]
    landmarks[4] = Landmark(0, 0, 0)
    landmarks[8] = Landmark(ratio, 0, 0)
    landmarks[0] = Landmark(0, 0, 0)     # wrist
    landmarks[10] = Landmark(0, 0.5, 0)  # middle PIP
    landmarks[12] = Landmark(0, 1.0 if middle_extended else 0.1, 0)  # middle tip
    return GestureFrame(
        landmarks=landmarks,
        hand_size=1.0,
        cursor=cursor,
        timestamp=now,
    )


class TestPinchClickGesture(unittest.TestCase):
    def setUp(self):
        # Explicit thresholds, NOT PinchClickGestureConfig()'s dataclass defaults: this test
        # file's ratio literals (0.20/0.30/0.40 etc.) are written assuming these exact
        # numbers. Production defaults get re-tuned based on real-world feel (see config.py's
        # MotionConfig/PinchClickGestureConfig comments) independently of what these tests
        # exercise -- decoupling the two means a tuning change never silently breaks a test.
        self.cfg = PinchClickGestureConfig(
            click_enter_threshold=0.27,
            click_exit_threshold=0.35,
            precision_threshold=0.42,
            drag_hold_time=0.4,
            drag_min_hold_time=0.0,  # grace off here; TestDragGrace covers it
            drag_dist_threshold=15.0,
            release_debounce_frames=2,
        )
        self.g = PinchClickGesture(self.cfg)

    def test_hysteresis_enters_click_state_below_enter_threshold(self):
        self.assertFalse(self.g.is_click_state)
        self.g._update_hysteresis(0.20)
        self.assertTrue(self.g.is_click_state)

    def test_hysteresis_stays_in_click_state_within_dead_zone(self):
        self.g._update_hysteresis(0.20)
        self.g._update_hysteresis(0.30)
        self.assertTrue(self.g.is_click_state)

    def test_hysteresis_release_requires_debounce_frames(self):
        self.g._update_hysteresis(0.20)
        self.g._update_hysteresis(0.40)
        self.assertTrue(self.g.is_click_state, "should not release on first exceeding frame")
        self.g._update_hysteresis(0.40)
        self.assertFalse(self.g.is_click_state)

    def test_hysteresis_debounce_resets_if_ratio_dips_back(self):
        self.g._update_hysteresis(0.20)
        self.g._update_hysteresis(0.40)
        self.g._update_hysteresis(0.20)
        self.assertEqual(self.g.release_frame_count, 0)
        self.g._update_hysteresis(0.40)
        self.assertTrue(self.g.is_click_state)

    def test_quick_click_when_pinch_releases_before_drag_threshold(self):
        now = 1000.0
        f1 = make_frame(0.20, (500, 400), now)
        intents1 = self.g.evaluate(f1)
        self.assertEqual(self.g.click_lock_pos, (500, 400))
        self.assertEqual([i.kind for i in intents1], ["move"])

        f_debounce = make_frame(0.40, (500, 400), now + 0.05)
        intents_debounce = self.g.evaluate(f_debounce)
        self.assertTrue(self.g.is_click_state, "first exceeding frame should not release yet")
        self.assertEqual([i.kind for i in intents_debounce], ["move"])

        f2 = make_frame(0.40, (500, 400), now + 0.1)
        intents2 = self.g.evaluate(f2)
        self.assertEqual([i.kind for i in intents2], ["click"])
        self.assertEqual((intents2[0].x, intents2[0].y), (500, 400))
        self.assertIsNone(self.g.click_lock_pos)

    def test_drag_starts_after_hold_time_threshold(self):
        now = 2000.0
        self.g.evaluate(make_frame(0.20, (100, 100), now))
        d = self.g.evaluate(make_frame(0.20, (100, 100), now + 0.5))
        self.assertTrue(self.g.is_dragging)
        self.assertEqual([i.kind for i in d], ["move", "button_down", "move"])

    def test_drag_starts_after_distance_threshold_even_before_hold_time(self):
        now = 3000.0
        self.g.evaluate(make_frame(0.20, (100, 100), now))
        d = self.g.evaluate(make_frame(0.20, (200, 100), now + 0.05))
        self.assertTrue(self.g.is_dragging)
        self.assertEqual([i.kind for i in d], ["move", "button_down", "move"])

    def test_drag_release_on_pinch_open(self):
        now = 4000.0
        self.g.evaluate(make_frame(0.20, (100, 100), now))
        self.g.evaluate(make_frame(0.20, (200, 100), now + 0.05))
        self.assertTrue(self.g.is_dragging)
        self.g.evaluate(make_frame(0.40, (250, 100), now + 0.10))
        d = self.g.evaluate(make_frame(0.40, (250, 100), now + 0.15))
        self.assertFalse(self.g.is_dragging)
        self.assertEqual([i.kind for i in d], ["move", "button_up"])

    def test_on_hand_lost_releases_drag_button(self):
        now = 5000.0
        self.g.evaluate(make_frame(0.20, (0, 0), now))
        self.g.evaluate(make_frame(0.20, (100, 0), now + 0.05))
        self.assertTrue(self.g.is_dragging)
        intents = self.g.on_hand_lost()
        self.assertEqual([i.kind for i in intents], ["button_up"])
        self.assertFalse(self.g.is_dragging)

    def test_on_hand_lost_does_not_reset_click_state_known_quirk(self):
        now = 6000.0
        self.g.evaluate(make_frame(0.20, (10, 10), now))
        self.assertTrue(self.g.is_click_state)
        self.assertIsNotNone(self.g.click_lock_pos)
        self.g.on_hand_lost()
        self.assertTrue(self.g.is_click_state, "quirk: hand loss does not clear is_click_state")
        self.assertIsNotNone(self.g.click_lock_pos, "quirk: hand loss does not clear click_lock_pos")

    def test_fist_does_not_trigger_click_state(self):
        """Real-world bug found 2026-08-15: closing the whole hand (fist) also brings index
        tip and thumb tip close together, since all fingers curl toward the palm -- must not
        be mistaken for a deliberate index-thumb pinch."""
        now = 9000.0
        frame = make_frame(0.10, (10, 10), now, middle_extended=False)
        self.g.evaluate(frame)
        self.assertFalse(self.g.is_click_state, "a fist must not enter click state")
        self.assertIsNone(self.g.click_lock_pos)

    def test_fist_does_not_release_a_lock_into_a_click(self):
        """A fist held across multiple frames must never accumulate into a lock/click either."""
        now = 9100.0
        for i in range(3):
            frame = make_frame(0.10, (10, 10), now + i * 0.05, middle_extended=False)
            intents = self.g.evaluate(frame)
        self.assertEqual([i.kind for i in intents], ["move"])
        self.assertFalse(self.g.is_click_state)

    def test_real_pinch_still_works_with_middle_finger_extended(self):
        """Regression guard: the fist-rejection check must not break genuine pinches."""
        now = 9200.0
        frame = make_frame(0.10, (10, 10), now, middle_extended=True)
        self.g.evaluate(frame)
        self.assertTrue(self.g.is_click_state)
        self.assertIsNotNone(self.g.click_lock_pos)

    def test_diagnostic_ratio_log_emitted_every_interval_frames(self):
        """See PinchClickGesture._DIAG_INTERVAL_FRAMES docstring: periodic [DIAG] ratio-range
        logging added so threshold tuning can be data-driven instead of guesswork."""
        now = 10000.0
        n = self.g._DIAG_INTERVAL_FRAMES
        with self.assertLogs("mousekontrol", level="INFO") as captured:
            for i in range(n):
                self.g.evaluate(make_frame(0.50, (0, 0), now + i * 0.01))
        diag_lines = [line for line in captured.output if "[DIAG]" in line]
        self.assertEqual(len(diag_lines), 1)
        self.assertIn("min=0.500", diag_lines[0])
        self.assertIn("max=0.500", diag_lines[0])
        # Counters reset after emitting.
        self.assertEqual(self.g._diag_frame_count, 0)
        self.assertIsNone(self.g._diag_min_ratio)

    def test_diagnostic_log_reports_the_edge_margin_of_its_own_window_only(self):
        n = self.g._DIAG_INTERVAL_FRAMES
        with self.assertLogs("mousekontrol", level="INFO") as captured:
            for i in range(2 * n):
                frame = make_frame(0.50, (0, 0), i * 0.01)
                frame.edge_margin = -0.05 if i == 3 else 0.20
                self.g.evaluate(frame)
        lines = [line for line in captured.output if "[DIAG]" in line]
        self.assertIn("edge_min=-0.05", lines[0])
        self.assertIn("edge_min=0.20", lines[1])

    def test_reset_clears_all_state(self):
        now = 7000.0
        self.g.evaluate(make_frame(0.20, (10, 10), now))
        self.g.reset()
        self.assertFalse(self.g.is_click_state)
        self.assertIsNone(self.g.click_lock_pos)
        self.assertFalse(self.g.is_dragging)
        self.assertEqual(self.g.release_frame_count, 0)


    def test_middle_finger_pinch_does_not_trigger_click_state(self):
        """User report 2026-10-03: middle+thumb pinch must not count as an index pinch. The
        middle tip is placed nearer the thumb than the index tip."""
        frame = make_frame(0.20, (10, 10), 9300.0)
        frame.landmarks[12].y = 0.0
        frame.landmarks[12].x = 0.10   # nearer the thumb (origin) than index at 0.20
        frame.landmarks[10] = Landmark(0, 0.05, 0)  # PIP nearer wrist than tip -> still "extended"
        self.g.evaluate(frame)
        self.assertFalse(self.g.is_click_state)

    def test_diagnostics_pinch_ratio_and_index_nearest(self):
        diag = self.g.diagnostics(make_frame(0.20, (10, 10), 1.0))
        self.assertAlmostEqual(diag["pinch_ratio"].value, 0.20)
        self.assertEqual(diag["pinch_ratio"].limit, self.cfg.click_enter_threshold)
        self.assertTrue(diag["pinch_ratio"].ok)
        self.assertTrue(diag["index_nearest"].ok)   # middle tip is farther from the thumb
        far = self.g.diagnostics(make_frame(0.90, (10, 10), 1.0))
        self.assertFalse(far["pinch_ratio"].ok)


class TestDragGrace(unittest.TestCase):
    """Log finding 2026-12-23: 368 of 502 drags started on the very frame the pinch began
    (hold=0.00s), because the lock was the RAW cursor while travel was measured with the
    lagging FILTERED cursor -- a quick pinch with a moving hand dragged instead of clicking."""

    def setUp(self):
        self.g = PinchClickGesture(PinchClickGestureConfig(
            click_enter_threshold=0.27, click_exit_threshold=0.35, precision_threshold=0.42,
            drag_hold_time=0.4, drag_min_hold_time=0.25, drag_dist_threshold=15.0,
            release_debounce_frames=2))

    def test_filter_lag_alone_does_not_start_a_drag(self):
        self.g.evaluate(make_frame(0.20, (100, 100), 1.0))
        self.assertFalse(self.g.is_dragging)
        self.assertEqual(self.g.click_lock_pos, (100, 100), "lock where the visible cursor is")
        self.g.evaluate(make_frame(0.20, (100, 100), 1.3))
        self.assertFalse(self.g.is_dragging, "cursor never moved: not a drag even after the grace")

    def test_quick_pinch_with_a_moving_hand_is_a_click(self):
        kinds = []
        for i, ratio in enumerate((0.20, 0.20, 0.20, 0.40, 0.40)):
            x = 100 + 20 * i
            kinds += [k.kind for k in self.g.evaluate(
                make_frame(ratio, (x, 100), 1.0 + i / 30))]
        self.assertEqual(kinds[-1], "click")
        self.assertNotIn("button_down", kinds)

    def test_moving_past_the_threshold_after_the_grace_drags_before_hold_time(self):
        self.g.evaluate(make_frame(0.20, (100, 100), 1.0))
        self.g.evaluate(make_frame(0.20, (130, 100), 1.1))
        self.assertFalse(self.g.is_dragging)
        self.g.evaluate(make_frame(0.20, (130, 100), 1.3))
        self.assertTrue(self.g.is_dragging)

    def test_negative_grace_is_rejected(self):
        from mousekontrol.config import ConfigError
        with self.assertRaises(ConfigError):
            PinchClickGestureConfig(drag_min_hold_time=-0.1).validate()

    def test_deprecated_precision_damping_is_accepted_but_not_shown_in_the_gui(self):
        from mousekontrol.config_ui import list_ui_fields
        cfg = PinchClickGestureConfig(precision_damping=0.5)
        cfg.validate()
        self.assertNotIn("precision_damping", {f.name for f in list_ui_fields(cfg)})


if __name__ == "__main__":
    unittest.main()
