"""gui/daemon_runner.py — runs a Daemon on its own thread so Qt owns the main thread.

Qt-free on purpose (unit-testable, and Windows packaging reuses it). The Daemon is BUILT inside
the runner thread, not the caller's: Daemon.__init__ opens the input device and loads the
MediaPipe model, either of which can fail (InputBackendUnavailable, missing model) -- that
failure is captured in `error` for the GUI to show instead of crashing the Qt thread.
"""

import logging
import threading
from typing import Callable, Optional


def _default_factory(config, sink):
    from ..daemon import Daemon  # lazy: keeps this module importable without evdev/cv2

    return Daemon(config, preview_sink=sink)


class DaemonRunner:
    def __init__(self, config, preview_sink=None, daemon_factory: Optional[Callable] = None,
                 on_exit: Optional[Callable] = None):
        self._config = config
        self._sink = preview_sink
        self._factory = daemon_factory or _default_factory
        self._on_exit = on_exit
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._generation = 0
        self._stop_requested: Optional[threading.Event] = None
        self._ready = threading.Event()
        self.daemon = None
        self.error: Optional[BaseException] = None

    def start(self) -> None:
        with self._lock:
            self._generation += 1
            generation = self._generation
            self._stop_requested = threading.Event()
            stop_event = self._stop_requested
            self.daemon = None
            self.error = None
            self._ready.clear()
            self._thread = threading.Thread(target=self._run, args=(generation, stop_event), name="daemon-runner", daemon=True)
            self._thread.start()

    def _run(self, generation: int, stop_event: threading.Event) -> None:
        try:
            daemon = self._factory(self._config, self._sink)
            with self._lock:
                if generation != self._generation:
                    stale = True
                else:
                    stale = False
            if stale:
                # Built but never run: release what the constructor opened (uinput device,
                # tracker) instead of dropping it on the floor.
                for closer in (daemon.tracker.close, daemon.backend.close):
                    try:
                        closer()
                    except Exception:
                        logging.getLogger("mousekontrol").exception("closing stale daemon failed")
                return  # stale generation; don't write state
            self.daemon = daemon
            self._ready.set()
            if stop_event.is_set():
                daemon.cmd_queue.put("shutdown")
            daemon.run()
        except BaseException as exc:  # recorded for the GUI; never propagates into Qt
            with self._lock:
                current = generation == self._generation
                if current:
                    self.error = exc
            if current:
                logging.getLogger("mousekontrol").critical("daemon thread crashed", exc_info=True)
        finally:
            self._finished(generation)

    def _finished(self, generation: int) -> None:
        with self._lock:
            if generation != self._generation:
                return  # stale generation; don't invoke on_exit or set ready
            self._ready.set()
            on_exit_fn = self._on_exit
            error_to_report = self.error
        # Call on_exit outside lock to prevent deadlock if it calls start()/restart()
        if on_exit_fn is not None:
            on_exit_fn(error_to_report)

    def wait_ready(self, timeout: float = 15.0) -> bool:
        return self._ready.wait(timeout) and self.error is None

    @property
    def stop_requested(self) -> bool:
        """True once stop() was called for the current run. Lets an on_exit callback tell an
        intentional shutdown (window close, restart) from the daemon dying on its own."""
        stop_event = self._stop_requested
        return stop_event is not None and stop_event.is_set()

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self, timeout: float = 10.0) -> None:
        stop_event = self._stop_requested
        if stop_event is not None:
            stop_event.set()
        daemon = self.daemon
        if daemon is not None:
            # Same single graceful path as SIGTERM/mousekontrolctl shutdown (no stuck button).
            daemon.cmd_queue.put("shutdown")
        if self._thread is not None:
            self._thread.join(timeout)

    def restart(self, new_config=None, timeout: float = 10.0) -> None:
        self.stop(timeout)
        if self.is_running():
            raise RuntimeError("previous daemon did not stop within timeout")
        if new_config is not None:
            self._config = new_config
        self.start()
