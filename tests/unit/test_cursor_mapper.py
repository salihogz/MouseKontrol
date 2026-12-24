"""Faz 1: cursor_mapper.py unit tests (moved from Faz 0's tests/unit/test_mouse_logic.py)."""
import math
import unittest
from dataclasses import dataclass

from mousekontrol.config import MotionConfig
from mousekontrol.cursor_mapper import CursorMapper, calculate_dist, edge_margin, square_landmarks


@dataclass
class Landmark:
    x: float
    y: float
    z: float = 0.0


class TestCalculateDist(unittest.TestCase):
    def test_zero_distance(self):
        p = Landmark(1, 2, 3)
        self.assertEqual(calculate_dist(p, p), 0.0)

    def test_planar_distance_matches_pythagoras(self):
        p1, p2 = Landmark(0, 0, 0), Landmark(3, 4, 0)
        self.assertAlmostEqual(calculate_dist(p1, p2), 5.0)

    def test_z_axis_is_weighted_double(self):
        p1, p2 = Landmark(0, 0, 0), Landmark(0, 0, 1)
        self.assertAlmostEqual(calculate_dist(p1, p2), 2.0)


class TestCursorMapper(unittest.TestCase):
    def setUp(self):
        self.cfg = MotionConfig()
        self.mapper = CursorMapper(self.cfg, screen_w=1920, screen_h=1080)

    def test_first_frame_returns_target_for_both_raw_and_filtered(self):
        f_x, f_y, raw_x, raw_y = self.mapper.process(0.5, 0.5, fps=30)
        self.assertEqual((f_x, f_y), (raw_x, raw_y))

    def test_reset_restarts_the_filters_so_prev_cursor_is_not_stale(self):
        # Regression: reset() used to leave filter x_prev at the PRE-loss position, which the
        # pinch gesture then read as prev_cursor during the warm-up frames after a hand loss.
        for _ in range(5):
            self.mapper.process(0.3, 0.3, fps=30)
        self.assertIsNotNone(self.mapper.filter_x.x_prev)
        self.mapper.reset()
        self.assertIsNone(self.mapper.filter_x.x_prev)
        self.assertIsNone(self.mapper.filter_y.x_prev)

    def test_roi_margins_clamp_to_screen_edges(self):
        _, _, raw_x, raw_y = self.mapper.process(0.0, 0.0, fps=30)
        self.assertEqual(raw_x, 0.0)
        self.assertEqual(raw_y, 0.0)

    def test_anti_teleport_ignores_sudden_jump_for_max_jump_frames_minus_one(self):
        self.mapper.process(0.5, 0.5, fps=30)
        for _ in range(self.cfg.max_jump_frames - 1):
            _, _, raw_x, raw_y = self.mapper.process(0.99, 0.99, fps=30)
            self.assertLess(raw_x, self.mapper.screen_w * 0.9, "jump should still be rejected")

    def test_anti_teleport_accepts_persistent_jump(self):
        self.mapper.process(0.5, 0.5, fps=30)
        raw_x = raw_y = None
        for _ in range(self.cfg.max_jump_frames + 1):
            _, _, raw_x, raw_y = self.mapper.process(0.99, 0.99, fps=30)
        self.assertGreater(raw_x, self.mapper.screen_w * 0.9, "persistent jump should eventually be accepted")

    def _swipe(self, xs):
        self.cfg = MotionConfig(max_delta=0.28, max_jump_frames=3, roi_margin_x=0.0, roi_margin_y=0.0)
        self.mapper = CursorMapper(self.cfg, screen_w=1000, screen_h=1000)
        return [round(self.mapper.process(x, 0.5, fps=30)[2]) for x in xs]

    def test_fast_swipe_is_held_for_one_frame_only(self):
        self.assertEqual(self._swipe([0.0, 0.3, 0.6, 0.9, 0.9]), [0, 0, 600, 900, 900])

    def test_single_frame_misdetection_is_still_rejected(self):
        self.assertEqual(self._swipe([0.1, 0.9, 0.1, 0.1]), [100, 100, 100, 100])

    def test_misdetection_that_stays_put_still_needs_max_jump_frames(self):
        self.assertEqual(self._swipe([0.1, 0.8, 0.81, 0.8]), [100, 100, 100, 800])

    def test_jump_back_after_a_swipe_is_not_taken_as_the_same_swipe(self):
        self.assertEqual(self._swipe([0.0, 0.3, 0.6, 0.1]), [0, 0, 600, 600])

    def test_reset_clears_history_and_first_frame_flag(self):
        for _ in range(5):
            self.mapper.process(0.5, 0.5, fps=30)
        self.assertEqual(len(self.mapper.x_history), 5)
        self.mapper.reset()
        self.assertEqual(len(self.mapper.x_history), 0)
        self.assertTrue(self.mapper.is_first_frame)

    def test_precision_damping_is_a_no_op_once_history_is_warmed_up(self):
        """See CursorMapper docstring: process() has already advanced filter_x/filter_y.x_prev
        to *this* frame's output by the time a caller reads it for precision damping."""
        for _ in range(5):
            self.mapper.process(0.5, 0.5, fps=30)

        target_f_x, target_f_y, _, _ = self.mapper.process(0.7, 0.7, fps=30)
        prev_f_x2, prev_f_y2 = self.mapper.filter_x.x_prev, self.mapper.filter_y.x_prev

        self.assertEqual(prev_f_x2, target_f_x)
        self.assertEqual(prev_f_y2, target_f_y)


