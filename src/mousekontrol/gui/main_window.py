"""gui/main_window.py — tabs plus the Save / Revert / Apply bar.

The window owns no daemon logic: it edits config through SettingsModel (live apply), saves via
config_writer, and asks DaemonRunner to restart when a restart-only field changed.
"""

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QHBoxLayout, QLabel, QMainWindow,
                               QMessageBox, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from ..config_writer import save_changes
from ..i18n import LANGUAGES, set_language, tr
from .errors import describe_daemon_error
from .tabs.status import StatusTab


class MainWindow(QMainWindow):
    _READY_TIMEOUT_TICKS = 300   # 100 ms ticks => give up after 30 s

    # Emitted from the daemon thread; Qt queues it onto the GUI thread (see notify_runner_exit).
    runner_exited = Signal(object)

    def __init__(self, model, runner, sink, config_path, parent=None,
                 confirm_close=None, stop_service=None):
        super().__init__(parent)
        self.setWindowTitle("MouseKontrol")
        self.resize(900, 650)
        self.model = model
        self.runner = runner
        self.sink = sink
        self.config_path = config_path
        # () -> "save" | "discard" | "cancel", asked when closing with unsaved changes.
        self._confirm_close = confirm_close
        self._close_now = False  # see close_now()
        # Called once the window is closed. Only app.main() passes the real one, so a window made
        # anywhere else (tests) cannot stop the user's systemd service.
        self._stop_service = stop_service
        self._banner_text = lambda: ""  # re-evaluated when the language changes
        self._tab_titles = []
        self._reactivate = False  # hand control was on when Apply restarted the daemon
        self._ready_timer = None
        self._daemon_down = False   # the daemon exited on its own; Apply becomes the retry path
        self.runner_exited.connect(self._on_runner_exited)

        self.banner = QLabel("")
        self.banner.setStyleSheet("color: white; background: #b00020; padding: 6px;")
        self.banner.hide()

        self.tabs = QTabWidget()
        self.status_tab = StatusTab(runner, sink)
        self.add_tab(self.status_tab, "Status")

        self.save_button = QPushButton()
        self.revert_button = QPushButton()
        self.apply_button = QPushButton()
        self.save_button.clicked.connect(self._save)
        self.revert_button.clicked.connect(self._revert)
        self.apply_button.clicked.connect(self._apply)

        self.language_label = QLabel()
        self.language_combo = QComboBox()
        for code, name in LANGUAGES.items():
            self.language_combo.addItem(name, code)
        self.language_combo.setCurrentIndex(self.language_combo.findData(model.config.gui.language))
        self.language_combo.currentIndexChanged.connect(self._change_language)

        bar = QHBoxLayout()
        bar.addWidget(self.language_label)
        bar.addWidget(self.language_combo)
        bar.addStretch(1)
        for button in (self.revert_button, self.apply_button, self.save_button):
            bar.addWidget(button)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.addWidget(self.banner)
        layout.addWidget(self.tabs, 1)
        layout.addLayout(bar)
        self.setCentralWidget(central)
        self.retranslate()
        self.refresh_buttons()

    def add_tab(self, widget, title) -> None:
        """`title` is the English source text (see i18n.tr)."""
        self._tab_titles.append(title)
        self.tabs.addTab(widget, tr(title))

    def retranslate(self) -> None:
        self.save_button.setText(tr("Save"))
        self.revert_button.setText(tr("Revert"))
        self.apply_button.setText(tr("Apply and restart"))
        self.language_label.setText(tr("Language:"))
        self.language_combo.setItemText(0, tr(LANGUAGES["auto"]))
        self.banner.setText(self._banner_text())
        for index, title in enumerate(self._tab_titles):
            self.tabs.setTabText(index, tr(title))
            self.tabs.widget(index).retranslate()

    def _change_language(self, _index) -> None:
        """Takes effect and is saved at once; it is not part of the Save/Revert bar."""
        code = self.language_combo.currentData()
        self.model.config.gui.language = code
        set_language(code)
        self.retranslate()
        if self.config_path is None:
            return
        try:
            save_changes(self.config_path, {"gui.language": code})
        except Exception as exc:
            QMessageBox.critical(self, tr("Could not save"), str(exc))

    def refresh_buttons(self) -> None:
        dirty = bool(self.model.dirty())
        self.save_button.setEnabled(dirty)
        self.revert_button.setEnabled(dirty)
        needs_retry = self.runner.error is not None or self._daemon_down
        self.apply_button.setEnabled(self.model.restart_pending() or needs_retry)

    def show_error(self, render) -> None:
        """`render()` returns the banner text ("" hides it) in the current language."""
        self._banner_text = render
        self.banner.setText(render())
        self.banner.setVisible(bool(render()))
        self.refresh_buttons()   # a failed daemon makes Apply the retry button

    def notify_runner_exit(self, error) -> None:
        """DaemonRunner on_exit callback; safe from any thread. A shutdown we asked for (window
        close, restart) is not reported -- only the daemon dying or returning on its own."""
        if error is None and self.runner.stop_requested:
            return
        self.runner_exited.emit(error)

    def _on_runner_exited(self, error) -> None:
        self._daemon_down = True
        if error is None:
            self.show_error(lambda: tr("MouseKontrol stopped"))
        else:
            self.show_error(lambda: tr("MouseKontrol stopped: {error}",
                                       error=describe_daemon_error(error)))

    def _save(self) -> bool:
        try:
            save_changes(self.config_path, self.model.dirty())
        except Exception as exc:  # unwritable path, corrupt YAML: file stays untouched
            QMessageBox.critical(self, tr("Could not save"), str(exc))
            return False
        self.model.mark_saved()
        self.refresh_buttons()
        return True

    def _revert(self) -> None:
        self.model.revert()
        self.refresh_buttons()
        for tab_index in range(self.tabs.count()):
            reload = getattr(self.tabs.widget(tab_index), "reload", None)
            if reload is not None:
                reload()

    def _apply(self) -> None:
        # A restart must not silently switch hand control off.
        self._reactivate = self.runner.is_running() and getattr(self.runner.daemon, "active", False)
        self.sink.reset()
        try:
            self.runner.restart(self.model.config)
        except RuntimeError:  # the old daemon is still shutting down
            self.show_error(lambda: tr("The previous session did not stop in time. Try again."))
            return
        self._daemon_down = False
        self.model.mark_restarted()
        self.refresh_buttons()
        self.watch_runner_ready()

    def watch_runner_ready(self, runner=None) -> None:
        """Poll (without blocking the GUI thread) until the daemon is up or failed to start."""
        runner = runner if runner is not None else self.runner
        if self._ready_timer is not None:
            self._ready_timer.stop()
            self._ready_timer.deleteLater()
        timer = QTimer(self)
        timer.setInterval(100)
        remaining = [self._READY_TIMEOUT_TICKS]

        def poll():
            remaining[0] -= 1
            if runner.error is not None:
                error = runner.error
                self.show_error(lambda: tr("MouseKontrol could not start: {error}",
                                           error=describe_daemon_error(error)))
            elif runner.daemon is not None:
                self.show_error(lambda: "")
                if self._reactivate:
                    self._reactivate = False
                    runner.daemon.cmd_queue.put("activate")
            elif remaining[0] > 0:
                return
            timer.stop()

        timer.timeout.connect(poll)
        self._ready_timer = timer
        timer.start()

    def close_now(self) -> None:
        """Close without asking about unsaved changes (SIGTERM / logout must not wait on a dialog)."""
        self._confirm_close = None
        self._close_now = True
        box = QApplication.activeModalWidget()
        if isinstance(box, QDialog):
            # Qt ignores close() on a window that is already closing, i.e. waiting in closeEvent
            # for this box; dismissing the box lets that closeEvent go on.
            box.reject()
        self.close()

    def closeEvent(self, event) -> None:
        if self._confirm_close is not None and self.model.dirty():
            choice = self._confirm_close()
            stay = choice == "cancel" or (choice == "save" and not self._save())
            if stay and not self._close_now:
                event.ignore()
                return
        self.hide()  # stopping can take seconds; do not leave a frozen window on screen
        self.runner.stop()
        # Closing the window must switch MouseKontrol off completely: also stop the systemd
        # user service so nothing keeps running (and holding the camera) in the background.
        if self._stop_service is not None:
            self._stop_service()
        super().closeEvent(event)
