"""daemon.py — orchestration. Faz 2: PyAutoGUI/X11 removed entirely, EvdevBackend (evdev/
uinput) is now the only input backend -- display-server agnostic, no DISPLAY/XWayland/xhost
dependency. Faz 3: camera I/O moved to its own resilient thread (capture.py); this module's
run() loop is now the "processor" -- it consumes frames from a latest-frame-wins buffer via a
blocking, non-busy-loop get() instead of calling cap.read() inline, and no longer dies outright
on a camera hiccup.

Faz 4: headless control. Every controller funnels into ONE cmd_queue the processor thread
alone drains and applies (Mimari İlke: gesture/active state has exactly one owner, the
processor thread -- nothing else mutates it directly):
  - ControlServer (control_server.py): a Unix socket for `mousekontrolctl`, headless-capable.
  - The GUI (gui/, `mousekontrol-gui`): runs this Daemon on its own thread, receives preview
    frames through the optional `preview_sink` and pushes commands onto the same queue. The old
    cv2 preview window (PreviewWindow, `daemon.debug_preview`) was removed in favor of it.
main() also now maps SIGTERM (systemd's default stop signal) onto the same already-tested
KeyboardInterrupt/clean-shutdown path as SIGINT/Ctrl+C -- see main()'s docstring note.
"""

import argparse
import logging
import math
import queue
import signal
import socket
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from . import __version__
from .capture import CameraCapture
from .config import Config, ConfigError, existing_config_path, load_config
from .control_server import ControlServer, ControlServerUnavailable
from .cursor_mapper import CursorMapper, calculate_dist, edge_margin, square_landmarks
from .gestures.base import GestureFrame
from .gestures.registry import build_gesture_list, discover
from .input_backend import InputBackendUnavailable, apply_intents, collapse_moves, create_backend
from .logging_setup import setup_logging
from .tracking import HandTracker

#: Consecutive tracker.detect() errors tolerated (~1 s at 30 fps) before the daemon gives up
#: loudly: a one-off error is skipped, a permanently broken tracker must not look alive.
_MAX_DETECT_FAILURES = 30

#: How long the hand may be missing before gestures are reset and held buttons released. Covers
#: the odd frame on which the model loses a fast or blurred hand (3 frames at 30 fps), which used
#: to split a drag in two. It is also the longest a button stays down after the hand has gone.
_HAND_LOSS_GRACE_S = 0.1


@dataclass
class StatusSnapshot:
    """Read-only status view for ControlServer's `status` command (Faz 4) -- see
    Daemon.status_snapshot()."""
    active: bool
    capture_state: str
    frames_captured: int
    frames_consumed: int
    frames_overwritten: int
    drop_rate: float
    fps: float

# Standard 21-point MediaPipe hand connections (thumb/index/middle/ring/pinky + palm), used
# for manual landmark drawing since mp.solutions.drawing_utils no longer exists (Faz 0).
HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17),
]


def draw_landmarks(frame, landmarks):
    h, w = frame.shape[:2]
    points = [(int(lm.x * w), int(lm.y * h)) for lm in landmarks]
    for a, b in HAND_CONNECTIONS:
        cv2.line(frame, points[a], points[b], (0, 200, 0), 2)
    for x, y in points:
        cv2.circle(frame, (x, y), 4, (0, 255, 0), -1)


