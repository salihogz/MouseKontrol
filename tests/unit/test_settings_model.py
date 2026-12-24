"""gui/settings_model.py: live-apply edits to shared config objects, with dirty tracking."""
import unittest
from unittest import mock

from mousekontrol.config import Config
from mousekontrol.gui.settings_model import SettingsModel


class TestSettingsModel(unittest.TestCase):
    def setUp(self):
        self.config = Config()
        self.model = SettingsModel(self.config)

    def test_sections_cover_gestures_then_motion_and_camera(self):
        keys = [s.key for s in self.model.sections()]
        self.assertEqual(keys[-3:], ["motion", "camera", "daemon"])
        self.assertIn("gestures.scroll", keys)
        self.assertIn("gestures.pinch_click", keys)
        self.assertEqual(keys[:-3], sorted(keys[:-3]))

    def test_set_value_updates_the_live_config_object(self):
        self.assertIsNone(self.model.set_value("gestures.scroll.notches_per_pixel", 0.05))
        self.assertEqual(self.config.gestures["scroll"].notches_per_pixel, 0.05)
        self.assertEqual(self.model.get_value("gestures.scroll.notches_per_pixel"), 0.05)

    def test_invalid_value_is_rejected_and_old_value_restored(self):
        cfg = self.config.gestures["pinch_click"]
        old = cfg.click_enter_threshold
        error = self.model.set_value("gestures.pinch_click.click_enter_threshold", 0.39)  # exit is 0.32
        self.assertIsNotNone(error)
        self.assertIn("click_exit_threshold", error)
        self.assertEqual(cfg.click_enter_threshold, old)
        self.assertEqual(self.model.dirty(), {})

    def test_dirty_and_mark_saved(self):
        self.model.set_value("motion.roi_margin_x", 0.4)
        self.assertEqual(self.model.dirty(), {"motion.roi_margin_x": 0.4})
        self.model.mark_saved()
        self.assertEqual(self.model.dirty(), {})

    def test_setting_back_to_baseline_is_not_dirty(self):
        original = self.config.motion.max_delta
        self.model.set_value("motion.max_delta", 0.5)
        self.assertEqual(self.model.dirty(), {"motion.max_delta": 0.5})
        self.model.set_value("motion.max_delta", original)
        self.assertEqual(self.model.dirty(), {})

    def test_revert_restores_baseline(self):
        original = self.config.camera.fps
        self.model.set_value("camera.fps", 60)
        self.assertEqual(self.config.camera.fps, 60)
        self.model.revert()
        self.assertEqual(self.config.camera.fps, original)
        self.assertEqual(self.model.dirty(), {})

    def test_restart_pending_only_for_restart_fields(self):
        self.model.set_value("motion.roi_margin_x", 0.4)     # live
        self.assertFalse(self.model.restart_pending())
        self.model.set_value("camera.fps", 60)               # restart=True
        self.assertTrue(self.model.restart_pending())
        self.model.mark_restarted()
        self.assertFalse(self.model.restart_pending())

    def test_restart_pending_clears_when_value_returns_to_started_value(self):
        started = self.config.camera.fps
        self.model.set_value("camera.fps", 60)
        self.assertTrue(self.model.restart_pending())
        self.model.set_value("camera.fps", started)
        self.assertFalse(self.model.restart_pending())

    def test_reset_to_default(self):
        self.model.set_value("gestures.scroll.invert", False)
        self.assertIs(self.config.gestures["scroll"].invert, False)
        self.assertIsNone(self.model.reset_to_default("gestures.scroll.invert"))
        self.assertIs(self.config.gestures["scroll"].invert, True)

    def test_unknown_key_raises(self):
        with self.assertRaises(KeyError):
            self.model.set_value("gestures.nope.x", 1)
        with self.assertRaises(KeyError):
            self.model.set_value("camera.not_a_field", 1)

    def _assert_rejected(self, dotted, value, expected_in_error, cfg_obj, attr):
        old = getattr(cfg_obj, attr)
        error = self.model.set_value(dotted, value)
        self.assertIsNotNone(error)
        self.assertIn(expected_in_error, error)
        self.assertEqual(getattr(cfg_obj, attr), old)
        self.assertIs(type(getattr(cfg_obj, attr)), type(old))
        self.assertEqual(self.model.get_value(dotted), old)
        self.assertEqual(self.model.dirty(), {})

    def test_str_into_float_field_rejected(self):
        self._assert_rejected("gestures.scroll.notches_per_pixel", "0.05", "expects float, got str",
                              self.config.gestures["scroll"], "notches_per_pixel")

    def test_float_into_int_field_rejected(self):
        self._assert_rejected("camera.fps", 30.5, "expects int, got float",
                              self.config.camera, "fps")

    def test_bool_into_int_field_rejected(self):
        self._assert_rejected("camera.fps", True, "expects int, got bool",
                              self.config.camera, "fps")

    def test_str_into_bool_field_rejected(self):
        self._assert_rejected("gestures.scroll.invert", "False", "expects bool, got str",
                              self.config.gestures["scroll"], "invert")

    def test_bool_into_float_field_rejected(self):
        self._assert_rejected("motion.max_delta", True, "expects float, got bool",
                              self.config.motion, "max_delta")

    def test_int_into_float_field_accepted_and_stored_as_float(self):
        self.assertIsNone(self.model.set_value("motion.max_delta", 1))
        self.assertIsInstance(self.config.motion.max_delta, float)
        self.assertEqual(self.config.motion.max_delta, 1.0)
        self.assertEqual(self.model.dirty(), {"motion.max_delta": 1.0})

    def test_non_config_error_from_validate_rolls_back(self):
        original = self.config.motion.max_delta
        with mock.patch.object(type(self.config.motion), "validate", side_effect=RuntimeError("boom")):
            error = self.model.set_value("motion.max_delta", 0.5)
        self.assertEqual(error, "RuntimeError: boom")
        self.assertEqual(self.config.motion.max_delta, original)
        self.assertEqual(self.model.dirty(), {})

    def test_float_round_trip_noise_is_not_dirty(self):
        self.model.set_value("motion.roi_margin_x", 0.1)
        self.model.mark_saved()
        self.model.set_value("motion.roi_margin_x", 0.1 + 0.2 - 0.2)  # 0.10000000000000003
        self.assertNotEqual(self.config.motion.roi_margin_x, 0.1)
        self.assertEqual(self.model.dirty(), {})

    def test_float_round_trip_noise_is_not_restart_pending(self):
        self.model.set_value("motion.smooth_beta", 0.5)
        self.model.mark_restarted()
        self.model.set_value("motion.smooth_beta", 0.5 + 1e-15)
        self.assertFalse(self.model.restart_pending())

    def test_reset_to_default_returns_error_when_default_is_invalid(self):
        self.assertIsNone(self.model.set_value("gestures.pinch_click.precision_threshold", 0.7))
        self.assertIsNone(self.model.set_value("gestures.pinch_click.click_exit_threshold", 0.5))
        self.assertIsNone(self.model.set_value("gestures.pinch_click.click_enter_threshold", 0.45))
        error = self.model.reset_to_default("gestures.pinch_click.click_exit_threshold")
        self.assertIsNotNone(error)
        self.assertIn("click_exit_threshold", error)
        self.assertEqual(self.config.gestures["pinch_click"].click_exit_threshold, 0.5)

    def test_edit_and_revert_to_saved_value_is_not_dirty(self):
        self.model.set_value("camera.fps", 60)
        self.model.mark_saved()
        self.model.set_value("camera.fps", 15)
        self.assertEqual(self.model.dirty(), {"camera.fps": 15})
        self.model.set_value("camera.fps", 60)
        self.assertEqual(self.model.dirty(), {})

    def test_dirty_lists_only_changed_keys_across_sections(self):
        self.model.set_value("gestures.scroll.invert", False)
        self.model.set_value("motion.roi_margin_x", 0.4)
        self.assertEqual(self.model.dirty(), {
            "gestures.scroll.invert": False,
            "motion.roi_margin_x": 0.4,
        })


class TestYamlIntInFloatField(unittest.TestCase):
    """`notches_per_pixel: 1` in YAML loads as an int; the field is still a float field."""

    def setUp(self):
        self.config = Config()
        self.config.gestures["scroll"].notches_per_pixel = 1
        self.model = SettingsModel(self.config)

    def test_loaded_config_is_not_spuriously_dirty(self):
        self.assertEqual(self.model.dirty(), {})

    def test_float_edit_is_accepted_not_rejected_as_wrong_kind(self):
        self.assertIsNone(self.model.set_value("gestures.scroll.notches_per_pixel", 0.05))
        self.assertEqual(self.config.gestures["scroll"].notches_per_pixel, 0.05)


if __name__ == "__main__":
    unittest.main()
