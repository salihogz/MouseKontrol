"""capture.py — Faz 3: camera I/O runs on its own thread, behind an explicit state machine
(CLOSED -> CONNECTING -> RUNNING -> DEGRADED -> RECONNECTING -> RUNNING...), publishing frames
into a single-slot, latest-frame-wins buffer tagged with a monotonic capture timestamp and a
generation id.

Why: before Faz 3, `cap.read()` ran inline in the same loop as MediaPipe inference, gesture
evaluation, and cv2.imshow (daemon.py's old run()) -- any camera hiccup (a single dropped read,
a USB reconnect) stalled the whole pipeline, and a bad read just killed the daemon outright
(Mimari İlke violation: this is exactly the kind of single-point stall the rewrite exists to
eliminate). Splitting capture onto its own thread means a stuck/reconnecting camera no longer
blocks (or crashes) frame processing; the processor instead just sees "no new frame yet" and
can react deliberately (release any held button -- no stuck button invariant -- and keep the
control UI responsive) instead of hanging.
"""

import enum
import logging
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

import cv2

from .camera_controls import set_exposure_dynamic_framerate

logger = logging.getLogger("mousekontrol")


class CaptureState(enum.Enum):
    CLOSED = "CLOSED"
    CONNECTING = "CONNECTING"
    RUNNING = "RUNNING"
    DEGRADED = "DEGRADED"
    RECONNECTING = "RECONNECTING"


@dataclass
class Frame:
    image: object  # np.ndarray (BGR); left untyped to avoid importing numpy just for the hint
    captured_at_ns: int  # time.monotonic_ns() at the moment cap.read() returned this frame
    generation: int  # bumped every time the underlying camera device is (re)opened


@dataclass
class FrameBufferStats:
    """Snapshot of LatestFrameBuffer's counters (Faz 3 acceptance telemetry). Deliberately a
    read-only value object, not live mutable ints on the buffer itself -- callers (daemon.py's
    [STATS] log line) shouldn't be able to mutate capture-thread-owned counters, and a single
    stats() call takes one lock acquisition for an atomic snapshot of all three instead of three
    separate (individually locked, and therefore individually torn) attribute reads."""
    frames_captured: int
    frames_consumed: int
    frames_overwritten: int


class LatestFrameBuffer:
    """Single-slot, latest-frame-wins hand-off between the capture thread and the processor.

    No queue/backlog on purpose: if the processor is slower than the camera, it should always
    work on the newest frame, never catch up through a backlog of stale ones. `get()` blocks
    on a condition variable (no busy loop, no polling sleep) until a frame newer than the
    caller's last-seen sequence number arrives, or `timeout` elapses.
    """

    def __init__(self):
        self._cond = threading.Condition()
        self._frame: Optional[Frame] = None
        self._seq = 0
        # Faz 3 acceptance telemetry (see FrameBufferStats): _consumed_seq is the seq of the
        # last frame actually handed out by a successful get() -- NOT the same as "the seq at
        # the moment of the most recent put()". A put() checks it to decide whether the frame it
        # is about to overwrite was ever seen by a consumer.
        self._consumed_seq = 0
        self._frames_captured = 0
        self._frames_consumed = 0
        self._frames_overwritten = 0

    def put(self, frame: Frame) -> None:
        with self._cond:
            self._frames_captured += 1
            # A frame is "overwritten" (lost, never seen by any consumer) only if the slot
            # currently holds one AND that one hasn't been consumed since it was put -- i.e. its
            # seq is still ahead of the last seq a get() call actually returned. Do NOT conflate
            # this with `frames_captured - frames_consumed`: that arithmetic can't distinguish
            # "this frame was skipped" from "this frame just hasn't been picked up by a consumer
            # yet" (e.g. the single frame currently sitting in the slot, still fresh).
            if self._frame is not None and self._seq > self._consumed_seq:
                self._frames_overwritten += 1
            self._frame = frame
            self._seq += 1
            self._cond.notify_all()

    def get(self, after_seq: int, timeout: Optional[float] = None):
        """Returns (frame, seq). On timeout with no new frame, returns (None, after_seq)."""
        with self._cond:
            arrived = self._cond.wait_for(lambda: self._seq > after_seq, timeout=timeout)
            if not arrived:
                return None, after_seq
            self._consumed_seq = self._seq
            self._frames_consumed += 1
            return self._frame, self._seq

    def stats(self) -> FrameBufferStats:
        with self._cond:
            return FrameBufferStats(
                frames_captured=self._frames_captured,
                frames_consumed=self._frames_consumed,
                frames_overwritten=self._frames_overwritten,
            )


