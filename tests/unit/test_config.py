"""Faz 1: config.py validation tests. Mimari İlke #6: invalid config must fail fast, never
silently fall back to defaults."""
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mousekontrol.config import (
    CameraConfig,
    Config,
    ConfigError,
    InputConfig,
    MotionConfig,
    TrackingConfig,
    load_config,
)
from mousekontrol.gestures.pinch_click import PinchClickGestureConfig


class TestConfigValidation(unittest.TestCase):
    def test_valid_default_config_passes(self):
        Config().validate()  # should not raise

    def test_camera_negative_index_rejected(self):
        cfg = Config(camera=CameraConfig(index=-1))
        with self.assertRaises(ConfigError):
            cfg.validate()

    def test_camera_zero_fps_rejected(self):
        cfg = Config(camera=CameraConfig(fps=0))
        with self.assertRaises(ConfigError):
            cfg.validate()

    def test_tracking_confidence_out_of_range_rejected(self):
        cfg = Config(tracking=TrackingConfig(min_hand_detection_confidence=1.5))
        with self.assertRaises(ConfigError):
            cfg.validate()

    def test_motion_roi_margin_out_of_range_rejected(self):
        cfg = Config(motion=MotionConfig(roi_margin_x=0.5))
        with self.assertRaises(ConfigError):
            cfg.validate()

    def test_gesture_exit_threshold_must_exceed_enter_threshold(self):
        cfg = Config(gestures={"pinch_click": PinchClickGestureConfig(
            click_enter_threshold=0.35, click_exit_threshold=0.27,
        )})
        with self.assertRaises(ConfigError):
            cfg.validate()

    def test_gesture_zero_debounce_frames_rejected(self):
        cfg = Config(gestures={"pinch_click": PinchClickGestureConfig(release_debounce_frames=0)})
        with self.assertRaises(ConfigError):
            cfg.validate()

    def test_gesture_zero_drag_hold_time_rejected(self):
        cfg = Config(gestures={"pinch_click": PinchClickGestureConfig(drag_hold_time=0)})
        with self.assertRaises(ConfigError):
            cfg.validate()

    def test_input_backend_pyautogui_rejected_faz2(self):
        """Faz 2 removed PyAutoGUI entirely -- an unknown backend is rejected."""
        cfg = Config(input=InputConfig(backend="pyautogui"))
        with self.assertRaises(ConfigError):
            cfg.validate()

    def test_input_virtual_dimensions_must_be_positive(self):
        cfg = Config(input=InputConfig(virtual_width=0))
        with self.assertRaises(ConfigError):
            cfg.validate()

    def test_logging_invalid_level_rejected(self):
        from mousekontrol.config import LoggingConfig
        cfg = Config(logging=LoggingConfig(level="VERBOSE"))
        with self.assertRaises(ConfigError):
            cfg.validate()

    def test_apply_section_rejects_unknown_key(self):
        import tempfile
        from pathlib import Path
        from mousekontrol.config import load_config

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.yaml"
            cfg_path.write_text("camera:\n  totally_unknown_field: 5\n")
            with self.assertRaises(ConfigError):
                load_config(cfg_path)

    def _load_text(self, text):
        import tempfile
        from pathlib import Path
        from mousekontrol.config import load_config

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.yaml"
            cfg_path.write_text(text, encoding="utf-8")
            return load_config(cfg_path)

    def test_unknown_top_level_section_is_rejected(self):
        with self.assertRaises(ConfigError):
            self._load_text("motions:\n  min_cutoff: 0.5\n")

    def test_method_names_are_not_accepted_as_config_keys(self):
        # hasattr() used to accept "validate", and the later cfg.validate() raised TypeError.
        with self.assertRaises(ConfigError):
            self._load_text("camera:\n  validate: 1\n")

    def test_motion_filter_params_must_not_allow_division_by_zero(self):
        for bad in ("min_cutoff: 0", "min_cutoff: -1", "smooth_beta: -0.1", "max_delta: 0"):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                self._load_text(f"motion:\n  {bad}\n")

    def test_precision_threshold_must_exceed_click_exit_threshold(self):
        with self.assertRaises(ConfigError):
            self._load_text("gestures:\n  pinch_click:\n    precision_threshold: 0.20\n")

    def test_load_config_creates_file_from_template_if_missing(self):
        import tempfile
        from pathlib import Path
        from mousekontrol.config import load_config

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "nested" / "config.yaml"
            self.assertFalse(cfg_path.exists())
            cfg = load_config(cfg_path)
            self.assertTrue(cfg_path.exists())
            self.assertIsInstance(cfg, Config)

    def test_empty_xdg_variables_count_as_unset(self):
        import os
        from pathlib import Path
        from unittest.mock import patch
        from mousekontrol import config

        with patch.object(config.sys, "platform", "linux"), \
                patch.dict(os.environ, {"XDG_CONFIG_HOME": "", "XDG_STATE_HOME": ""}):
            self.assertEqual(config.resolve_config_path(), Path.home() / ".config/mousekontrol/config.yaml")
            self.assertEqual(Path(config._default_log_dir()), Path.home() / ".local/state/mousekontrol")

    def test_windows_folders(self):
        import os
        from pathlib import Path
        from unittest.mock import patch
        from mousekontrol import config

        with patch.object(config.sys, "platform", "win32"), \
                patch.dict(os.environ, {"APPDATA": "/roaming", "LOCALAPPDATA": "/local"}):
            self.assertEqual(config.resolve_config_path(), Path("/roaming/mousekontrol/config.yaml"))
            self.assertEqual(Path(config._default_log_dir()), Path("/local/mousekontrol"))
            self.assertEqual(config._default_control_socket_path(), "")

    @unittest.skipIf(sys.platform == "win32", "no control socket on Windows")
    def test_control_socket_path_resolved_when_empty(self):
        """Faz 4: control.socket_path left empty in config.yaml (the packaged default)
        resolves to a real path under $XDG_RUNTIME_DIR, same pattern as tracking.model_path/
        logging.dir."""
        import tempfile
        from pathlib import Path
        from mousekontrol.config import load_config

        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp) / "config.yaml")
            self.assertTrue(cfg.control.socket_path)
            self.assertTrue(cfg.control.socket_path.endswith("mousekontrol/control.sock"))

    def test_discovered_gesture_without_yaml_section_uses_defaults(self):
        """Faz 5: Config.gestures is now populated by gestures/registry.py's discover(), not a
        hardcoded dict — a gesture that's discovered but never mentioned in config.yaml must
        still exist, with its own CONFIG_CLASS() defaults untouched."""
        import tempfile
        from pathlib import Path
        from mousekontrol.config import load_config
        from mousekontrol.gestures.pinch_click import PinchClickGestureConfig

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.yaml"
            cfg_path.write_text("camera:\n  fps: 25\n")  # no gestures: section at all
            cfg = load_config(cfg_path)
            self.assertIn("pinch_click", cfg.gestures)
            self.assertEqual(cfg.gestures["pinch_click"], PinchClickGestureConfig())


