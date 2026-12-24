"""gui/widgets.py — SettingRow (one config field) and DiagBar (one live measurement)."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import (QApplication, QCheckBox, QDoubleSpinBox, QHBoxLayout, QLabel,
                               QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget)

from ..i18n import display_name, tr
from .errors import describe_config_error


def _decimals_for(step) -> int:
    if not step:
        return 3
    return max(1, _decimals_of(step))


def _decimals_of(value) -> int:
    return len(f"{value:.6f}".rstrip("0").split(".")[1])


class _WheelNeedsFocus:
    """Mixin: ignore wheel events unless this control (or its embedded line edit) has focus.

    Qt delivers wheel events to the widget under the cursor even when it is unfocused, so
    scrolling a long settings page would silently retune whatever control passes underneath.
    An ignored event propagates to the scroll area, which scrolls instead.
    """

    def wheelEvent(self, event) -> None:
        focused = QApplication.focusWidget()
        if focused is self or (focused is not None and self.isAncestorOf(focused)):
            super().wheelEvent(event)
        else:
            event.ignore()


class GuardedSpinBox(_WheelNeedsFocus, QSpinBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        # Commit on Enter / focus-out: validating every keystroke rejects intermediate
        # prefixes of a valid value (typing "0.25" passes through "0.2").
        self.setKeyboardTracking(False)


class GuardedDoubleSpinBox(_WheelNeedsFocus, QDoubleSpinBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setKeyboardTracking(False)


class GuardedSlider(_WheelNeedsFocus, QSlider):
    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self.setFocusPolicy(Qt.StrongFocus)


class SettingRow(QWidget):
    """label | [slider] control | reset | restart marker, with an error line underneath."""

    def __init__(self, model, section_key, ui_field, on_changed, parent=None):
        super().__init__(parent)
        self._model = model
        self._dotted = f"{section_key}.{ui_field.name}"
        self._meta = ui_field.meta
        self._kind = ui_field.kind
        self._on_changed = on_changed
        self._loading = False
        self._slider = None

        if self._kind == "bool":
            self.control = QCheckBox()
            self.control.setChecked(bool(ui_field.value))
            self.control.toggled.connect(self._edited)
        elif self._kind == "int":
            self.control = GuardedSpinBox()
            self._fit_range(ui_field.value)
            self.control.setSingleStep(int(self._meta.step or 1))
            self.control.setValue(int(ui_field.value))
            self.control.valueChanged.connect(self._edited)
        else:
            self.control = GuardedDoubleSpinBox()
            self._fit_range(ui_field.value)
            self.control.setSingleStep(float(self._meta.step or 0.01))
            self.control.setValue(float(ui_field.value))
            self.control.valueChanged.connect(self._edited)
            self._slider = GuardedSlider(Qt.Horizontal)
            self._steps = max(1, round((self._meta.max - self._meta.min) / (self._meta.step or 0.01)))
            self._slider.setRange(0, self._steps)
            self._slider.valueChanged.connect(self._slider_moved)
            self._sync_slider()

        self.label = QLabel()
        self.reset_button = QPushButton()
        self.reset_button.setFlat(True)
        self.reset_button.clicked.connect(self._reset)
        self.restart_icon = QLabel("↻")
        self.restart_icon.setVisible(self._meta.restart)
        self._error = None  # raw message of the last rejected edit
        self.error_label = QLabel("")
        self.error_label.setStyleSheet("color: #b00020;")
        self.error_label.setWordWrap(True)
        self.error_label.hide()

        row = QHBoxLayout()
        self.label.setMinimumWidth(270)
        row.addWidget(self.label)
        if self._slider is not None:
            row.addWidget(self._slider, 1)
        else:
            row.addStretch(1)
        row.addWidget(self.control)
        row.addWidget(self.reset_button)
        row.addWidget(self.restart_icon)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.addLayout(row)
        layout.addWidget(self.error_label)
        self.retranslate()

    def retranslate(self) -> None:
        self.label.setText(tr(self._meta.label))
        if self._meta.help:
            self.label.setToolTip(tr(self._meta.help))
            self.control.setToolTip(tr(self._meta.help))
        self.reset_button.setText(tr("Default"))
        self.restart_icon.setToolTip(tr("Takes effect after a restart"))
        self._show_error(self._error)

    def _show_error(self, error) -> None:
        self._error = error
        if error:
            self.error_label.setText(describe_config_error(error, self._model.section_of(self._dotted)))
        self.error_label.setVisible(bool(error))

    # --- control <-> model -----------------------------------------------------------------
    def _value(self):
        if self._kind == "bool":
            return self.control.isChecked()
        return self.control.value()

    def _fit_range(self, value) -> None:
        """The usual range and decimals, widened when the config file holds a valid value outside
        them: a spin box silently shows the nearest number it can."""
        low, high = min(self._meta.min, value), max(self._meta.max, value)
        if self._kind == "int":
            self.control.setRange(int(low), int(high))
        else:
            self.control.setDecimals(max(_decimals_for(self._meta.step), _decimals_of(value)))
            self.control.setRange(float(low), float(high))

    def _write_control(self, value) -> None:
        self._loading = True
        try:
            if self._kind == "bool":
                self.control.setChecked(bool(value))
            else:
                self._fit_range(value)
                self.control.setValue(value)
            self._sync_slider()
        finally:
            self._loading = False

    def _sync_slider(self) -> None:
        if self._slider is None:
            return
        step = self._meta.step or 0.01
        position = round((self.control.value() - self._meta.min) / step)
        blocked = self._slider.blockSignals(True)
        self._slider.setValue(max(0, min(self._steps, position)))
        self._slider.blockSignals(blocked)

    def _slider_moved(self, position: int) -> None:
        if self._loading:
            return
        step = self._meta.step or 0.01
        self.control.setValue(round(self._meta.min + position * step, 6))

    def _edited(self, *_args) -> None:
        if self._loading:
            return
        self._sync_slider()
        error = self._model.set_value(self._dotted, self._value())
        self._show_error(error)
        if error:
            self._write_control(self._model.get_value(self._dotted))
        self._on_changed()

    def _reset(self) -> None:
        error = self._model.reset_to_default(self._dotted)
        self._show_error(error)
        self._write_control(self._model.get_value(self._dotted))
        self._on_changed()

    def reload(self) -> None:
        self._show_error(None)
        self._write_control(self._model.get_value(self._dotted))


class DiagBar(QWidget):
    """A horizontal bar for one measurement with a vertical line at the gesture's threshold;
    green while the measurement passes its threshold, red otherwise. An "info" measurement has no
    threshold: no line, neutral color."""

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self._name = name
        self.value = 0.0
        self.limit = 1.0
        self.ok = True
        self.info = False
        self.setMinimumHeight(26)

    def set_value(self, diag) -> None:
        self.value, self.limit, self.ok = diag.value, diag.limit, diag.ok
        self.info = diag.kind == "info"
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        width, height = self.width(), self.height()
        scale = max(abs(self.value), abs(self.limit), 1e-6) * 1.5
        bar_w = int(width * min(1.0, abs(self.value) / scale))
        limit_x = int(width * min(1.0, abs(self.limit) / scale))
        painter.fillRect(0, 0, width, height, QColor(60, 60, 60, 40))
        color = QColor(46, 160, 67) if self.ok else QColor(200, 50, 50)
        painter.fillRect(0, 0, bar_w, height, QColor(110, 130, 160) if self.info else color)
        if not self.info:
            painter.setPen(QColor(255, 255, 255))
            painter.drawLine(limit_x, 0, limit_x, height)
        painter.setPen(self.palette().color(QPalette.WindowText))
        if self.info:
            painter.drawText(6, height - 8, f"{display_name(self._name)}  {self.value:.2f}")
            return
        painter.drawText(6, height - 8, tr(
            "{name}  {value:.2f} (threshold {limit:.2f})",
            name=display_name(self._name), value=self.value, limit=self.limit))
