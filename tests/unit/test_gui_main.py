"""gui/app.py main(): the real entry point, run in-process with a fake daemon runner, its own
config folder and no way to reach systemctl."""
import os
import signal
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from mousekontrol.gui import app as gui_app
from mousekontrol.gui.main_window import MainWindow
from mousekontrol.i18n import set_language

_app = QApplication.instance() or QApplication([])


class FakeRunner:
    def __init__(self, config, sink, on_exit=None):
        self.config, self.daemon, self.error, self.stop_requested = config, None, None, False
        self.stops = 0
        FakeRunner.last = self

    def start(self):
        pass

    def stop(self, timeout=10.0):
        self.stop_requested = True
        self.stops += 1

    def is_running(self):
        return not self.stop_requested


def visible(kind):
    return [w for w in QApplication.topLevelWidgets() if isinstance(w, kind) and w.isVisible()]


class TestMain(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # Windows: lock file
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        names = ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "APPDATA", "LOCALAPPDATA")
        env = mock.patch.dict(os.environ, {**{name: str(self.dir) for name in names},
                                            "LANGUAGE": "en"})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(set_language, "en")
        for number in (signal.SIGINT, signal.SIGTERM):
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        for target, new in (("mousekontrol.gui.daemon_runner.DaemonRunner", FakeRunner),
                            ("mousekontrol.gui.conflict.service_is_running", lambda path: False)):
            patcher = mock.patch(target, new)
            patcher.start()
            self.addCleanup(patcher.stop)
        run = mock.patch("mousekontrol.gui.conflict.subprocess.run")
        self.systemctl = run.start()
        self.addCleanup(run.stop)

    def run_main(self, action):
        """main() with `action` run once the window is up. A main() that does not end is broken
        off after 5 s and fails the test."""
        self.timed_out = False

        def give_up():
            self.timed_out = True
            for box in visible(QMessageBox):
                box.reject()
            for window in visible(MainWindow):
                window._confirm_close = None
                window.close()
            _app.quit()

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(give_up)
        timer.start(5000)
        QTimer.singleShot(50, action)
        try:
            code = gui_app.main()
        finally:
            timer.stop()
        self.assertFalse(self.timed_out, "main() was still running after 5 s")
        return code

    def test_closing_the_window_stops_the_systemd_service(self):
        self.assertEqual(self.run_main(lambda: visible(MainWindow)[0].close()), 0)
        if sys.platform.startswith("linux"):
            self.assertEqual(self.systemctl.call_args.args[0],
                             ["systemctl", "--user", "stop", "mousekontrol"])
        self.assertEqual(FakeRunner.last.stops, 1)

    def test_sigterm_closes_the_window(self):
        self.assertEqual(self.run_main(lambda: signal.raise_signal(signal.SIGTERM)), 0)
        self.assertEqual(FakeRunner.last.stops, 1)

    def _sigterm_while_a_box_is_open(self, open_box):
        seen = []

        def action():
            QTimer.singleShot(200, lambda: (seen.append(len(visible(QMessageBox))),
                                            signal.raise_signal(signal.SIGTERM)))
            open_box(visible(MainWindow)[0])
        self.assertEqual(self.run_main(action), 0)
        self.assertEqual(seen, [1], "the box must have been open when the signal came")
        self.assertEqual(FakeRunner.last.stops, 1)

    def test_sigterm_while_asking_about_unsaved_changes(self):
        def close_with_changes(window):
            window.model.set_value("motion.max_delta", 0.41)
            window.close()
        self._sigterm_while_a_box_is_open(close_with_changes)
        self.assertNotIn("0.41", (self.dir / "mousekontrol" / "config.yaml").read_text(encoding="utf-8"))

    def test_sigterm_while_an_error_box_is_open(self):
        def fail_to_save(window):
            window.model.set_value("motion.max_delta", 0.41)
            with mock.patch("mousekontrol.gui.main_window.save_changes", side_effect=OSError("full")):
                window._save()
        self._sigterm_while_a_box_is_open(fail_to_save)

    def test_sigterm_while_saving_on_close_failed(self):
        # The question was answered "save", the save failed, its error box is open.
        def close_and_fail(window):
            window.model.set_value("motion.max_delta", 0.41)
            window._confirm_close = lambda: "save"
            with mock.patch("mousekontrol.gui.main_window.save_changes", side_effect=OSError("full")):
                window.close()
        self._sigterm_while_a_box_is_open(close_and_fail)

    def test_an_unusable_config_folder_is_reported_in_a_box(self):
        blocker = self.dir / "file"
        blocker.write_text("x")
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(blocker), "APPDATA": str(blocker)}), \
                mock.patch.object(QMessageBox, "critical") as box:
            self.assertEqual(gui_app.main(), 1)
        self.assertEqual(box.call_args.args[1], "Invalid settings file")


class TestSelfTest(unittest.TestCase):
    def _run(self, *args):
        with mock.patch.object(sys, "argv", ["mousekontrol-gui", "--self-test", *args]), \
                mock.patch("sys.stdout", None):      # as in a Windows program without a console
            return gui_app.main()

    def test_reports_success_without_touching_the_users_settings(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": folder, "APPDATA": folder}):
            report = Path(folder) / "report.txt"
            self.assertEqual(self._run(str(report)), 0, report.read_text(encoding="utf-8"))
            self.assertIn("self-test OK", report.read_text(encoding="utf-8"))
            self.assertEqual([p.name for p in Path(folder).iterdir()], ["report.txt"])

    def test_reports_a_failure_with_its_reason(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch("mousekontrol.tracking.HandTracker", side_effect=RuntimeError("no model")):
            report = Path(folder) / "report.txt"
            self.assertEqual(self._run(str(report)), 1)
            self.assertIn("no model", report.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