class TestLandmarkGeometry(unittest.TestCase):
    def _ratio(self, roll_deg):
        a = math.radians(roll_deg)

        def at(x, y):  # pixels, rotated, then normalized the way MediaPipe does on 640x480
            return Landmark((x * math.cos(a) - y * math.sin(a)) / 640,
                            (x * math.sin(a) + y * math.cos(a)) / 480)
        wrist, tip, mcp = square_landmarks([at(0, 0), at(30, 0), at(0, 120)], 640, 480)
        return calculate_dist(wrist, tip) / calculate_dist(wrist, mcp)

    def test_ratio_does_not_depend_on_hand_roll(self):
        for roll in (0, 30, 45, 60, 90):
            self.assertAlmostEqual(self._ratio(roll), 0.25)

    def test_edge_margin_is_negative_when_a_fingertip_leaves_the_image(self):
        lm = [Landmark(0.5, 0.5) for _ in range(21)]
        self.assertAlmostEqual(edge_margin(lm), 0.5)
        lm[8] = Landmark(0.5, -0.05)
        self.assertAlmostEqual(edge_margin(lm), -0.05)


class TestSmoothing(unittest.TestCase):
    def _mapper(self):
        cfg = MotionConfig(roi_margin_x=0.0, roi_margin_y=0.0, max_delta=0.3, max_jump_frames=3,
                           min_cutoff=1.5, smooth_beta=0.05)
        return CursorMapper(cfg, 1000, 1000)

    def test_a_single_outlier_below_the_jump_limit_is_removed_by_the_median(self):
        mapper = self._mapper()
        for _ in range(6):
            mapper.process(0.5, 0.5, 30)
        for x in (0.7, 0.5, 0.5, 0.5):
            self.assertEqual(mapper.process(x, x, 30)[:2], (500.0, 500.0))

    def test_the_filter_uses_the_frame_rate_it_is_given(self):
        # Fewer frames per second: each one covers more time and must close more of the gap.
        reached = {}
        for fps in (10, 60):
            mapper = self._mapper()
            for x in [0.5] * 6 + [0.6] * 3:
                position = mapper.process(x, 0.5, fps)[0]
            reached[fps] = position
        self.assertGreater(reached[10], reached[60] + 10)


if __name__ == "__main__":
    unittest.main()
