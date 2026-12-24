"""Language switching, the close prompt and the status tab's daemon states (offscreen Qt)."""
import os
import queue
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import yaml
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from mousekontrol import i18n
from mousekontrol.config import Config, ConfigError, load_config
from mousekontrol.gestures.base import DiagValue
from mousekontrol.gui.main_window import MainWindow
from mousekontrol.gui.qt_preview_sink import QtPreviewSink
from mousekontrol.gui.settings_model import SettingsModel
from mousekontrol.gui.tabs_factory import add_settings_tabs

_app = QApplication.instance() or QApplication([])


class FakeDaemon:
    capture = None

    def __init__(self):
        self.active = False
        self.cmd_queue = queue.Queue()
        self.diagnostics_enabled = False

    def latest_diagnostics(self):
        return {"scroll": {"tilt_deg": DiagValue(1.0, 2.0, "max")}}


class FakeRunner:
    def __init__(self):
        self.daemon, self.error, self.running, self.stopped = FakeDaemon(), None, True, 0

    def is_running(self):
        return self.running

    def stop(self, timeout=10.0):
        self.stopped += 1


class GuiCase(unittest.TestCase):
    def setUp(self):
        self.addCleanup(i18n.set_language, "en")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "config.yaml"
        self.path.write_text("# mine\ncamera:\n  fps: 30\n", encoding="utf-8")
        self.runner, self.answer, self.asked = FakeRunner(), "cancel", 0
        self.model = SettingsModel(Config())
        sink = QtPreviewSink()
        self.addCleanup(sink.deleteLater)
        self.window = MainWindow(self.model, self.runner, sink, self.path, confirm_close=self._confirm)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close_now)
        add_settings_tabs(self.window, self.model, self.runner)

    def _confirm(self):
        self.asked += 1
        return self.answer

    def _choose(self, code):
        combo = self.window.language_combo
        combo.setCurrentIndex(combo.findData(code))


class TestLanguageSwitch(GuiCase):
    def test_switch_is_live_and_saved_without_touching_other_settings(self):
        row = self.window.tabs.widget(1).rows["gestures.pinch_click.click_enter_threshold"]
        row.control.setValue(0.39)   # rejected edit: its message must be translated too
        self.window.tabs.widget(3).poll()
        self.window._on_runner_exited(None)

        self._choose("tr")
        self.assertEqual([self.window.tabs.tabText(i) for i in range(4)],
                         ["Durum", "Hareketler", "Kamera ve imleç", "Tanı"])
        self.assertEqual(self.window.save_button.text(), "Kaydet")
        self.assertEqual(row.label.text(), "Çimdik eşiği")
        self.assertEqual(row.error_label.text(),
                         '"Çimdik eşiği" değeri "Bırakma eşiği" değerinden küçük olmalı.')
        self.assertEqual(self.window.tabs.widget(3)._boxes["scroll"].title(), "Kaydırma")
        self.assertEqual(self.window.banner.text(), "MouseKontrol durdu")
        saved = self.path.read_text(encoding="utf-8")
        self.assertIn("# mine", saved)
        self.assertEqual(yaml.safe_load(saved), {"camera": {"fps": 30}, "gui": {"language": "tr"}})
        self.assertEqual(load_config(self.path).gui.language, "tr")
        self.assertFalse(self.window.save_button.isEnabled())

        self._choose("en")
        self.assertEqual(self.window.tabs.tabText(0), "Status")
        self.assertEqual(row.label.text(), "Pinch threshold")

    def test_scroll_order_error_names_the_settings(self):
        row = self.window.tabs.widget(1).rows["gestures.scroll.curl_max_deg"]
        row.control.setValue(145.0)   # straight_min_deg is 140
        self.assertEqual(row.error_label.text(), '"Ring/little finger curl (deg)" must be lower '
                                                 'than "Index/middle straightness (deg)".')


class TestApplyKeepsControlOn(GuiCase):
    def _apply(self, active):
        self.runner.daemon.active = active
        fresh = FakeDaemon()
        self.runner.restart = lambda config: setattr(self.runner, "daemon", fresh)
        self.model.set_value("camera.fps", 25)
        self.window.refresh_buttons()
        self.window.apply_button.click()
        QTest.qWait(250)
        return list(fresh.cmd_queue.queue)

    def test_active_control_comes_back_after_the_restart(self):
        self.assertEqual(self._apply(True), ["activate"])

    def test_paused_control_stays_paused(self):
        self.assertEqual(self._apply(False), [])


class TestPreviewOnlyWhenVisible(GuiCase):
    def test_flag_follows_the_status_tab(self):
        self.window.show()
        self.assertTrue(self.window.sink.visible)
        self.window.tabs.setCurrentIndex(1)
        self.assertFalse(self.window.sink.visible)
        self.window.tabs.setCurrentIndex(0)
        self.assertTrue(self.window.sink.visible)


class TestStartActive(GuiCase):
    def test_setting_is_saved(self):
        self.window.tabs.widget(2).rows["daemon.start_active"].control.setChecked(True)
        self.assertTrue(self.window.apply_button.isEnabled())
        self.window.save_button.click()
        self.assertIs(load_config(self.path).daemon.start_active, True)


class TestClosePrompt(GuiCase):
    def test_no_question_without_changes(self):
        self.window.close()
        self.assertEqual((self.asked, self.runner.stopped), (0, 1))

    def test_cancel_keeps_the_window_and_the_daemon(self):
        self.model.set_value("camera.fps", 25)
        self.assertFalse(self.window.close())
        self.assertEqual((self.asked, self.runner.stopped), (1, 0))

    def test_save_writes_then_closes(self):
        self.model.set_value("camera.fps", 25)
        self.answer = "save"
        self.assertTrue(self.window.close())
        self.assertEqual(load_config(self.path).camera.fps, 25)
        self.assertEqual(self.runner.stopped, 1)

    def test_discard_closes_without_writing(self):
        self.model.set_value("camera.fps", 25)
        self.answer = "discard"
        self.assertTrue(self.window.close())
        self.assertEqual(load_config(self.path).camera.fps, 30)

    def test_close_now_never_asks(self):
        self.model.set_value("camera.fps", 25)
        self.window.close_now()
        self.assertEqual((self.asked, self.runner.stopped), (0, 1))


class TestStatusStates(GuiCase):
    def test_button_follows_the_daemon(self):
        status, daemon = self.window.status_tab, self.runner.daemon
        self.assertEqual(status.toggle_button.text(), "Activate")
        status.toggle_button.click()
        self.assertEqual(daemon.cmd_queue.get_nowait(), "activate")
        daemon.active = True
        status._poll()
        self.assertEqual(status.toggle_button.text(), "Pause")
        status.toggle_button.click()
        self.assertEqual(daemon.cmd_queue.get_nowait(), "deactivate")

    def test_dead_daemon_is_shown_as_stopped(self):
        status = self.window.status_tab
        self.runner.running = False
        status._poll()
        self.assertEqual(status.status_label.text(), "STOPPED")
        self.assertFalse(status.toggle_button.isEnabled())


class TestBrokenConfigFile(unittest.TestCase):
    def test_malformed_yaml_is_a_config_error(self):
        for content in (b"camera: [1, 2\n", b"camera: \xff\xfe\n"):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "c.yaml"
                path.write_bytes(content)
                with self.assertRaises(ConfigError):
                    load_config(path)


if __name__ == "__main__":
    unittest.main()