class TestUnreadableConfig(unittest.TestCase):
    """Whatever is wrong with the file or its folder, callers only have to handle ConfigError."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "config.yaml"

    def test_config_folder_that_cannot_be_created(self):
        self.path.write_text("not a folder")
        with self.assertRaises(ConfigError) as ctx:
            load_config(self.path / "mousekontrol" / "config.yaml")
        self.assertIn(str(self.path), str(ctx.exception))

    def test_a_mistyped_config_option_does_not_create_that_file(self):
        from mousekontrol import cli, daemon
        for main, argv in ((cli.main, ["mousekontrolctl", "status"]), (daemon.main, ["mousekontrol"])):
            with self.subTest(argv[0]), mock.patch("sys.argv", argv + ["--config", str(self.path)]), \
                    mock.patch("signal.signal"), mock.patch("sys.stderr", io.StringIO()) as err, \
                    mock.patch.object(daemon, "Daemon", side_effect=AssertionError("started")):
                with self.assertRaises(SystemExit) as ctx:
                    main()
            self.assertEqual(ctx.exception.code, 1)
            self.assertIn(str(self.path), err.getvalue())
            self.assertFalse(self.path.exists())

    def test_extreme_values(self):
        for name, text in (
            ("huge float", "motion: {max_delta: 1" + "0" * 400 + "}"),
            ("huge number in a list", "camera: {reconnect_backoff_s: [1" + "0" * 400 + "]}"),
            ("too many digits", "camera: {index: " + "9" * 5000 + "}"),
            ("huge hex", "camera: {index: 0x" + "f" * 9000 + "}"),
            ("deep nesting", "a: " + "[" * 3000),
        ):
            with self.subTest(name):
                self.path.write_text(text)
                with self.assertRaises(ConfigError):
                    load_config(self.path)


if __name__ == "__main__":
    unittest.main()
