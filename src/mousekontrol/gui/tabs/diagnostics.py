"""gui/tabs/diagnostics.py — live measurements vs thresholds, 10 Hz.

daemon.diagnostics_enabled is True only while this tab is visible, so the processor thread does
no diagnostics work otherwise (the headless path pays nothing).
"""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QGroupBox, QLabel, QScrollArea, QVBoxLayout, QWidget

from ...i18n import display_name, tr
from ..widgets import DiagBar


class DiagnosticsTab(QWidget):
    def __init__(self, runner, parent=None):
        super().__init__(parent)
        self._runner = runner
        self.bars = {}
        self._boxes = {}
        self.empty_label = QLabel()
        # Scrollable: all bars together are taller than a small window.
        content = QWidget()
        self._layout = QVBoxLayout(content)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        self._layout.addWidget(self.empty_label)
        self._layout.addStretch(1)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.poll)
        self.retranslate()

    def retranslate(self) -> None:
        self.empty_label.setText(tr(
            "Waiting for a hand (values appear here once the camera sees your hand)"))
        for gesture, box in self._boxes.items():
            box.setTitle(display_name(gesture))
        for bar in self.bars.values():
            bar.update()

    def _daemon(self):
        return self._runner.daemon

    def showEvent(self, event) -> None:
        daemon = self._daemon()
        if daemon is not None:
            daemon.diagnostics_enabled = True
        self._timer.start(100)
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self._timer.stop()
        daemon = self._daemon()
        if daemon is not None:
            daemon.diagnostics_enabled = False
        super().hideEvent(event)

    def poll(self) -> None:
        daemon = self._daemon()
        # DaemonRunner swaps in a fresh Daemon (flag False) on start/restart without a show event.
        if daemon is not None and self.isVisible() and not daemon.diagnostics_enabled:
            daemon.diagnostics_enabled = True
        data = daemon.latest_diagnostics() if daemon is not None else {}
        self.empty_label.setVisible(not data)
        live = set()
        for gesture, measures in data.items():
            box = self._boxes.get(gesture)
            if box is None:
                box = QGroupBox(display_name(gesture))
                box.setLayout(QVBoxLayout())
                self._boxes[gesture] = box
                self._layout.insertWidget(self._layout.count() - 1, box)
            for name, diag in measures.items():
                live.add(f"{gesture}.{name}")
                key = f"{gesture}.{name}"
                bar = self.bars.get(key)
                if bar is None:
                    bar = DiagBar(name)
                    self.bars[key] = bar
                    box.layout().addWidget(bar)
                bar.set_value(diag)
        # After the loops: widgets created above were reparented into a layout, which hides them.
        for key, bar in self.bars.items():
            bar.setVisible(key in live)
        for gesture, box in self._boxes.items():
            box.setVisible(gesture in data)
