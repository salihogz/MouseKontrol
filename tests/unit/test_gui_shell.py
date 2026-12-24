"""GUI shell (offscreen Qt): preview sink, main window, status tab."""
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import QLocale, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDoubleSpinBox

from mousekontrol.config import Config
from mousekontrol.gui.app import bootstrap_qt
from mousekontrol.gui.main_window import MainWindow
from mousekontrol.gui.qt_preview_sink import QtPreviewSink
from mousekontrol.gui.settings_model import SettingsModel

_app = QApplication.instance() or QApplication([])


def wait_until(predicate, timeout_ms=3000):
    waited = 0
    while not predicate() and waited < timeout_ms:
        QTest.qWait(20)
        waited += 20
    return predicate()


class FakeRunner:
    def __init__(self):
        self.daemon = None
        self.error = None
        self.stopped = 0
        self.restarted = []
        self.restart_error = None

    def stop(self, timeout=10.0):
        self.stopped += 1

    def restart(self, new_config=None):
        if self.restart_error is not None:
            raise self.restart_error
        self.restarted.append(new_config)

    def is_running(self):
        return True


class TestQtPreviewSink(unittest.TestCase):
    def test_publish_delivers_a_qimage_with_status(self):
        sink = QtPreviewSink()
        got = []
        sink.frame_ready.connect(lambda img, text, color, fps: got.append((img, text, color, fps)))
        frame = np.zeros((48, 64, 3), dtype=np.uint8)
        frame[:, :, 2] = 255   # BGR red
        sink.publish(frame, "ACTIVE", (0, 255, 0), 30.0)
        _app.processEvents()
        self.assertEqual(len(got), 1)
        image, text, color, fps = got[0]
        self.assertIsInstance(image, QImage)
        self.assertEqual((image.width(), image.height()), (64, 48))
        self.assertEqual(image.pixelColor(0, 0).red(), 255)   # BGR -> RGB conversion
        self.assertEqual((text, color, fps), ("ACTIVE", (0, 255, 0), 30.0))

    def test_frames_are_dropped_until_acknowledged(self):
        sink = QtPreviewSink()
        got = []
        sink.frame_ready.connect(lambda *a: got.append(a))
        frame = np.zeros((8, 8, 3), dtype=np.uint8)
        sink.publish(frame, "A", (0, 0, 0), 1.0)
        sink.publish(frame, "B", (0, 0, 0), 1.0)   # dropped: no ack yet
        _app.processEvents()
        self.assertEqual([g[1] for g in got], ["A"])
        sink.ack()
        sink.publish(frame, "C", (0, 0, 0), 1.0)
        _app.processEvents()
        self.assertEqual([g[1] for g in got], ["A", "C"])


class TestQtPreviewSinkRecovery(unittest.TestCase):
    def setUp(self):
        self.sink = QtPreviewSink()
        self.addCleanup(self.sink.deleteLater)
        self.got = []
        self.sink.frame_ready.connect(lambda *a: self.got.append(a))

    def test_bad_frame_is_dropped_without_blocking_later_frames(self):
        with self.assertLogs("mousekontrol", level="ERROR"):
            self.sink.publish(np.zeros((8, 8), dtype=np.uint8), "BAD", (0, 0, 0), 1.0)
        self.sink.publish(np.zeros((8, 8, 3), dtype=np.uint8), "GOOD", (0, 0, 0), 1.0)
        _app.processEvents()
        self.assertEqual([g[1] for g in self.got], ["GOOD"])

    def test_reset_clears_a_stuck_busy_flag(self):
        frame = np.zeros((8, 8, 3), dtype=np.uint8)
        self.sink.publish(frame, "A", (0, 0, 0), 1.0)
        self.sink.reset()
        self.sink.publish(frame, "B", (0, 0, 0), 1.0)
        _app.processEvents()
        self.assertEqual([g[1] for g in self.got], ["A", "B"])


class TestBootstrapLocale(unittest.TestCase):
    def test_spinboxes_use_a_dot_even_when_the_os_locale_uses_a_comma(self):
        previous = QLocale()
        self.addCleanup(QLocale.setDefault, previous)
        QLocale.setDefault(QLocale(QLocale.Turkish))   # what LANG=tr_TR.UTF-8 produces
        before = QDoubleSpinBox()
        self.addCleanup(before.deleteLater)
        self.assertEqual(before.locale().decimalPoint(), ",")   # precondition: the bug exists

        bootstrap_qt()

        spin = QDoubleSpinBox()
        self.addCleanup(spin.deleteLater)
        spin.setRange(0.0, 1.0)
        spin.setDecimals(2)
        self.assertEqual(spin.locale().decimalPoint(), ".")
        spin.lineEdit().selectAll()
        QTest.keyClicks(spin.lineEdit(), "0.3")
        QTest.keyClick(spin.lineEdit(), Qt.Key_Return)
        self.assertAlmostEqual(spin.value(), 0.3)


class TestWindowWithoutService(unittest.TestCase):
    def test_a_window_never_touches_the_systemd_service_on_its_own(self):
        # Every test that closed a window ran the real `systemctl --user stop mousekontrol`.
        window = MainWindow(SettingsModel(Config()), FakeRunner(), QtPreviewSink(), config_path=None)
        with mock.patch("mousekontrol.gui.conflict.subprocess.run") as run:
            window.close()
        run.assert_not_called()