def _open_camera(index: int):
    # DirectShow: OpenCV's default on Windows (Media Foundation) can take many seconds to open.
    if sys.platform == "win32":
        return cv2.VideoCapture(index, cv2.CAP_DSHOW)
    return cv2.VideoCapture(index)


def _write_dynamic_framerate(index: int, disable: bool) -> bool:
    return set_exposure_dynamic_framerate(index, enabled=not disable)


class CameraCapture:
    """Owns a cv2.VideoCapture and republishes frames into a LatestFrameBuffer, running its
    own state machine on a dedicated thread. `video_capture_factory` is injectable so unit
    tests can supply a fake camera instead of touching real hardware (see
    tests/unit/test_capture.py)."""

    def __init__(self, camera_cfg, video_capture_factory: Callable[[int], object] = _open_camera,
                 camera_controls: Callable[[int, bool], bool] = None):
        self.cfg = camera_cfg
        # index/width/height/fps are restart-only settings, but self.cfg is the SAME object the
        # GUI edits live: re-reading it in _open() made a USB-hiccup reconnect silently adopt a
        # camera/resolution the user had typed but not applied. Freeze them at construction.
        self._index, self._width = camera_cfg.index, camera_cfg.width
        self._height, self._fps = camera_cfg.height, camera_cfg.fps
        self._video_capture_factory = video_capture_factory
        # (index, disable_dynamic_framerate) -> success; injectable so unit tests never run
        # v4l2-ctl against the real camera. Defaults to the real V4L2 write.
        self._camera_controls = camera_controls or _write_dynamic_framerate
        self.buffer = LatestFrameBuffer()

        self._state = CaptureState.CLOSED
        self._state_lock = threading.Lock()
        self._generation = 0

        self._cap = None
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def state(self) -> CaptureState:
        with self._state_lock:
            return self._state

    def _set_state(self, new_state: CaptureState) -> None:
        with self._state_lock:
            old_state = self._state
            self._state = new_state
        if old_state != new_state:
            logger.info(f"[capture] state: {old_state.value} -> {new_state.value}")

    def start(self) -> None:
        # Fail-fast lifecycle guard (found during Faz 3 code review): stop() can return with
        # the previous capture thread still alive if it's wedged inside a blocking self._cap.
        # read() past its join timeout (see stop()'s docstring/comment below) -- in that case
        # self._cap and self._generation are still owned by that old thread. Silently spawning
        # a second thread here would let both race the same cv2.VideoCapture handle and
        # self._generation concurrently, which is a native-level data race, not a recoverable
        # state. Per Mimari Ilke #6 (fail fast, never a silent fallback), refuse outright
        # instead of either ignoring the call or blocking indefinitely (the old thread's
        # read() may never return).
        if self._thread is not None and self._thread.is_alive():
            raise RuntimeError(
                "CameraCapture.start() called while a previous capture thread is still alive "
                "(a prior stop() likely timed out waiting on a blocked camera read) -- refusing "
                "to start a second thread that would race the first over the same camera "
                "handle/generation. Not reachable via today's single-CameraCapture-per-Daemon.run() "
                "usage; guards against a future restart-without-reconstructing path."
            )
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="mousekontrol-capture", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            if self._thread.is_alive():
                # The capture thread is stuck inside a blocking call -- most likely
                # self._cap.read() on a wedged/disconnected device, exactly the scenario Faz 3
                # is meant to survive -- and hasn't noticed _stop_event yet. Do NOT touch
                # self._cap from this (the caller's) thread in that case: cv2.VideoCapture is
                # not documented as thread-safe, so releasing/closing it here while the capture
                # thread might still be inside a read()/isOpened() call on that same object
                # would be a cross-thread native race, not a clean stop. Leave the handle for
                # _run()'s own trailing _close_cap() call to release once (if ever) that
                # blocking call returns and the thread notices the stop event; worst case it's
                # reclaimed by the OS at process exit (the thread is daemon=True).
                logger.warning(
                    "[capture] capture thread did not stop within timeout; leaving the camera "
                    "handle for it to release once its blocking call returns"
                )
                self._set_state(CaptureState.CLOSED)
                return
        self._close_cap()
        self._set_state(CaptureState.CLOSED)

    def _close_cap(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception as exc:
                logger.error(f"[capture] error releasing camera: {exc}")
            self._cap = None

    def _open(self) -> bool:
        cap = None
        try:
            cap = self._video_capture_factory(self._index)
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, self._width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self._height)
            cap.set(cv2.CAP_PROP_FPS, self._fps)
        except Exception as exc:
            logger.warning(f"[capture] camera open raised: {exc}")
            # The factory call itself may have already opened the underlying device before a
            # later .set() call raised -- release it here, or a device that only permits one
            # open handle (most webcams) would stay wedged "busy" on every subsequent
            # reconnect attempt, since `cap` was never assigned to self._cap for anything else
            # to release later.
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
            return False

        try:
            opened = cap.isOpened()
        except Exception:
            opened = False
        if not opened:
            try:
                cap.release()
            except Exception:
                pass
            return False

        # Best-effort: a failure is logged inside and never fails the open. Guarded here too:
        # an uncaught raise would kill this thread for good with the handle still open.
        try:
            self._camera_controls(self._index, self.cfg.disable_dynamic_framerate)
        except Exception as exc:
            logger.warning(f"[capture] camera controls raised: {exc}")

        self._cap = cap
        self._generation += 1
        logger.info(f"[capture] camera opened (index={self._index}, generation={self._generation})")
        return True

    def _backoff_delay(self, attempt: int) -> float:
        schedule = self.cfg.reconnect_backoff_s
        idx = min(attempt, len(schedule) - 1)
        return schedule[idx]

    def _run(self) -> None:
        self._set_state(CaptureState.CONNECTING)
        reconnect_attempt = 0
        consecutive_failures = 0

        while not self._stop_event.is_set():
            state = self.state

            if state in (CaptureState.CONNECTING, CaptureState.RECONNECTING):
                if self._open():
                    self._set_state(CaptureState.RUNNING)
                    reconnect_attempt = 0
                    consecutive_failures = 0
                    continue
                delay = self._backoff_delay(reconnect_attempt)
                logger.warning(f"[capture] camera open failed; retrying in {delay:.1f}s")
                reconnect_attempt += 1
                self._set_state(CaptureState.RECONNECTING)
                if self._stop_event.wait(delay):
                    break
                continue

            # RUNNING or DEGRADED: try to read a frame.
            try:
                ok, image = self._cap.read()
            except Exception as exc:
                logger.warning(f"[capture] camera read raised: {exc}")
                ok, image = False, None
            if image is None or len(image) == 0:
                ok = False  # "success" without an image

            if not ok:
                consecutive_failures += 1
                if state == CaptureState.RUNNING:
                    self._set_state(CaptureState.DEGRADED)
                    logger.warning("[capture] camera read failing")
                if consecutive_failures >= self.cfg.read_failure_threshold:
                    logger.warning(
                        f"[capture] {consecutive_failures} consecutive read failures; reconnecting"
                    )
                    self._close_cap()
                    self._set_state(CaptureState.RECONNECTING)
                    reconnect_attempt = 0
                else:
                    # Transient hiccup, not yet at the reconnect threshold -- avoid a tight
                    # spin on a device returning False continuously without blocking.
                    self._stop_event.wait(0.05)
                continue

            consecutive_failures = 0
            if state == CaptureState.DEGRADED:
                self._set_state(CaptureState.RUNNING)
                logger.info("[capture] camera read recovered")

            self.buffer.put(Frame(image=image, captured_at_ns=time.monotonic_ns(), generation=self._generation))

        self._close_cap()
