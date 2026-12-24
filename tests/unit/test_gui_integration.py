"""End-to-end (offscreen, fake daemon): runner + window + all tabs + save to a real file."""
import os
import queue
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import yaml
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from mousekontrol.config import Config
from mousekontrol.gui.daemon_runner import DaemonRunner
from mousekontrol.gui.main_window import MainWindow
from mousekontrol.gui.qt_preview_sink import QtPreviewSink
from mousekontrol.gui.settings_model import SettingsModel
from mousekontrol.gui.tabs_factory import add_settings_tabs

_app = QApplication.instance() or QApplication([])


class FakeDaemon:
    """Blocks in run() until "shutdown" arrives on cmd_queue, like the real Daemon."""

    def __init__(self, config, sink):
        self.config = config
        self.cmd_queue = queue.Queue()
        self.diagnostics_enabled = False
        self.shut_down = False

    def run(self):
        while self.cmd_queue.get() != "shutdown":
            pass
        self.shut_down = True

    def latest_diagnostics(self):
        return {}


class CrashingDaemon(FakeDaemon):
    """Comes up fine (the factory returns), then dies mid-session."""

    def run(self):
        raise RuntimeError("camera unplugged")


def wait_until(predicate, timeout_ms=3000):
    """Bounded replacement for open-ended waits; returns the final predicate value."""
    waited = 0
    while not predicate() and waited < timeout_ms:
        QTest.qWait(20)
        waited += 20
    return predicate()