class TestMainWindow(unittest.TestCase):
    def setUp(self):
        self.model = SettingsModel(Config())
        self.runner = FakeRunner()
        self.sink = QtPreviewSink()
        self.window = MainWindow(self.model, self.runner, self.sink, config_path=None)

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.sink.deleteLater()

    def test_has_status_tab_first_and_bottom_buttons(self):
        self.assertEqual(self.window.tabs.tabText(0), "Status")
        self.assertFalse(self.window.save_button.isEnabled())     # nothing dirty yet
        self.assertFalse(self.window.apply_button.isEnabled())    # nothing restart-pending

    def test_dirty_model_enables_save_and_restart_pending_enables_apply(self):
        self.model.set_value("motion.roi_margin_x", 0.4)
        self.window.refresh_buttons()
        self.assertTrue(self.window.save_button.isEnabled())
        self.assertFalse(self.window.apply_button.isEnabled())
        self.model.set_value("camera.fps", 60)
        self.window.refresh_buttons()
        self.assertTrue(self.window.apply_button.isEnabled())

    def test_apply_restarts_runner_and_marks_restarted(self):
        self.model.set_value("camera.fps", 60)
        self.window.refresh_buttons()
        self.window.apply_button.click()
        self.assertEqual(self.runner.restarted, [self.model.config])
        self.assertFalse(self.model.restart_pending())

    def test_apply_failure_shows_banner_and_keeps_restart_pending(self):
        self.runner.restart_error = RuntimeError("previous daemon did not stop")
        self.model.set_value("camera.fps", 60)
        self.window.refresh_buttons()
        self.window.apply_button.click()
        self.assertFalse(self.window.banner.isHidden())
        self.assertIn("did not stop in time", self.window.banner.text())
        self.assertTrue(self.model.restart_pending())

    def test_apply_is_the_retry_path_when_the_daemon_failed_to_start(self):
        self.assertFalse(self.window.apply_button.isEnabled())
        self.runner.error = RuntimeError("no camera")
        self.window.refresh_buttons()
        self.assertTrue(self.window.apply_button.isEnabled())
        self.window.apply_button.click()
        self.assertEqual(len(self.runner.restarted), 1)

    def test_startup_error_found_by_the_watcher_enables_apply(self):
        self.runner.error = RuntimeError("no camera")
        self.window.watch_runner_ready()
        self.assertTrue(wait_until(lambda: self.window.apply_button.isEnabled()))

    def test_apply_resets_a_stuck_sink(self):
        frame = np.zeros((8, 8, 3), dtype=np.uint8)
        got = []
        self.sink.frame_ready.connect(lambda *a: got.append(a))
        self.sink._busy.set()   # stuck: an accepted frame whose ack never came
        self.model.set_value("camera.fps", 60)
        self.window.refresh_buttons()
        self.window.apply_button.click()
        self.sink.publish(frame, "B", (0, 0, 0), 1.0)
        _app.processEvents()
        self.assertEqual([g[1] for g in got], ["B"])

    def _watch(self, runner):
        self.window.show_error(lambda: "stale")
        self.window.watch_runner_ready(runner)
        for _ in range(20):
            QTest.qWait(50)
            if self.window.banner.isHidden() or "could not start" in self.window.banner.text():
                break

    def test_watch_runner_ready_shows_startup_error(self):
        runner = FakeRunner()
        runner.error = RuntimeError("no camera")
        self._watch(runner)
        self.assertFalse(self.window.banner.isHidden())
        self.assertIn("no camera", self.window.banner.text())

    def test_watch_runner_ready_clears_banner_when_daemon_is_up(self):
        runner = FakeRunner()
        runner.daemon = object()
        self._watch(runner)
        self.assertTrue(self.window.banner.isHidden())

    def test_status_tab_acks_even_when_rendering_raises(self):
        self.sink._busy.set()   # a frame was accepted and is awaiting its ack
        with mock.patch.object(QPixmap, "fromImage", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.window.status_tab._on_frame(
                    QImage(4, 4, QImage.Format_RGB888), "X", (0, 0, 0), 1.0)
        self.assertFalse(self.sink._busy.is_set())

    def test_close_stops_the_runner(self):
        self.window.close()
        self.assertGreaterEqual(self.runner.stopped, 1)

    def test_status_text_is_shown(self):
        status = self.window.status_tab
        status._on_frame(QImage(4, 4, QImage.Format_RGB888), "IDLE", (0, 0, 0), 1.0)
        self.assertEqual(status.status_label.text(), "IDLE")
        status._on_frame(QImage(4, 4, QImage.Format_RGB888), "DRAGGING", (0, 0, 0), 1.0)
        self.assertEqual(status.status_label.text(), "DRAGGING")

    def test_status_tab_renders_frames_and_acks(self):
        frame = np.zeros((48, 64, 3), dtype=np.uint8)
        self.sink.publish(frame, "DRAGGING", (255, 0, 255), 29.0)
        _app.processEvents()
        status = self.window.status_tab
        self.assertEqual(status.status_label.text(), "DRAGGING")
        self.assertIn("29", status.fps_label.text())
        self.assertFalse(status.image_label.pixmap().isNull())
        self.sink.publish(frame, "NEXT", (0, 0, 0), 30.0)   # accepted again => ack happened
        _app.processEvents()
        self.assertEqual(status.status_label.text(), "NEXT")


if __name__ == "__main__":
    unittest.main()
