"""gui/qt_preview_sink.py — PreviewSink for the Qt window (see daemon.Daemon's preview_sink).

publish() runs on the Daemon's processor thread and must never block it: it converts the frame
to a QImage COPY (the Daemon keeps mutating its own array) and emits a signal, which Qt queues
to the GUI thread. Backpressure: until the GUI calls ack() after rendering, further frames are
dropped (latest-wins spirit, same as capture.py's single-slot buffer), so a slow GUI can never
grow an unbounded signal queue.
"""

import logging
import threading

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage


class QtPreviewSink(QObject):
    frame_ready = Signal(QImage, str, object, float)

    def __init__(self):
        super().__init__()
        self._busy = threading.Event()
        self._conversion_failed = False
        self.visible = True  # False: the Daemon skips drawing and publishing (see StatusTab)

    def start(self) -> None:
        pass

    def stop(self, timeout: float = 2.0) -> None:
        pass

    def ack(self) -> None:
        self._busy.clear()

    def reset(self) -> None:
        """Recovery: forget an un-acked frame (e.g. before the daemon is restarted)."""
        self._busy.clear()

    def publish(self, image, status_text, status_color, fps) -> None:
        if self._busy.is_set():
            return
        try:
            height, width = image.shape[:2]
            rgb = image[:, :, ::-1].copy()   # BGR -> RGB, contiguous
            qimage = QImage(rgb.data, width, height, 3 * width, QImage.Format_RGB888).copy()
            fps = float(fps)
        except Exception:
            # Never raise into the daemon thread, and never leave _busy set without a pending signal.
            if not self._conversion_failed:
                self._conversion_failed = True
                logging.getLogger("mousekontrol").error(
                    "preview frame conversion failed; dropping bad frames", exc_info=True)
            return
        self._busy.set()
        self.frame_ready.emit(qimage, status_text, status_color, fps)
