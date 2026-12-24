"""gui/app.py — `mousekontrol-gui` entry point.

IMPORT ORDER MATTERS. cv2 (pulled in by mousekontrol.daemon) points QT_QPA_PLATFORM_PLUGIN_PATH
at its own Qt5 plugins; if that happens before PySide6's QApplication exists, Qt6 cannot find
its platform plugin. So QApplication is created FIRST, then the daemon module (and cv2) is
imported, then the environment variable is put back to what it was. The GUI never calls
cv2.imshow, so cv2's Qt5 is never actually used here.
"""

import os
import sys
from pathlib import Path

_PLUGIN_ENV = "QT_QPA_PLATFORM_PLUGIN_PATH"


def bootstrap_qt():
    from PySide6.QtCore import QLocale
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    saved = os.environ.get(_PLUGIN_ENV)
    app = QApplication.instance() or QApplication(sys.argv)
    # Ties the window to mousekontrol.desktop, which is where Wayland takes the icon from.
    app.setDesktopFileName("mousekontrol")
    app.setWindowIcon(QIcon(str(Path(__file__).resolve().parents[1] / "data" / "mousekontrol.svg")))
    # Spin boxes follow the OS locale (tr_TR shows "0,24" and drops a typed "0.3"), but the
    # YAML config, docs and help text all use dots. Must run before any widget is created.
    QLocale.setDefault(QLocale.c())
    import mousekontrol.daemon  # noqa: F401  (imports cv2)
    if saved is None:
        os.environ.pop(_PLUGIN_ENV, None)
    else:
        os.environ[_PLUGIN_ENV] = saved
    return app


def main() -> int:
    app = bootstrap_qt()
    if sys.argv[1:2] == ["--self-test"]:
        from .self_test import run
        return run(*sys.argv[2:3])

    from PySide6.QtCore import QLockFile
    from PySide6.QtWidgets import QMessageBox

    from ..config import ConfigError, load_config, resolve_config_path
    from ..i18n import set_language, tr
    from .conflict import resolve_service_conflict, stop_service
    from .daemon_runner import DaemonRunner
    from .main_window import MainWindow
    from .qt_preview_sink import QtPreviewSink
    from .settings_model import SettingsModel
    from .tabs_factory import add_settings_tabs

    set_language("auto")  # until the config says otherwise
    config_path = resolve_config_path(None)
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        QMessageBox.critical(None, tr("Invalid settings file"), str(exc))
        return 1
    set_language(config.gui.language)

    if sys.platform == "win32":
        # There is no control socket to find a running copy with. The lock ends with the process.
        Path(config.logging.dir).mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(Path(config.logging.dir) / "mousekontrol.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            QMessageBox.critical(None, tr("MouseKontrol is already running"),
                                 tr("Another MouseKontrol is running. Only one can run at a time."))
            return 1

    def ask_stop_service() -> bool:
        box = QMessageBox()
        box.setWindowTitle(tr("MouseKontrol is already running"))
        box.setText(tr("Another MouseKontrol is running. Only one can run at a time."))
        stop_button = box.addButton(tr("Stop the service and continue"), QMessageBox.AcceptRole)
        box.addButton(tr("Quit"), QMessageBox.RejectRole)
        box.exec()
        return box.clickedButton() is stop_button

    exit_code = resolve_service_conflict(config.control.socket_path, ask_stop_service,
                                         lambda title, text: QMessageBox.critical(None, title, text))
    if exit_code is not None:
        return exit_code

    def confirm_close() -> str:
        box = QMessageBox(window)
        box.setWindowTitle(tr("Unsaved changes"))
        box.setText(tr("Save your changes before closing?"))
        save = box.addButton(tr("Save"), QMessageBox.AcceptRole)
        discard = box.addButton(tr("Don't save"), QMessageBox.DestructiveRole)
        cancel = box.addButton(tr("Cancel"), QMessageBox.RejectRole)
        box.setDefaultButton(save)
        box.setEscapeButton(cancel)
        box.exec()
        return {save: "save", discard: "discard"}.get(box.clickedButton(), "cancel")

    sink = QtPreviewSink()
    # `window` is bound below, before runner.start(), which is the only thing that can fire
    # on_exit (from the daemon thread; notify_runner_exit is thread-safe).
    runner = DaemonRunner(config, sink, on_exit=lambda error: window.notify_runner_exit(error))
    model = SettingsModel(config)
    window = MainWindow(model, runner, sink, config_path, confirm_close=confirm_close,
                        stop_service=stop_service)
    add_settings_tabs(window, model, runner)

    # SIGINT/SIGTERM (Ctrl+C, logout, `kill`, `systemctl --user stop`) used to kill the process
    # outright, skipping Daemon.run()'s finally block: no release_all(), no backend.close(), a
    # stale socket file. Route them through the normal window-close path instead. The no-op
    # timer gives the interpreter regular turns so the Python-level handler runs while Qt's
    # C++ event loop is blocking.
    import signal

    from PySide6.QtCore import QTimer

    signal.signal(signal.SIGINT, lambda *_: window.close_now())
    signal.signal(signal.SIGTERM, lambda *_: window.close_now())
    signal_tick = QTimer()
    signal_tick.timeout.connect(lambda: None)
    signal_tick.start(500)

    runner.start()
    window.show()
    window.watch_runner_ready()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