class Daemon:
    def __init__(self, config: Config, preview_sink=None):
        self.config = config
        self.logger = setup_logging(config.logging)
        if config.daemon.debug_preview:
            self.logger.warning("[config] daemon.debug_preview is deprecated and ignored: the cv2 "
                                "preview window was removed, use mousekontrol-gui instead")

        self.backend = create_backend(config.input)
        self.backend.create()  # raises InputBackendUnavailable -> fatal startup failure (main())
        self.screen_w, self.screen_h = config.input.virtual_width, config.input.virtual_height

        # The virtual input device exists from here on; if any later construction step fails
        # (missing model, bad gesture config) it must be destroyed, or every failed attempt --
        # the GUI can retry -- would leave another orphan uinput pointer behind.
        self.tracker = None
        try:
            self.mapper = CursorMapper(config.motion, self.screen_w, self.screen_h)
            self.tracker = HandTracker(config.tracking)

            # Faz 5: registry-driven (discovered ∩ config-enabled, sorted by priority descending) —
            # see gestures/registry.py's build_gesture_list(). No gesture class is hardcoded here.
            self.gestures = build_gesture_list(config.gestures)
        except BaseException:
            if self.tracker is not None:
                self.tracker.close()
            self.backend.close()
            raise

        for skipped_name, reason in discover.last_skipped.items():
            self.logger.warning(
                f"[startup] gesture module {skipped_name!r} was skipped at discovery: {reason}"
            )

        # Faz 4: self.active is read cross-thread by ControlServer's status command (a
        # different thread than the one that ever writes it) -- lock-protected property,
        # same rigor/pattern as capture.py's CaptureState property, rather than trusting a
        # bare bool's CPython-incidental atomicity.
        self._active = config.daemon.start_active
        self._active_lock = threading.Lock()
        self.frame_count = 0
        # Bounded (maxlen=60, ~2s at 30fps) -- this daemon is meant to run for hours/days
        # (Faz 3's whole point), so these must never grow unboundedly. Found during a Faz 3
        # code review: as plain lists, appended every frame and only ever read via a [-60:]
        # tail slice, they grew forever -- same rolling-window pattern cursor_mapper.py already
        # uses deque(maxlen=5) for.
        self.perf_times = {"mediapipe": deque(maxlen=60), "processing": deque(maxlen=60)}

        # Faz 3 processor-loop state (see run()): dt is now derived from consecutive frames'
        # captured_at_ns (monotonic, set by capture.py), not wall-clock loop timing -- this
        # stays accurate across a camera stall/reconnect gap instead of reading as a burst of
        # near-zero fps once frames resume.
        self._last_display_frame = None
        self._prev_captured_at_ns = None
        self._last_generation = 0
        self._pipeline_stalled = False
        self._last_fps = 0.0  # Faz 4: exposed via status_snapshot()
        self._hand_seen_at = None  # capture time of the last frame with a hand; None after a reset

        # Faz 4: the single command queue ControlServer (socket) and the GUI
        # both push into -- only run()'s processor thread ever drains/applies it (see
        # _apply_command/_drain_commands). capture/preview/control_server themselves are
        # created and started in run(), not here, matching capture.py's existing pattern of
        # scoping anything that owns a background thread to run()'s try/finally lifetime.
        self.cmd_queue = queue.Queue()
        self.capture = None
        self.preview = None
        # GUI integration: an object with start()/publish(image, status_text, status_color, fps)/
        # stop() and an optional `visible` flag that receives rendered frames (the GUI's Qt sink; None = headless), plus a lock-
        # protected slot of the latest per-gesture diagnostics (computed only while the GUI's
        # Diagnostics tab sets diagnostics_enabled, so the headless path pays nothing).
        self._preview_sink = preview_sink
        self.diagnostics_enabled = False
        self._diag_lock = threading.Lock()
        self._latest_diag = {}
        self._diag_failed = set()  # gestures whose diagnostics() raised (logged once each)
        self._gesture_error_logged_at = {}  # gesture name -> time.monotonic() of its last logged evaluate() failure
        self._detect_failures = 0  # consecutive tracker.detect() errors, see _detect()
        self.control_server = None

        self.logger.info("==============================================")
        self.logger.info(f"  MouseKontrol {__version__}")
        self.logger.info("==============================================")
        self.logger.info(f"[OK] Screen: {self.screen_w}x{self.screen_h}")
        self.logger.info(f"[OK] Mouse Backend: {type(self.backend).__name__}")
        self.logger.info(
            f"[OK] Gestures active: {[g.name for g in self.gestures]}"
        )

    @property
    def active(self) -> bool:
        with self._active_lock:
            return self._active

    @active.setter
    def active(self, value: bool) -> None:
        with self._active_lock:
            self._active = value

    def status_snapshot(self) -> StatusSnapshot:
        """Faz 4: single read-only status view, called by ControlServer's `status` command
        from ITS OWN thread. Combines a few independently-locked cross-thread reads
        (self.active, self.capture.state, self.capture.buffer.stats()) into one API boundary
        instead of ControlServer reaching into Daemon internals directly. The three values
        are not one atomic snapshot (each is read under its own lock, not one shared lock) --
        accepted for telemetry, never used for a correctness-critical decision."""
        buf_stats = self.capture.buffer.stats()
        drop_rate = (
            buf_stats.frames_overwritten / buf_stats.frames_captured
            if buf_stats.frames_captured > 0 else 0.0
        )
        return StatusSnapshot(
            active=self.active,
            capture_state=self.capture.state.value,
            frames_captured=buf_stats.frames_captured,
            frames_consumed=buf_stats.frames_consumed,
            frames_overwritten=buf_stats.frames_overwritten,
            drop_rate=drop_rate,
            fps=self._last_fps,
        )

    def latest_diagnostics(self):
        with self._diag_lock:
            return dict(self._latest_diag)

    def _evaluate_gestures(self, gframe, status_text, status_color):
        """Runs every gesture on one frame. The processor loop is the single point of failure for
        cursor control, so one gesture raising (a bug, or a corrupt landmark) must not end it:
        the error is logged (rate-limited per gesture), the gestures are reset and any held
        button released (Mimari İlke #1), and the loop carries on with the next frame."""
        # Gestures run in priority order; the frame's intents are collected and written together,
        # so when several gestures move the cursor only the last position is sent (writing each
        # one made the cursor hop hand -> lock position on every scrolling frame).
        # Once a higher-priority gesture is mid-click or mid-drag it owns the cursor: a
        # lower-priority gesture's `move` (the scroll re-engage hold pinning the cursor after a
        # scroll) must not drag it back to the hold position every frame -- that made a drag
        # started inside the hold window stick. Its clicks and scrolling are dropped too (a right
        # click in the middle of a drag); only a release always goes through, and a click
        # that overlapped the owner stays cancelled after the owner lets go.
        for gesture in self.gestures:
            held_pointer = getattr(gesture, "held_pointer", None)
            if held_pointer is not None:
                gframe.held_pointer = held_pointer
        cursor_owned = False
        pending = []
        for gesture in self.gestures:
            try:
                intents = gesture.evaluate(gframe)
                if cursor_owned:
                    intents = [i for i in intents if i.kind == "button_up"]
                    if hasattr(gesture, "cancel_click"):
                        gesture.cancel_click()
            except Exception:
                # Written BEFORE the reset: a button_down still pending here would otherwise go
                # out after release_all() and stay held (Mimari İlke #1).
                self._write_intents(pending)
                pending = []
                self._handle_gesture_failure(gesture.name)
                continue
            pending.extend(intents)
            if getattr(gesture, "is_dragging", False) or getattr(gesture, "is_click_state", False):
                cursor_owned = True
            status_text, status_color = self._status_for(gesture, status_text, status_color)
        self._write_intents(pending)
        # Only a drag holds a button across frames. Anything else still down is a release that
        # could not be written; without this it stayed down until the hand left the image.
        if not any(getattr(gesture, "is_dragging", False) for gesture in self.gestures):
            self.backend.release_all()
        return status_text, status_color

    def _write_intents(self, intents) -> None:
        try:
            apply_intents(self.backend, collapse_moves(intents))
        except Exception:
            self._handle_gesture_failure("input backend")

    def _detect(self, image):
        """tracker.detect(), with an error or NaN landmarks treated as "no hand this frame"
        (see _hand_loss_is_short). Re-raises once _MAX_DETECT_FAILURES frames in a row have
        failed."""
        try:
            detection = self.tracker.detect(image)
        except Exception:
            self._detect_failures += 1
            if self._detect_failures >= _MAX_DETECT_FAILURES:
                raise
            self._log_failure("hand tracker", "frame skipped")
            return None
        self._detect_failures = 0
        if detection is not None and not all(
                math.isfinite(p.x) and math.isfinite(p.y) and math.isfinite(p.z) for p in detection.landmarks):
            return None
        return detection

    def _handle_gesture_failure(self, name: str) -> None:
        self._log_failure(name, "resetting gestures")
        self._release_and_reset_gestures()

    def _log_failure(self, name: str, action: str) -> None:
        now = time.monotonic()
        last = self._gesture_error_logged_at.get(name)
        if last is None or now - last >= 30.0:
            self._gesture_error_logged_at[name] = now
            self.logger.error(f"[processor] {name!r} raised; {action} "
                              "(further errors from it are logged at most every 30 s)", exc_info=True)

    def _update_diagnostics(self, gframe):
        snapshot = {}
        for gesture in self.gestures:
            fn = getattr(gesture, "diagnostics", None)
            if fn is None:
                continue
            try:
                snapshot[gesture.name] = fn(gframe)
            except Exception as exc:
                # Diagnostics are a GUI-only convenience and must never be fatal to cursor control.
                if gesture.name not in self._diag_failed:
                    self._diag_failed.add(gesture.name)
                    self.logger.error(
                        f"[diagnostics] {gesture.name}.diagnostics() raised {type(exc).__name__}; "
                        "disabled for this run"
                    )
        with self._diag_lock:
            self._latest_diag = snapshot

    def _clear_diagnostics(self):
        with self._diag_lock:
            self._latest_diag = {}

    def _apply_command(self, cmd: str) -> bool:
        """Applies one control command -- from the GUI or a
        mousekontrolctl command (ControlServer), Faz 4 unifies both onto this single path so
        there is exactly one implementation of "how this daemon is toggled/stopped", always
        run on this (the processor) thread. Returns False if the daemon should stop (a
        'shutdown' command was applied), True otherwise. Only ever called from run()'s loop
        via _drain_commands()."""
        if cmd == "shutdown":
            self.logger.info("[control] shutdown command received")
            return False
        if cmd == "activate":
            self.active = True
        elif cmd == "deactivate":
            if self.active:
                # Release any held button first (Mimari İlke #1), same as the toggle-off path.
                self._release_and_reset_gestures()
            self.active = False
        elif cmd == "toggle":
            if self.active:
                self._release_and_reset_gestures()
            self.active = not self.active
        else:
            self.logger.warning(f"[control] unknown command ignored: {cmd!r}")
        return True

    def _drain_commands(self) -> bool:
        """Applies every command currently queued (non-blocking) via _apply_command(). Called
        once per run() loop iteration -- both the normal per-frame path and the "no new frame
        yet" (camera stalled/reconnecting) path, so control-socket/keyboard commands stay
        responsive even while the camera is down, same reasoning the old _pump_ui() docstring
        gave for key handling. Stops draining (and returns False) as soon as a 'shutdown'
        command is seen -- anything still queued behind it is left for a future run(), not
        applied to a daemon that's already on its way out."""
        while True:
            try:
                cmd = self.cmd_queue.get_nowait()
            except queue.Empty:
                return True
            if not self._apply_command(cmd):
                return False

    def _release_and_reset_gestures(self):
        """Mimari İlke #1 (no stuck button): every gesture is told the hand is gone, then
        fully reset, then the backend releases anything still held. Used by full shutdown,
        the 'm' toggle-to-inactive key, a detected camera stall (Faz 3), AND -- since a Faz 3
        real-world soak test -- the ordinary "no hand" case in run() below, once the hand has
        been missing for longer than _HAND_LOSS_GRACE_S.

        That last one used to call gesture.on_hand_lost() alone, without gesture.reset()
        (a Faz-0-era "known quirk": on_hand_lost() deliberately does NOT clear
        is_click_state/click_lock_pos, only is_dragging -- see pinch_click.py). A 47-minute
        soak test caught its real consequence: when a hand left the camera's view for 43-60s
        and came back still mid-pinch from the gesture's point of view, PinchClickGesture
        replayed a MINUTE-STALE click_lock_pos as an instant spurious click/micro-drag at
        whatever screen position that was, immediately followed by a release. Routing this
        path through a full reset (like every other "hand is gone" path already does) removes
        the stale timer/position entirely. Doing it on the very first lost frame also split a
        drag and flung the pointer after a scroll, hence the grace period: within it nothing is
        touched, so a lock can be at most that much older than the last frame with a hand."""
        # Each gesture is isolated and release_all() sits in a finally: this runs inside the
        # gesture-failure handler and in the shutdown path, where a gesture whose state is
        # already corrupt will often fail in on_hand_lost()/reset() too -- one raise here must
        # neither skip the remaining gestures nor the final button release, nor (on shutdown)
        # the preview/socket/tracker/backend cleanup that follows.
        try:
            for gesture in self.gestures:
                try:
                    intents = gesture.on_hand_lost()
                    apply_intents(self.backend, intents)
                except Exception:
                    self.logger.exception(f"[gesture] {type(gesture).__name__}.on_hand_lost failed")
                try:
                    gesture.reset()
                except Exception:
                    self.logger.exception(f"[gesture] {type(gesture).__name__}.reset failed")
        finally:
            self.backend.release_all()

    def _hand_loss_is_short(self, now: float) -> bool:
        return self._hand_seen_at is not None and now - self._hand_seen_at <= _HAND_LOSS_GRACE_S + 1e-3

    def _reset_after_hand_loss(self):
        self._release_and_reset_gestures()
        self.mapper.reset()
        self._hand_seen_at = None

    def _stop(self):
        """Mimari İlke #3 (centralized shutdown)."""
        self._release_and_reset_gestures()
        self.active = False

    def run(self):
        self.capture = CameraCapture(self.config.camera)
        # Faz 4: created here (not __init__), matching capture's existing pattern of scoping
        # anything owning a background thread to run()'s try/finally lifetime. No preview sink
        # means genuinely headless (cv2 HighGUI/Qt never touched); control.enabled:false means
        # no socket (the GUI's command queue is then the only controller).
        self.preview = self._preview_sink
        self.control_server = ControlServer(self.config.control, self.cmd_queue, self) \
            if self.config.control.enabled and hasattr(socket, "AF_UNIX") else None  # not on Windows

        self.capture.start()
        try:
            if self.preview is not None:
                self.preview.start()
            if self.control_server is not None:
                self.control_server.start()  # may raise ControlServerUnavailable -> main()

            seq = 0
            hand_missing = False  # the previous frame had no hand
            while True:
                if not self._drain_commands():
                    break

                frame, seq = self.capture.buffer.get(seq, timeout=self.config.camera.stale_frame_timeout_s)

                if frame is None:
                    # No new frame within stale_frame_timeout_s: the camera is still
                    # connecting, degraded, or reconnecting (capture.py owns the actual
                    # retry/backoff). Mimari İlke #1 (no stuck button): a stalled pipeline
                    # must not leave a physical button held down mid-drag until the camera
                    # happens to come back.
                    state = self.capture.state
                    # Keyed on "no frame arrived", NOT on state != RUNNING: a capture thread
                    # wedged inside a blocking cap.read() (or one that died) leaves the state
                    # RUNNING while frames stop, and a held button must still be released.
                    if not self._pipeline_stalled:
                        self.logger.warning(f"[processor] no frame from camera (state={state.value})")
                        self._release_and_reset_gestures()
                        self._clear_diagnostics()  # the last values must not look live
                        self._pipeline_stalled = True
                        self._last_fps = 0.0
                    self.backend.release_all()  # retries a release that could not be written
                    if self.preview is not None:
                        if self._last_display_frame is None:
                            self._last_display_frame = np.zeros(
                                (self.config.camera.height, self.config.camera.width, 3), dtype=np.uint8
                            )
                        self.preview.publish(self._last_display_frame, f"CAMERA {state.value}", (0, 0, 255), 0)
                    continue

                # Defensive stale-generation guard (Faz 3 acceptance criterion): with today's
                # single-slot latest-frame-wins buffer this branch is structurally unreachable
                # -- an older generation's frame can never overwrite a newer one already in the
                # slot -- but it documents and locks down the invariant if the buffer ever
                # grows any queuing/backlog behavior later.
                if frame.generation < self._last_generation:
                    continue
                self._last_generation = frame.generation

                if self._prev_captured_at_ns is not None:
                    dt = (frame.captured_at_ns - self._prev_captured_at_ns) / 1e9
                else:
                    dt = 1.0 / 30
                self._prev_captured_at_ns = frame.captured_at_ns
                fps = 1.0 / dt if dt > 0 else 30
                self._last_fps = fps  # Faz 4: exposed via status_snapshot()
                # Monotonic, like dt: hold durations must not jump when the system clock is set.
                curr_time = frame.captured_at_ns / 1e9
                self.frame_count += 1

                if self._pipeline_stalled:
                    self.logger.info("[processor] camera stream resumed; resetting cursor motion state")
                    self.mapper.reset()
                    self._pipeline_stalled = False

                if self.frame_count % 60 == 0:
                    # deque(maxlen=60) already bounds these to the trailing window -- no [-60:]
                    # slice needed (deques don't support slicing anyway).
                    avg_mp = np.mean(self.perf_times["mediapipe"]) * 1000 if self.perf_times["mediapipe"] else 0
                    avg_proc = np.mean(self.perf_times["processing"]) * 1000 if self.perf_times["processing"] else 0
                    # Faz 3 acceptance telemetry: cumulative (since capture.start()), not a
                    # rolling window like avg_mp/avg_proc above -- these are meant to answer "what
                    # fraction of everything the camera has produced so far did the processor ever
                    # see", which a windowed rate would understate right after a reconnect burst.
                    # drop_rate's denominator is frames_captured (the capture side's total), not
                    # frames_consumed + frames_overwritten, per the acceptance decision: the
                    # question this answers is "what % of what the camera produced was lost",
                    # not "what % of what was resolved one way or the other was lost".
                    buf_stats = self.capture.buffer.stats()
                    drop_rate = (
                        buf_stats.frames_overwritten / buf_stats.frames_captured
                        if buf_stats.frames_captured > 0 else 0.0
                    )
                    self.logger.info(
                        f"[STATS] FPS: {int(fps)} | MP: {avg_mp:.1f}ms | Proc: {avg_proc:.1f}ms | "
                        f"cap={buf_stats.frames_captured} consumed={buf_stats.frames_consumed} "
                        f"drop={buf_stats.frames_overwritten} drop_rate={drop_rate * 100:.1f}%"
                    )

                image = cv2.flip(frame.image, 1)
                # Drawing and converting frames nobody sees would cost ~4 ms each.
                show = self.preview is not None and getattr(self.preview, "visible", True)
                h, w = image.shape[:2]

                if not (self.active or show or self.diagnostics_enabled):
                    # Paused and nobody watching: the hand model alone takes half a CPU core.
                    self._reset_after_hand_loss()
                    self._last_display_frame = image
                    continue

                mp_start = time.perf_counter()
                detection = self._detect(image)
                self.perf_times["mediapipe"].append(time.perf_counter() - mp_start)

                proc_start = time.perf_counter()
                status_color = (0, 255, 0) if self.active else (0, 0, 255)
                status_text = "ACTIVE" if self.active else "IDLE"

                if detection is not None:
                    if hand_missing and dt > _HAND_LOSS_GRACE_S:
                        self._reset_after_hand_loss()  # the grace ended while no frames came
                    hand_missing = False
                    self._hand_seen_at = curr_time
                    mcp = detection.landmarks[9]
                    f_x, f_y, _, _ = self.mapper.process(mcp.x, mcp.y, fps)
                    landmarks, hand_size = detection.landmarks, detection.hand_size
                    if self.config.tracking.aspect_correction:
                        landmarks = square_landmarks(landmarks, w, h)
                        hand_size = calculate_dist(landmarks[0], landmarks[9])
                    gframe = GestureFrame(
                        landmarks=landmarks,
                        hand_size=hand_size,
                        cursor=(f_x, f_y),
                        timestamp=curr_time,
                        edge_margin=edge_margin(detection.landmarks),
                    )
                    if self.diagnostics_enabled:
                        self._update_diagnostics(gframe)
                    if self.active:
                        status_text, status_color = self._evaluate_gestures(gframe, status_text, status_color)
                    else:
                        self.backend.release_all()  # retries a release that could not be written

                    if show:
                        draw_landmarks(image, detection.landmarks)
                else:
                    hand_missing = True
                    if not self._hand_loss_is_short(curr_time):
                        self._clear_diagnostics()
                        # Full reset (not just on_hand_lost()), see _release_and_reset_gestures()'s
                        # docstring -- fixes the stale click_lock_pos/hold-duration bug a Faz 3
                        # soak test found.
                        self._reset_after_hand_loss()

                if show:
                    mx, my = self.config.motion.roi_margin_x, self.config.motion.roi_margin_y
                    cv2.rectangle(image, (int(mx * w), int(my * h)), (int((1 - mx) * w), int((1 - my) * h)), (200, 200, 200), 1)

                self.perf_times["processing"].append(time.perf_counter() - proc_start)
                self._last_display_frame = image

                if show:
                    self.preview.publish(image, status_text, status_color, fps)
        finally:
            # Every step is guarded so one failing teardown can never skip the ones after it,
            # above all backend.close() (releases any held button, frees the uinput device).
            steps = [
                # First: capture.stop can wait 2 s on a stuck camera with a button still held.
                ("gesture release", self._stop),
                ("capture.stop", self.capture.stop),
                ("preview.stop", self.preview.stop if self.preview is not None else None),
                ("control_server.stop",
                 self.control_server.stop if self.control_server is not None else None),
                ("tracker.close", self.tracker.close),
                ("backend.close", self.backend.close),
            ]
            for name, step in steps:
                if step is None:
                    continue
                try:
                    step()
                except Exception:
                    self.logger.exception(f"[shutdown] {name} failed")
            self.logger.info("System Shutdown Cleanly")

    def _status_for(self, gesture, status_text, status_color):
        """Derives UI status text/color from a gesture's post-evaluate() state. Lifecycle
        logging (Locked/Drag started/Drag Released/Quick Click) lives in the gesture itself
        (gestures/pinch_click.py) via the shared "mousekontrol" logger, not here -- keeps a
        single place responsible for narrating each gesture's own events."""
        if getattr(gesture, "is_dragging", False):
            return "DRAGGING", (255, 0, 255)
        if getattr(gesture, "is_scrolling", False):
            return "SCROLLING", (255, 200, 0)
        if getattr(gesture, "is_click_state", False):
            return "HOLDING...", status_color
        return status_text, status_color


