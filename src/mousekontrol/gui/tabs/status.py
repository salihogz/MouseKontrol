"""gui/tabs/status.py — live preview, status text, FPS, camera state, activate/pause."""

import logging

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ...i18n import tr


class StatusTab(QWidget):
    def __init__(self, runner, sink, parent=None):
        super().__init__(parent)
        self._runner = runner
        self._sink = sink
        self._status = "STARTING"    # untranslated
        self._camera_state = None    # CaptureState value, None = unknown
        self._active = False

        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setMinimumSize(480, 360)
        self.status_label = QLabel()
        self.fps_label = QLabel("FPS: -")
        self.camera_label = QLabel()
        self.toggle_button = QPushButton()
        self.toggle_button.clicked.connect(self._toggle)

        row = QHBoxLayout()
        row.addWidget(self.status_label)
        row.addStretch(1)
        row.addWidget(self.camera_label)
        row.addWidget(self.fps_label)
        row.addWidget(self.toggle_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.image_label, 1)
        layout.addLayout(row)
        self.retranslate()

        sink.frame_ready.connect(self._on_frame)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(250)
        self._poll()

    def retranslate(self) -> None:
        if self.image_label.pixmap().isNull():
            self.image_label.setText(tr("Waiting for the camera..."))
        self.status_label.setText(tr(self._status))
        state = tr(self._camera_state.lower()) if self._camera_state else "-"
        self.camera_label.setText(tr("Camera: {state}", state=state))
        self.toggle_button.setText(tr("Pause") if self._active else tr("Activate"))

    def showEvent(self, event) -> None:
        self._sink.visible = True
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self._sink.visible = False
        super().hideEvent(event)

    def _on_frame(self, qimage, status_text, status_color, fps):
        try:
            pixmap = QPixmap.fromImage(qimage).scaled(
                self.image_label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.image_label.setPixmap(pixmap)
            # "CAMERA <state>" means no frames arrive; the state itself is in camera_label.
            self._status = "NO IMAGE" if status_text.startswith("CAMERA ") else status_text
            self.status_label.setText(tr(self._status))
            self.fps_label.setText(f"FPS: {fps:.0f}")
        finally:
            self._sink.ack()

    def _toggle(self):
        daemon = self._runner.daemon
        if daemon is not None:
            # Not "toggle": the label may lag behind mousekontrolctl by one poll.
            daemon.cmd_queue.put("deactivate" if self._active else "activate")

    def _poll(self):
        daemon = self._runner.daemon
        alive = self._runner.is_running()
        self.toggle_button.setEnabled(daemon is not None and alive)
        self._active = bool(alive and getattr(daemon, "active", False))
        if daemon is None or not alive:
            # Nothing publishes frames now: do not leave the last one looking live.
            self._status = "STARTING" if alive else "STOPPED"
            self._camera_state = None
            self.fps_label.setText("FPS: -")
            self.image_label.clear()
        elif getattr(daemon, "capture", None) is not None:
            try:
                self._camera_state = daemon.status_snapshot().capture_state
            except Exception:
                logging.getLogger("mousekontrol").debug("camera status poll failed", exc_info=True)
        self.retranslate()
