"""Faz 2: EvdevBackend unit tests. Tests OUR coordinate-conversion/event-sequencing/button-
tracking logic with a fake UInput injected directly (bypassing create(), so these run without
needing real /dev/uinput access). The actual "does GNOME/libinput interpret this device
correctly" question is Faz 2's physical acceptance criterion -- see
scripts/verify_evdev_backend.py, not testable headlessly.
"""
import unittest
from unittest.mock import patch

from mousekontrol.config import InputConfig
from mousekontrol.input_backend import InputBackendUnavailable

try:
    from evdev import ecodes as e

    from mousekontrol.evdev_backend import ABS_MAX, EvdevBackend
except ImportError:
    raise unittest.SkipTest("evdev is Linux-only")


class FakeUInput:
    def __init__(self):
        self.events = []  # list of (etype, ecode, value)
        self.synced = 0
        self.closed = False

    def write(self, etype, ecode, value):
        self.events.append((etype, ecode, value))

    def syn(self):
        self.synced += 1

    def close(self):
        self.closed = True


class TestEvdevBackend(unittest.TestCase):
    def setUp(self):
        self.cfg = InputConfig()  # virtual_width=1920, virtual_height=1080 by default
        self.backend = EvdevBackend(self.cfg)
        self.fake_ui = FakeUInput()
        self.backend._ui = self.fake_ui  # skip real create()
        # Zero out the click/press settle delays (see input_backend.py's _MOVE_SETTLE_DELAY_S
        # comment) so this test suite stays fast; test_click_and_button_down_apply_settle_
        # delays below verifies the real defaults are non-zero and actually used.
        self.backend._move_settle_delay_s = 0
        self.backend._click_hold_delay_s = 0

    def test_move_abs_normalizes_to_abs_max_range(self):
        self.backend.move_abs(self.cfg.virtual_width, self.cfg.virtual_height)  # bottom-right corner
        x_events = [ev for ev in self.fake_ui.events if ev[1] == e.ABS_X]
        y_events = [ev for ev in self.fake_ui.events if ev[1] == e.ABS_Y]
        self.assertEqual(x_events[-1][2], ABS_MAX)
        self.assertEqual(y_events[-1][2], ABS_MAX)

    def test_move_abs_origin_maps_to_zero(self):
        self.backend.move_abs(0, 0)
        x_events = [ev for ev in self.fake_ui.events if ev[1] == e.ABS_X]
        y_events = [ev for ev in self.fake_ui.events if ev[1] == e.ABS_Y]
        self.assertEqual(x_events[-1][2], 0)
        self.assertEqual(y_events[-1][2], 0)

    def test_move_abs_center_is_roughly_half_abs_max(self):
        self.backend.move_abs(self.cfg.virtual_width / 2, self.cfg.virtual_height / 2)
        x_events = [ev for ev in self.fake_ui.events if ev[1] == e.ABS_X]
        self.assertAlmostEqual(x_events[-1][2], ABS_MAX // 2, delta=2)

    def test_move_abs_clamps_out_of_range_coordinates(self):
        self.backend.move_abs(self.cfg.virtual_width * 10, -500)
        x_events = [ev for ev in self.fake_ui.events if ev[1] == e.ABS_X]
        y_events = [ev for ev in self.fake_ui.events if ev[1] == e.ABS_Y]
        self.assertEqual(x_events[-1][2], ABS_MAX)
        self.assertEqual(y_events[-1][2], 0)

    def test_move_abs_calls_syn(self):
        self.backend.move_abs(10, 10)
        self.assertGreaterEqual(self.fake_ui.synced, 1)

    def test_button_down_tracks_and_writes_press_event(self):
        self.backend.button_down("left")
        self.assertIn("left", self.backend.pressed_buttons)
        key_events = [ev for ev in self.fake_ui.events if ev[0] == e.EV_KEY]
        self.assertEqual(key_events[-1], (e.EV_KEY, e.BTN_LEFT, 1))

    def test_button_up_clears_tracking_and_writes_release_event(self):
        self.backend.button_down("left")
        self.backend.button_up("left")
        self.assertNotIn("left", self.backend.pressed_buttons)
        key_events = [ev for ev in self.fake_ui.events if ev[0] == e.EV_KEY]
        self.assertEqual(key_events[-1], (e.EV_KEY, e.BTN_LEFT, 0))

    def test_button_up_keeps_tracking_on_write_failure(self):
        """Mimari İlke #1 (no stuck button): if the OS write fails, we must not lose track
        of a possibly-still-pressed button."""
        self.backend.button_down("left")

        def raising_write(*a, **kw):
            raise OSError("simulated uinput write failure")

        self.fake_ui.write = raising_write
        self.backend.button_up("left")
        self.assertIn("left", self.backend.pressed_buttons, "button must stay tracked on failure")

    def test_click_sequences_move_down_up(self):
        self.backend.click(100, 200, "left")
        kinds = [(ev[0], ev[1]) for ev in self.fake_ui.events]
        self.assertIn((e.EV_ABS, e.ABS_X), kinds)
        self.assertIn((e.EV_KEY, e.BTN_LEFT), kinds)
        # button pressed then released, in that order
        key_values = [ev[2] for ev in self.fake_ui.events if ev[1] == e.BTN_LEFT]
        self.assertEqual(key_values, [1, 0])
        self.assertNotIn("left", self.backend.pressed_buttons)

    def test_scroll_writes_rel_wheel(self):
        self.backend.scroll(3)
        rel_events = [ev for ev in self.fake_ui.events if ev[0] == e.EV_REL]
        self.assertEqual(rel_events[-1], (e.EV_REL, e.REL_WHEEL, 3))

    def test_release_all_releases_every_pressed_button(self):
        self.backend.button_down("left")
        self.backend.button_down("right")
        self.assertEqual(self.backend.pressed_buttons, {"left", "right"})
        self.backend.release_all()
        self.assertEqual(self.backend.pressed_buttons, set())

    def test_unknown_button_does_not_raise(self):
        try:
            self.backend.button_down("nonexistent")
            self.backend.button_up("nonexistent")
        except Exception:
            self.fail("unknown button name should be logged, not raised")

    def test_close_releases_buttons_and_closes_device(self):
        self.backend.button_down("left")
        self.backend.close()
        self.assertEqual(self.backend.pressed_buttons, set())
        self.assertTrue(self.fake_ui.closed)

    def test_default_settle_delays_are_positive(self):
        """A fresh backend (not the delay=0 one from setUp) must default to non-zero settle
        delays -- see input_backend.py's _MOVE_SETTLE_DELAY_S comment: found during Faz 2
        real-world testing that zero-delay click sequences were sometimes dropped by GNOME."""
        fresh = EvdevBackend(InputConfig())
        self.assertGreater(fresh._move_settle_delay_s, 0)
        self.assertGreater(fresh._click_hold_delay_s, 0)

    def test_click_actually_applies_the_configured_delays(self):
        import time as time_module

        self.backend._move_settle_delay_s = 0.01
        self.backend._click_hold_delay_s = 0.02
        start = time_module.monotonic()
        self.backend.click(100, 100)
        elapsed = time_module.monotonic() - start
        self.assertGreaterEqual(elapsed, 0.03 * 0.9)  # allow minor scheduling slack

    def test_create_raises_input_backend_unavailable_on_failure(self):
        fresh = EvdevBackend(self.cfg)
        with patch("mousekontrol.evdev_backend.UInput", side_effect=OSError("no /dev/uinput access")):
            with self.assertRaises(InputBackendUnavailable):
                fresh.create()


if __name__ == "__main__":
    unittest.main()