class TestGuiIntegration(unittest.TestCase):
    def _build(self, config_path):
        config = Config()
        self.sink = QtPreviewSink()
        self.addCleanup(self.sink.deleteLater)
        self.runner = DaemonRunner(config, self.sink, daemon_factory=FakeDaemon)
        self.addCleanup(self.runner.stop)
        self.model = SettingsModel(config)
        self.window = MainWindow(self.model, self.runner, self.sink, config_path)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)
        add_settings_tabs(self.window, self.model, self.runner)
        return config

    def test_edit_save_restart_roundtrip(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "config.yaml"
        path.write_text("# my comment\ncamera:\n  fps: 30\n", encoding="utf-8")
        config = self._build(path)
        window, runner = self.window, self.runner
        runner.start()
        self.assertTrue(runner.wait_ready(5))

        titles = [window.tabs.tabText(i) for i in range(window.tabs.count())]
        self.assertEqual(titles, ["Status", "Gestures", "Camera and cursor", "Diagnostics"])

        window.tabs.widget(1).rows["gestures.scroll.notches_per_pixel"].control.setValue(0.05)
        window.tabs.widget(2).rows["camera.fps"].control.setValue(25)
        self.assertTrue(window.save_button.isEnabled())
        self.assertTrue(window.apply_button.isEnabled())

        window.save_button.click()
        saved = path.read_text(encoding="utf-8")
        self.assertIn("# my comment", saved)
        # Only the two edited keys are written; nothing else (e.g. other defaults) leaks in.
        self.assertEqual(yaml.safe_load(saved), {
            "camera": {"fps": 25},
            "gestures": {"scroll": {"notches_per_pixel": 0.05}},
        })
        self.assertFalse(window.save_button.isEnabled())
        self.assertTrue(window.apply_button.isEnabled())   # saving does not restart the daemon

        first = runner.daemon
        window.apply_button.click()
        self.assertTrue(runner.wait_ready(5))
        self.assertTrue(first.shut_down)
        self.assertIsNot(runner.daemon, first)
        self.assertIs(runner.daemon.config, config)
        self.assertEqual(runner.daemon.config.camera.fps, 25)
        self.assertFalse(window.apply_button.isEnabled())
        # The non-blocking readiness watcher finishes on its own and shows no error.
        self.assertTrue(wait_until(lambda: not window._ready_timer.isActive()))
        self.assertTrue(window.banner.isHidden())

        second = runner.daemon
        window.close()
        self.assertTrue(wait_until(lambda: not runner.is_running()))
        self.assertTrue(second.shut_down)

    def test_revert_restores_controls(self):
        self._build(None)
        row = self.window.tabs.widget(1).rows["gestures.scroll.notches_per_pixel"]
        row.control.setValue(0.1)
        self.assertTrue(self.window.revert_button.isEnabled())
        self.window.revert_button.click()
        self.assertAlmostEqual(row.control.value(), 0.025)
        self.assertFalse(self.window.save_button.isEnabled())

    def test_diagnostics_flag_follows_tab_visibility(self):
        self._build(None)
        self.runner.start()
        self.assertTrue(self.runner.wait_ready(5))
        self.window.show()
        self.window.tabs.setCurrentIndex(3)
        self.assertTrue(wait_until(lambda: self.runner.daemon.diagnostics_enabled))
        self.window.tabs.setCurrentIndex(0)
        self.assertTrue(wait_until(lambda: not self.runner.daemon.diagnostics_enabled))


class TestDaemonExitBanner(unittest.TestCase):
    """runner.on_exit -> window.notify_runner_exit, wired exactly like gui/app.py main()."""

    def _build(self, factory):
        self.exits = []
        self.sink = QtPreviewSink()
        self.addCleanup(self.sink.deleteLater)

        def on_exit(error):
            self.exits.append(error)
            self.window.notify_runner_exit(error)

        self.runner = DaemonRunner(Config(), self.sink, daemon_factory=factory, on_exit=on_exit)
        self.addCleanup(self.runner.stop)
        self.window = MainWindow(SettingsModel(self.runner._config), self.runner, self.sink, None)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)

    def _settle(self):
        """Wait for the on_exit callback, then let the queued signal reach the GUI thread."""
        self.assertTrue(wait_until(lambda: len(self.exits) == 1))
        _app.processEvents()
        QTest.qWait(50)

    def test_crash_after_ready_shows_banner_logs_critical_and_enables_apply(self):
        self._build(CrashingDaemon)
        with self.assertLogs("mousekontrol", level="CRITICAL") as logs:
            self.runner.start()
            self.assertTrue(wait_until(lambda: self.window.banner.text() != ""))
        self.assertIn("camera unplugged", self.window.banner.text())
        self.assertTrue(self.window.banner.text().startswith("MouseKontrol stopped"))
        self.assertFalse(self.window.banner.isHidden())
        self.assertTrue(self.window.apply_button.isEnabled())
        self.assertIsNotNone(logs.records[0].exc_info)   # the traceback is kept

    def test_unexpected_clean_exit_shows_neutral_banner(self):
        self._build(FakeDaemon)
        self.runner.start()
        self.assertTrue(self.runner.wait_ready(5))
        self.runner.daemon.cmd_queue.put("shutdown")   # e.g. `mousekontrolctl shutdown`
        self.assertTrue(wait_until(lambda: self.window.banner.text() != ""))
        self.assertEqual(self.window.banner.text(), "MouseKontrol stopped")
        self.assertTrue(self.window.apply_button.isEnabled())

    def test_closing_the_window_does_not_show_a_banner(self):
        self._build(FakeDaemon)
        self.runner.start()
        self.assertTrue(self.runner.wait_ready(5))
        self.window.close()
        self._settle()
        self.assertEqual(self.exits, [None])      # the exit callback did fire ...
        self.assertTrue(self.window.banner.isHidden())   # ... but it was our own stop

    def test_apply_restart_does_not_show_a_banner_for_the_old_daemon(self):
        self._build(FakeDaemon)
        self.runner.start()
        self.assertTrue(self.runner.wait_ready(5))
        self.window.model.set_value("camera.fps", 25)
        self.window.refresh_buttons()
        self.window.apply_button.click()
        self.assertTrue(self.runner.wait_ready(5))
        self.assertTrue(wait_until(lambda: len(self.exits) == 1))   # old daemon's exit
        _app.processEvents()
        QTest.qWait(50)
        self.assertTrue(self.window.banner.isHidden())
        self.assertFalse(self.window.apply_button.isEnabled())   # new daemon is fine


if __name__ == "__main__":
    unittest.main()
