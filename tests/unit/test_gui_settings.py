"""Settings rows/tabs and diagnostics tab (offscreen Qt)."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest import mock

from PySide6.QtCore import QLocale, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QPalette, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QDoubleSpinBox, QSpinBox

from mousekontrol.config import Config
from mousekontrol.gestures.base import DiagValue
from mousekontrol.gui.main_window import MainWindow
from mousekontrol.gui.qt_preview_sink import QtPreviewSink
from mousekontrol.gui.settings_model import SettingsModel
from mousekontrol.gui.tabs_factory import add_settings_tabs
from mousekontrol.gui.tabs.diagnostics import DiagnosticsTab
from mousekontrol.gui.tabs.settings import SettingsTab
from mousekontrol.gui.widgets import DiagBar

_app = QApplication.instance() or QApplication([])


class TestSettingsTab(unittest.TestCase):
    def setUp(self):
        self.config = Config()
        self.model = SettingsModel(self.config)
        self.changes = 0
        self.tab = self._make_tab(("gestures.",))

    def _make_tab(self, prefixes):
        tab = SettingsTab(self.model, prefixes, self._changed)
        self.addCleanup(tab.deleteLater)
        return tab

    def _changed(self):
        self.changes += 1

    def test_one_row_per_ui_field_with_matching_control_types(self):
        rows = self.tab.rows
        self.assertIsInstance(rows["gestures.scroll.invert"].control, QCheckBox)
        self.assertIsInstance(rows["gestures.scroll.enter_frames"].control, QSpinBox)
        self.assertIsInstance(rows["gestures.scroll.notches_per_pixel"].control, QDoubleSpinBox)
        self.assertNotIn("camera.fps", rows)

    def test_changing_a_control_updates_config_live_and_notifies(self):
        spin = self.tab.rows["gestures.scroll.notches_per_pixel"].control
        spin.setValue(0.1)
        self.assertAlmostEqual(self.config.gestures["scroll"].notches_per_pixel, 0.1)
        self.assertGreaterEqual(self.changes, 1)

    def test_checkbox_toggles_bool_field(self):
        box = self.tab.rows["gestures.scroll.invert"].control
        box.setChecked(False)
        self.assertIs(self.config.gestures["scroll"].invert, False)

    def test_invalid_value_shows_error_and_reverts_control(self):
        row = self.tab.rows["gestures.pinch_click.click_enter_threshold"]
        old = self.config.gestures["pinch_click"].click_enter_threshold
        row.control.setValue(0.39)    # exit threshold is 0.32 -> invalid
        self.assertFalse(row.error_label.isHidden())
        self.assertEqual(row.error_label.text(),
                         '"Pinch threshold" must be lower than "Release threshold".')
        self.assertAlmostEqual(row.control.value(), old)
        self.assertAlmostEqual(self.config.gestures["pinch_click"].click_enter_threshold, old)

    def test_valid_edit_clears_previous_error(self):
        row = self.tab.rows["gestures.pinch_click.click_enter_threshold"]
        row.control.setValue(0.39)
        row.control.setValue(0.20)
        self.assertTrue(row.error_label.isHidden())

    def test_reset_button_restores_default(self):
        row = self.tab.rows["gestures.scroll.notches_per_pixel"]
        row.control.setValue(0.1)
        row.reset_button.click()
        self.assertAlmostEqual(self.config.gestures["scroll"].notches_per_pixel, 0.025)
        self.assertAlmostEqual(row.control.value(), 0.025)

    def test_restart_fields_show_restart_marker(self):
        cam = self._make_tab(("camera",))
        self.assertFalse(cam.rows["camera.fps"].restart_icon.isHidden())
        self.assertTrue(self.tab.rows["gestures.scroll.invert"].restart_icon.isHidden())

    def test_reload_pulls_model_values_without_notifying(self):
        self.model.set_value("gestures.scroll.notches_per_pixel", 0.15)
        before = self.changes
        self.tab.reload()
        self.assertAlmostEqual(self.tab.rows["gestures.scroll.notches_per_pixel"].control.value(), 0.15)
        self.assertEqual(self.changes, before)

    def test_invalid_edit_notifies_once_and_writes_the_model_once(self):
        row = self.tab.rows["gestures.pinch_click.click_enter_threshold"]
        with mock.patch.object(self.model, "set_value", wraps=self.model.set_value) as spy:
            row.control.setValue(0.39)
        self.assertEqual(spy.call_count, 1)    # restoring the control must not re-trigger an edit
        self.assertEqual(self.changes, 1)

    def test_slider_and_spinbox_stay_in_sync(self):
        row = self.tab.rows["gestures.scroll.notches_per_pixel"]
        slider = row._slider
        self.assertEqual(slider.value(), 4)    # (0.025 - 0.005) / 0.005
        slider.setValue(10)
        self.assertAlmostEqual(row.control.value(), 0.055)
        self.assertAlmostEqual(self.config.gestures["scroll"].notches_per_pixel, 0.055)
        row.control.setValue(0.105)
        self.assertEqual(slider.value(), 20)

    def test_rejected_edit_moves_slider_back_with_control(self):
        row = self.tab.rows["gestures.pinch_click.click_enter_threshold"]
        row.control.setValue(0.39)
        self.assertEqual(row._slider.value(), 14)    # (0.24 - 0.1) / 0.01

    def test_float_decimals_derive_from_step(self):
        motion = self._make_tab(("motion",))
        self.assertEqual(motion.rows["motion.smooth_beta"].control.decimals(), 3)
        self.assertEqual(self.tab.rows["gestures.pinch_click.click_enter_threshold"].control.decimals(), 2)
        self.assertEqual(self.tab.rows["gestures.scroll.notches_per_pixel"].control.decimals(), 3)

    def test_reload_after_model_revert_restores_controls(self):
        self.tab.rows["gestures.scroll.invert"].control.setChecked(False)
        self.model.revert()
        self.tab.reload()
        self.assertTrue(self.tab.rows["gestures.scroll.invert"].control.isChecked())


def wheel_event(delta=120):
    return QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, delta),
                       Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)


def wait_until_true(predicate, timeout_ms=1000):
    waited = 0
    while not predicate() and waited < timeout_ms:
        QTest.qWait(10)
        waited += 10
    return predicate()


class TestWheelGuard(unittest.TestCase):
    """Scrolling a long settings page must never retune the controls passing under the cursor."""

    def setUp(self):
        self.config = Config()
        self.model = SettingsModel(self.config)
        self.changes = 0
        self.tab = SettingsTab(self.model, ("gestures.",), self._changed)
        self.addCleanup(self.tab.deleteLater)
        self.addCleanup(self.tab.close)
        self.tab.show()
        self.row = self.tab.rows["gestures.pinch_click.click_enter_threshold"]
        self.stored = self.config.gestures["pinch_click"].click_enter_threshold

    def _changed(self):
        self.changes += 1

    def _focus(self, widget):
        widget.setFocus()
        self.assertTrue(wait_until_true(lambda: QApplication.focusWidget() is not None
                                        and (QApplication.focusWidget() is widget
                                             or widget.isAncestorOf(QApplication.focusWidget()))))

    def _send(self, widget):
        event = wheel_event()
        QApplication.sendEvent(widget, event)
        return event

    def test_unfocused_spinbox_ignores_wheel_and_event_propagates(self):
        before = self.row.control.value()
        event = self._send(self.row.control)
        self.assertFalse(event.isAccepted())
        self.assertAlmostEqual(self.row.control.value(), before)
        self.assertAlmostEqual(self.config.gestures["pinch_click"].click_enter_threshold, self.stored)
        self.assertEqual(self.changes, 0)

    def test_unfocused_slider_ignores_wheel_and_event_propagates(self):
        before = self.row._slider.value()
        event = self._send(self.row._slider)
        self.assertFalse(event.isAccepted())
        self.assertEqual(self.row._slider.value(), before)
        self.assertAlmostEqual(self.config.gestures["pinch_click"].click_enter_threshold, self.stored)

    def test_unfocused_int_spinbox_ignores_wheel(self):
        control = self.tab.rows["gestures.scroll.enter_frames"].control
        before = control.value()
        event = self._send(control)
        self.assertFalse(event.isAccepted())
        self.assertEqual(control.value(), before)

    def test_focused_spinbox_still_changes_on_wheel(self):
        self._focus(self.row.control)
        before = self.row.control.value()
        event = self._send(self.row.control)
        self.assertTrue(event.isAccepted())
        self.assertAlmostEqual(self.row.control.value(), before + 0.01)

    def test_focused_slider_still_changes_on_wheel(self):
        self._focus(self.row._slider)
        before = self.row._slider.value()
        event = self._send(self.row._slider)
        self.assertTrue(event.isAccepted())
        self.assertGreater(self.row._slider.value(), before)
        self.assertGreater(self.config.gestures["pinch_click"].click_enter_threshold, self.stored)

    def test_controls_take_focus_only_by_click_or_tab(self):
        for widget in (self.row.control, self.row._slider,
                       self.tab.rows["gestures.scroll.enter_frames"].control):
            self.assertEqual(widget.focusPolicy(), Qt.StrongFocus)


class TestTypedEntry(unittest.TestCase):
    def setUp(self):
        from mousekontrol.gui.app import bootstrap_qt

        previous = QLocale()
        self.addCleanup(QLocale.setDefault, previous)
        bootstrap_qt()
        self.config = Config()
        self.model = SettingsModel(self.config)
        self.tab = SettingsTab(self.model, ("gestures.",), lambda: None)
        self.addCleanup(self.tab.deleteLater)

    def test_intermediate_keystrokes_are_not_validated_only_the_committed_value(self):
        # exit threshold must stay > enter (0.24): typing "0.25" passes through the invalid "0.2".
        row = self.tab.rows["gestures.pinch_click.click_exit_threshold"]
        edit = row.control.lineEdit()
        edit.selectAll()
        with mock.patch.object(self.model, "set_value", wraps=self.model.set_value) as spy:
            QTest.keyClicks(edit, "0.25")
            self.assertEqual(spy.call_count, 0)           # nothing applied or rejected mid-typing
            self.assertTrue(row.error_label.isHidden())
            QTest.keyClick(edit, Qt.Key_Return)
        self.assertEqual([c.args[0] for c in spy.call_args_list], ["gestures.pinch_click.click_exit_threshold"])
        self.assertAlmostEqual(spy.call_args_list[0].args[1], 0.25)
        self.assertAlmostEqual(self.config.gestures["pinch_click"].click_exit_threshold, 0.25)
        self.assertTrue(row.error_label.isHidden())


    def test_int_spinbox_also_commits_only_on_enter(self):
        row = self.tab.rows["gestures.scroll.enter_frames"]
        edit = row.control.lineEdit()
        edit.selectAll()
        with mock.patch.object(self.model, "set_value", wraps=self.model.set_value) as spy:
            QTest.keyClicks(edit, "7")
            self.assertEqual(spy.call_count, 0)
            QTest.keyClick(edit, Qt.Key_Return)
        self.assertEqual([(c.args[0], c.args[1]) for c in spy.call_args_list],
                         [("gestures.scroll.enter_frames", 7)])


class TestDiagBarPaint(unittest.TestCase):
    def test_label_uses_the_palette_text_color_not_black(self):
        bar = DiagBar("x")
        self.addCleanup(bar.deleteLater)
        bar.resize(300, 26)
        bar.value, bar.limit = 0.0, 1.0   # no fill: only the translucent background and the label
        palette = bar.palette()
        palette.setColor(QPalette.WindowText, QColor(0, 0, 255))
        bar.setPalette(palette)
        image = bar.grab().toImage()
        blue = sum(1 for x in range(image.width()) for y in range(image.height())
                   if image.pixelColor(x, y).blue() > 200 and image.pixelColor(x, y).red() < 80)
        self.assertGreater(blue, 20)


class FakeDaemon:
    def __init__(self):
        self.diagnostics_enabled = False
        self.diag = {}

    def latest_diagnostics(self):
        return self.diag


class FakeRunner:
    def __init__(self):
        self.daemon = FakeDaemon()
        self.error = None

    def stop(self, timeout=10.0):
        pass

    def is_running(self):
        return True


class TestDiagnosticsTab(unittest.TestCase):
    def _tab(self, runner):
        tab = DiagnosticsTab(runner)
        self.addCleanup(tab.deleteLater)
        self.addCleanup(tab.hide)
        return tab

    def test_tolerates_missing_daemon(self):
        runner = FakeRunner()
        runner.daemon = None
        tab = self._tab(runner)
        tab.show()
        tab.poll()
        tab.hide()
        self.assertFalse(tab.empty_label.isHidden())

    def test_daemon_appearing_while_visible_gets_enabled_and_rendered(self):
        runner = FakeRunner()
        runner.daemon = None
        tab = self._tab(runner)
        tab.show()
        runner.daemon = FakeDaemon()
        runner.daemon.diag = {"scroll": {"x": DiagValue(1.0, 2.0, "max")}}
        tab.poll()
        self.assertTrue(runner.daemon.diagnostics_enabled)
        self.assertIn("scroll.x", tab.bars)

    def test_restarted_daemon_gets_enabled_while_visible(self):
        runner = FakeRunner()
        tab = self._tab(runner)
        tab.show()
        self.assertTrue(runner.daemon.diagnostics_enabled)
        runner.daemon = FakeDaemon()    # DaemonRunner.restart swaps in a fresh Daemon
        tab.poll()
        self.assertTrue(runner.daemon.diagnostics_enabled)

    def test_poll_does_not_enable_diagnostics_while_hidden(self):
        runner = FakeRunner()
        tab = self._tab(runner)
        tab.poll()
        self.assertFalse(runner.daemon.diagnostics_enabled)

    def test_bar_hides_when_its_measure_disappears(self):
        runner = FakeRunner()
        runner.daemon.diag = {"scroll": {"a": DiagValue(1.0, 2.0, "max"),
                                         "b": DiagValue(1.0, 2.0, "max")}}
        tab = self._tab(runner)
        tab.poll()
        self.assertFalse(tab.bars["scroll.b"].isHidden())
        runner.daemon.diag = {"scroll": {"a": DiagValue(1.0, 2.0, "max")}}
        tab.poll()
        self.assertTrue(tab.bars["scroll.b"].isHidden())
        self.assertFalse(tab.bars["scroll.a"].isHidden())
        runner.daemon.diag = {"scroll": {"b": DiagValue(1.0, 2.0, "max")}}
        tab.poll()
        self.assertFalse(tab.bars["scroll.b"].isHidden())

    def test_polling_runs_only_while_visible(self):
        tab = self._tab(FakeRunner())
        self.assertFalse(tab._timer.isActive())
        tab.show()
        self.assertTrue(tab._timer.isActive())
        tab.hide()
        self.assertFalse(tab._timer.isActive())

    def test_gesture_box_hides_when_its_data_disappears(self):
        runner = FakeRunner()
        runner.daemon.diag = {"scroll": {"x": DiagValue(1.0, 2.0, "max")}}
        tab = self._tab(runner)
        tab.show()
        tab.poll()
        box = tab._boxes["scroll"]
        self.assertFalse(box.isHidden())
        runner.daemon.diag = {}
        tab.poll()
        self.assertTrue(box.isHidden())

    def test_enabled_flag_follows_visibility(self):
        runner = FakeRunner()
        tab = self._tab(runner)
        tab.show()
        _app.processEvents()
        self.assertTrue(runner.daemon.diagnostics_enabled)
        tab.hide()
        _app.processEvents()
        self.assertFalse(runner.daemon.diagnostics_enabled)

    def test_poll_builds_bars_and_colors_by_ok(self):
        runner = FakeRunner()
        runner.daemon.diag = {"scroll": {"tilt_deg": DiagValue(50.0, 35.0, "max"),
                                         "together": DiagValue(1.0, 1.35, "max")}}
        tab = self._tab(runner)
        tab.poll()
        self.assertEqual(set(tab.bars), {"scroll.tilt_deg", "scroll.together"})
        self.assertFalse(tab.bars["scroll.tilt_deg"].ok)
        self.assertTrue(tab.bars["scroll.together"].ok)

    def test_no_hand_shows_waiting_message(self):
        runner = FakeRunner()
        tab = self._tab(runner)
        tab.poll()
        self.assertFalse(tab.empty_label.isHidden())
        runner.daemon.diag = {"scroll": {"x": DiagValue(1.0, 2.0, "max")}}
        tab.poll()
        self.assertTrue(tab.empty_label.isHidden())


class TestAddSettingsTabs(unittest.TestCase):
    def test_adds_the_three_tabs_and_revert_reloads_them(self):
        config = Config()
        model = SettingsModel(config)
        runner = FakeRunner()
        window = MainWindow(model, runner, QtPreviewSink(), config_path=None)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        add_settings_tabs(window, model, runner)
        titles = [window.tabs.tabText(i) for i in range(window.tabs.count())]
        self.assertEqual(titles, ["Status", "Gestures", "Camera and cursor", "Diagnostics"])
        gestures_tab = window.tabs.widget(1)
        gestures_tab.rows["gestures.scroll.invert"].control.setChecked(False)
        self.assertTrue(window.revert_button.isEnabled())    # edits reach the Save/Revert bar
        window.revert_button.click()
        self.assertTrue(gestures_tab.rows["gestures.scroll.invert"].control.isChecked())
        self.assertIn("camera.fps", window.tabs.widget(2).rows)


class TestValuesOutsideTheControlRange(unittest.TestCase):
    """The file may hold valid values the slider cannot reach; the GUI must show them as they are."""

    def setUp(self):
        self.config = Config()
        pinch = self.config.gestures["pinch_click"]
        pinch.drag_dist_threshold, pinch.click_enter_threshold = 100.0, 0.245
        self.config.camera.index = 20
        self.model = SettingsModel(self.config)
        self.tab = SettingsTab(self.model, ("gestures.", "camera"), lambda: None)
        self.addCleanup(self.tab.deleteLater)
        self.rows = self.tab.rows

    def test_the_real_value_is_shown(self):
        for key, value in (("gestures.pinch_click.drag_dist_threshold", 100.0),
                           ("gestures.pinch_click.click_enter_threshold", 0.245),
                           ("camera.index", 20)):
            self.assertAlmostEqual(self.rows[key].control.value(), value, msg=key)
        self.assertEqual(self.model.dirty(), {})

    def test_it_can_be_changed_and_reverted(self):
        row = self.rows["gestures.pinch_click.drag_dist_threshold"]
        row.control.setValue(60.0)
        self.assertEqual(self.config.gestures["pinch_click"].drag_dist_threshold, 60.0)
        self.model.revert()
        row.reload()
        self.assertEqual(row.control.value(), 100.0)

    def test_a_normal_value_keeps_the_normal_range(self):
        control = self.rows["gestures.pinch_click.drag_hold_time"].control
        self.assertEqual((control.minimum(), control.maximum(), control.decimals()), (0.1, 1.5, 2))


class TestInfoBar(unittest.TestCase):
    def test_an_info_value_is_neither_green_nor_red(self):
        colors = {}
        for kind in ("info", "min"):
            bar = DiagBar("edge_margin")
            self.addCleanup(bar.deleteLater)
            bar.resize(300, 26)
            bar.set_value(DiagValue(-0.5, 0.0, kind))
            pixel = bar.grab().toImage().pixelColor(2, 2)
            colors[kind] = (pixel.red(), pixel.green(), pixel.blue())
        self.assertEqual(colors["min"], (200, 50, 50))
        self.assertNotIn(colors["info"], ((200, 50, 50), (46, 160, 67)))


if __name__ == "__main__":
    unittest.main()
