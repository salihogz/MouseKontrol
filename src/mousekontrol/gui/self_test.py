"""gui/self_test.py -- `mousekontrol-gui --self-test [report file]`: does this installation work?

Used by install.sh and the Windows build. Loads everything a start needs except the camera, and
touches neither the user's settings nor (on Linux) the mouse device. Exit code 0 = fine. The
report file exists because a Windows program without a console has no output.
"""

import sys
import tempfile
import traceback
from pathlib import Path

from .. import __version__


def _check() -> None:
    import numpy as np
    from PySide6.QtWidgets import QApplication

    from ..config import load_config
    from ..tracking import HandTracker
    from .daemon_runner import DaemonRunner
    from .main_window import MainWindow
    from .qt_preview_sink import QtPreviewSink
    from .settings_model import SettingsModel
    from .tabs_factory import add_settings_tabs

    with tempfile.TemporaryDirectory() as folder:
        config = load_config(Path(folder) / "config.yaml")
    missing = {"pinch_click", "right_click", "scroll"} - set(config.gestures)
    if missing:
        raise RuntimeError(f"gestures not found: {sorted(missing)}")

    tracker = HandTracker(config.tracking)
    tracker.detect(np.zeros((480, 640, 3), np.uint8))
    tracker.close()

    if sys.platform == "win32":
        from ..input_backend import create_backend
        backend = create_backend(config.input)
        backend.create()
        backend.close()
    else:
        from .. import evdev_backend  # noqa: F401  (the compiled evdev module loads)

    model, sink = SettingsModel(config), QtPreviewSink()
    window = MainWindow(model, DaemonRunner(config, sink), sink, None)
    add_settings_tabs(window, model, window.runner)
    if QApplication.windowIcon().pixmap(32, 32).isNull():
        raise RuntimeError("the icon could not be drawn (Qt's SVG support is missing)")
    window.deleteLater()


def run(report: str | None = None) -> int:
    try:
        _check()
        code, text = 0, f"MouseKontrol {__version__}: self-test OK"
    except Exception:
        code, text = 1, f"MouseKontrol {__version__}: self-test FAILED\n{traceback.format_exc()}"
    text = text.encode("ascii", "backslashreplace").decode("ascii")
    if report:
        Path(report).write_text(text + "\n", encoding="utf-8")
    if sys.stdout is not None:
        print(text)
    return code
