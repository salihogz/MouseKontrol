"""Faz 5: gesture auto-discovery tests (gestures/base.py's GestureConfigBase,
gestures/registry.py's discover() and build_gesture_list()).
"""
import unittest
from dataclasses import dataclass

from mousekontrol.gestures.base import GestureConfigBase


class TestGestureConfigBase(unittest.TestCase):
    def test_default_fields(self):
        cfg = GestureConfigBase()
        self.assertTrue(cfg.enabled)
        self.assertEqual(cfg.priority, 0)

    def test_subclass_can_override_defaults_and_add_fields(self):
        @dataclass
        class FakeConfig(GestureConfigBase):
            priority: int = 50
            threshold: float = 0.5

        cfg = FakeConfig()
        self.assertTrue(cfg.enabled)
        self.assertEqual(cfg.priority, 50)
        self.assertEqual(cfg.threshold, 0.5)

    def test_validate_is_a_safe_no_op_by_default(self):
        """A future gesture module whose CONFIG_CLASS forgets to override validate() must
        still pass Config.validate()'s unconditional gesture_cfg.validate() call, not crash
        with AttributeError (Mimari İlke #6: config errors are a deliberate ConfigError)."""
        @dataclass
        class NoValidateOverrideConfig(GestureConfigBase):
            pass

        cfg = NoValidateOverrideConfig()
        self.assertIsNone(cfg.validate())


import sys
import tempfile
from pathlib import Path

from mousekontrol.gestures import registry
from mousekontrol.gestures.pinch_click import PinchClickGesture, PinchClickGestureConfig


class TestDiscover(unittest.TestCase):
    def setUp(self):
        registry.discover.cache_clear()

    def tearDown(self):
        registry.discover.cache_clear()

    def test_discovers_pinch_click(self):
        discovered = registry.discover()
        self.assertIn("pinch_click", discovered)
        self.assertIs(discovered["pinch_click"].gesture_class, PinchClickGesture)
        self.assertIs(discovered["pinch_click"].config_class, PinchClickGestureConfig)

    def test_excludes_non_gesture_modules(self):
        discovered = registry.discover()
        self.assertNotIn("base", discovered)
        self.assertNotIn("registry", discovered)

    def test_broken_module_is_skipped_with_warning(self):
        import mousekontrol.gestures as gestures_pkg

        with tempfile.TemporaryDirectory() as tmp_dir:
            broken_path = Path(tmp_dir) / "broken_test_gesture.py"
            broken_path.write_text("raise RuntimeError('boom, deliberately broken for test')\n")

            gestures_pkg.__path__.append(tmp_dir)
            try:
                with self.assertLogs("mousekontrol", level="WARNING") as log_ctx:
                    discovered = registry.discover()
            finally:
                gestures_pkg.__path__.remove(tmp_dir)
                sys.modules.pop("mousekontrol.gestures.broken_test_gesture", None)

        self.assertNotIn("broken_test_gesture", discovered)
        self.assertIn(
            "pinch_click", discovered,
            "one broken module must not prevent discovering valid ones",
        )
        self.assertTrue(
            any("broken_test_gesture" in msg for msg in log_ctx.output),
            f"expected a warning mentioning the broken module, got: {log_ctx.output}",
        )

    def test_broken_module_recorded_in_last_skipped(self):
        """Faz 5 final-review fix: discover() records what it skipped so the daemon can
        re-log it later via self.logger, once setup_logging() has actually run (discover()'s
        real scan happens earlier, during load_config(), before any logging is configured)."""
        import mousekontrol.gestures as gestures_pkg

        with tempfile.TemporaryDirectory() as tmp_dir:
            broken_path = Path(tmp_dir) / "broken_test_gesture.py"
            broken_path.write_text("raise RuntimeError('boom, deliberately broken for test')\n")

            gestures_pkg.__path__.append(tmp_dir)
            try:
                with self.assertLogs("mousekontrol", level="WARNING"):
                    registry.discover()
            finally:
                gestures_pkg.__path__.remove(tmp_dir)
                sys.modules.pop("mousekontrol.gestures.broken_test_gesture", None)

        self.assertIn("broken_test_gesture", registry.discover.last_skipped)
        self.assertIn(
            "boom, deliberately broken for test",
            registry.discover.last_skipped["broken_test_gesture"],
        )


class FakeGestureConfig:
    def __init__(self, enabled=True, priority=0):
        self.enabled = enabled
        self.priority = priority


class FakeGesture:
    def __init__(self, cfg):
        self.cfg = cfg
        self.priority = cfg.priority


class TestBuildGestureList(unittest.TestCase):
    def test_includes_only_enabled_gestures(self):
        fake_discovered = {
            "alpha": registry.GestureRegistration(FakeGesture, FakeGestureConfig),
            "beta": registry.GestureRegistration(FakeGesture, FakeGestureConfig),
        }
        gesture_configs = {
            "alpha": FakeGestureConfig(enabled=True, priority=10),
            "beta": FakeGestureConfig(enabled=False, priority=20),
        }

        result = registry.build_gesture_list(gesture_configs, discovered=fake_discovered)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].priority, 10)

    def test_sorts_by_priority_descending(self):
        fake_discovered = {
            "low": registry.GestureRegistration(FakeGesture, FakeGestureConfig),
            "high": registry.GestureRegistration(FakeGesture, FakeGestureConfig),
            "mid": registry.GestureRegistration(FakeGesture, FakeGestureConfig),
        }
        gesture_configs = {
            "low": FakeGestureConfig(enabled=True, priority=1),
            "high": FakeGestureConfig(enabled=True, priority=100),
            "mid": FakeGestureConfig(enabled=True, priority=50),
        }

        result = registry.build_gesture_list(gesture_configs, discovered=fake_discovered)

        self.assertEqual([g.priority for g in result], [100, 50, 1])

    def test_skips_configured_gesture_not_present_in_discovered(self):
        gesture_configs = {"ghost": FakeGestureConfig(enabled=True, priority=5)}

        result = registry.build_gesture_list(gesture_configs, discovered={})

        self.assertEqual(result, [])

    def test_real_pinch_click_is_built_by_default_discovery(self):
        """No `discovered` argument -- exercises the real discover() call, proving the
        production call site (daemon.py, Task 6) gets a real, working PinchClickGesture."""
        from mousekontrol.gestures.pinch_click import PinchClickGesture, PinchClickGestureConfig

        registry.discover.cache_clear()
        gesture_configs = {"pinch_click": PinchClickGestureConfig(enabled=True)}

        result = registry.build_gesture_list(gesture_configs)

        self.assertEqual(len(result), 1)
        self.assertIsInstance(result[0], PinchClickGesture)


if __name__ == "__main__":
    unittest.main()