def _raise_keyboard_interrupt(signum, frame):
    """Faz 4: systemd's default `systemctl stop`/service-restart signal is SIGTERM, not
    SIGINT -- and Python's default SIGTERM disposition is IMMEDIATE process termination,
    running no `finally:` blocks at all. Left unhandled, that would silently skip
    Daemon.run()'s entire cleanup (capture.stop(), _release_and_reset_gestures() --
    including the button release -- backend.close()) the moment this runs under systemd,
    quietly reintroducing exactly the stuck-button risk Mimari İlke #1 exists to prevent.
    Rather than duplicate main()'s already-written-and-tested KeyboardInterrupt/clean-shutdown
    handling for a second signal, this maps SIGTERM onto the identical path SIGINT/Ctrl+C
    already uses -- raising KeyboardInterrupt here is caught by the same `except
    KeyboardInterrupt: sys.exit(0)` below, after Daemon.run()'s `finally:` has already run."""
    raise KeyboardInterrupt()


def main():
    parser = argparse.ArgumentParser(prog="mousekontrol")
    parser.add_argument("--config", type=str, default=None, help="Path to config.yaml (default: XDG config dir)")
    args = parser.parse_args()

    signal.signal(signal.SIGTERM, _raise_keyboard_interrupt)

    try:
        config = load_config(existing_config_path(args.config))
    except ConfigError as e:
        print(f"[FATAL] Invalid config: {e}", file=sys.stderr)
        sys.exit(1)

    try:
        Daemon(config).run()
    except KeyboardInterrupt:
        # Found during a Faz 3 soak test: Ctrl+C can land while the main thread is blocked
        # inside CameraCapture's buffer.get() wait -- by the time it's raised there,
        # Daemon.run()'s own `finally:` block has ALREADY completed real cleanup (capture.
        # stop(), gesture release, backend.close(), "System Shutdown Cleanly" logged). But
        # KeyboardInterrupt subclasses BaseException, not Exception, so the `except Exception`
        # below never caught it -- it kept propagating past an already-clean shutdown and
        # printed a raw traceback with a nonzero exit code, which looked like a crash even
        # though nothing was actually left in a bad state. Exit 0: this is an expected,
        # user-initiated stop, not an error. Faz 4: this now also catches the translated
        # SIGTERM (see _raise_keyboard_interrupt above) -- same reasoning applies verbatim.
        sys.exit(0)
    except (InputBackendUnavailable, ControlServerUnavailable) as e:
        # Fatal at startup, deliberately not caught by the generic handler below: these are
        # setup/environment problems (udev rule / 'input' group; control socket already in use
        # by another instance), not an unexpected crash.
        print(f"[FATAL] {e}", file=sys.stderr)
        sys.exit(1)
    except Exception:
        logging.getLogger("mousekontrol").critical("CRITICAL ERROR", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
