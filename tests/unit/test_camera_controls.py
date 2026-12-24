"""camera_controls.py: best-effort V4L2 control writes via v4l2-ctl (Linux only)."""
import subprocess
import unittest
from unittest.mock import MagicMock

from mousekontrol.camera_controls import set_exposure_dynamic_framerate


def completed(returncode=0, stderr=""):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout="", stderr=stderr)


class TestSetExposureDynamicFramerate(unittest.TestCase):
    def test_disabling_runs_v4l2_ctl_with_value_zero_on_the_right_device(self):
        run = MagicMock(return_value=completed())
        self.assertTrue(set_exposure_dynamic_framerate(2, enabled=False, run=run, platform="linux"))
        cmd = run.call_args.args[0]
        self.assertEqual(cmd, ["v4l2-ctl", "-d", "/dev/video2", "--set-ctrl=exposure_dynamic_framerate=0"])
        self.assertIn("timeout", run.call_args.kwargs)

    def test_enabling_writes_value_one(self):
        run = MagicMock(return_value=completed())
        self.assertTrue(set_exposure_dynamic_framerate(0, enabled=True, run=run, platform="linux"))
        self.assertEqual(run.call_args.args[0][-1], "--set-ctrl=exposure_dynamic_framerate=1")

    def test_non_linux_does_nothing_and_reports_false(self):
        run = MagicMock()
        self.assertFalse(set_exposure_dynamic_framerate(0, enabled=False, run=run, platform="win32"))
        run.assert_not_called()

    def test_nonzero_exit_reports_false_and_logs_the_reason(self):
        run = MagicMock(return_value=completed(1, "unknown control"))
        with self.assertLogs("mousekontrol", level="WARNING") as logs:
            self.assertFalse(set_exposure_dynamic_framerate(0, enabled=False, run=run, platform="linux"))
        self.assertIn("unknown control", "\n".join(logs.output))

    def test_missing_v4l2_ctl_reports_false_without_raising(self):
        run = MagicMock(side_effect=FileNotFoundError("v4l2-ctl"))
        with self.assertLogs("mousekontrol", level="WARNING") as logs:
            self.assertFalse(set_exposure_dynamic_framerate(0, enabled=False, run=run, platform="linux"))
        self.assertIn("v4l2-ctl", "\n".join(logs.output))

    def test_timeout_reports_false_without_raising(self):
        run = MagicMock(side_effect=subprocess.TimeoutExpired("v4l2-ctl", 5))
        with self.assertLogs("mousekontrol", level="WARNING"):
            self.assertFalse(set_exposure_dynamic_framerate(0, enabled=False, run=run, platform="linux"))

    def test_os_error_such_as_permission_denied_reports_false_without_raising(self):
        run = MagicMock(side_effect=PermissionError("denied"))
        with self.assertLogs("mousekontrol", level="WARNING"):
            self.assertFalse(set_exposure_dynamic_framerate(0, enabled=False, run=run, platform="linux"))

    def test_output_is_decoded_as_utf8_with_replacement_not_the_ambient_locale(self):
        # The process forces LC_ALL=C, so text=True would decode with ASCII and raise
        # UnicodeDecodeError on a localized v4l2-ctl message.
        run = MagicMock(return_value=completed())
        set_exposure_dynamic_framerate(0, enabled=False, run=run, platform="linux")
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs.get("encoding"), "utf-8")
        self.assertEqual(kwargs.get("errors"), "replace")
        self.assertNotIn("text", kwargs)


if __name__ == "__main__":
    unittest.main()
