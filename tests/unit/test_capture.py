"""Faz 3: CameraCapture / LatestFrameBuffer unit tests. Uses a fake VideoCapture factory
(video_capture_factory=...) so these run with no real camera hardware -- same pattern as
test_input_backend.py's FakeUInput for evdev.
"""
import itertools
import threading
import time
import unittest

import numpy as np

from mousekontrol.capture import CameraCapture, CaptureState, Frame, FrameBufferStats, LatestFrameBuffer
from mousekontrol.config import CameraConfig


def no_controls(index, disable):
    """Stands in for camera_controls so unit tests never touch the real camera via v4l2-ctl."""
    return True


def good_reads(image="frame"):
    """Infinite stream of successful reads. A fake camera returns instantly (no ~33ms/frame
    pacing like a real one does), so any test that keeps running past its first frame needs
    an unbounded supply -- otherwise the capture thread races through a short scripted list
    and starts seeing (False, None), which is a real "camera failing" signal, not a test
    artifact, and correctly flips the state machine to DEGRADED."""
    return itertools.repeat((True, image))


class FakeCap:
    """A fake cv2.VideoCapture. `reads` is an iterable of (ok, image) results, consumed one
    per .read() call; once exhausted, keeps returning (False, None)."""

    def __init__(self, opens=True, reads=None):
        self._opens = opens
        self._reads = iter(reads if reads is not None else [])
        self.released = False

    def isOpened(self):
        return self._opens

    def set(self, *args, **kwargs):
        pass

    def read(self):
        try:
            return next(self._reads)
        except StopIteration:
            return False, None

    def release(self):
        self.released = True


class RaisingSetCap(FakeCap):
    """Simulates a camera whose device opens fine but a later .set(...) call raises (some
    backends throw on an unsupported property/format)."""

    def set(self, *args, **kwargs):
        raise OSError("simulated .set() failure")


class BlockingReadCap(FakeCap):
    """Simulates a wedged camera: .read() blocks indefinitely (like a hung V4L2 driver on
    disconnect) until the test explicitly releases it via `unblock`."""

    def __init__(self, unblock_event, **kwargs):
        super().__init__(**kwargs)
        self._unblock_event = unblock_event

    def read(self):
        self._unblock_event.wait()
        return super().read()


class FakeCapFactory:
    """Returns a pre-scripted sequence of FakeCap instances, one per call (one per camera
    (re)open attempt), and remembers every instance it produced."""

    def __init__(self, caps):
        self._caps = iter(caps)
        self.created = []

    def __call__(self, index):
        cap = next(self._caps)
        self.created.append(cap)
        return cap


def fast_camera_cfg(**overrides):
    cfg = CameraConfig(read_failure_threshold=2, reconnect_backoff_s=[0.01, 0.01], stale_frame_timeout_s=0.2)
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


class TestLatestFrameBuffer(unittest.TestCase):
    def test_get_times_out_when_nothing_put(self):
        buf = LatestFrameBuffer()
        frame, seq = buf.get(after_seq=0, timeout=0.05)
        self.assertIsNone(frame)
        self.assertEqual(seq, 0)

    def test_put_then_get_returns_latest(self):
        buf = LatestFrameBuffer()
        buf.put(Frame(image="a", captured_at_ns=1, generation=1))
        buf.put(Frame(image="b", captured_at_ns=2, generation=1))
        frame, seq = buf.get(after_seq=0, timeout=0.05)
        self.assertEqual(frame.image, "b")  # latest-wins, "a" was never observed
        self.assertEqual(seq, 2)

    def test_get_unblocks_as_soon_as_put_happens(self):
        buf = LatestFrameBuffer()
        result = {}

        def waiter():
            frame, seq = buf.get(after_seq=0, timeout=2.0)
            result["frame"] = frame
            result["seq"] = seq

        t = threading.Thread(target=waiter)
        start = time.monotonic()
        t.start()
        time.sleep(0.05)
        buf.put(Frame(image="x", captured_at_ns=1, generation=1))
        t.join(timeout=2.0)
        elapsed = time.monotonic() - start

        self.assertEqual(result["frame"].image, "x")
        self.assertLess(elapsed, 1.0, "get() should unblock immediately on put(), not poll")

    def test_get_with_already_seen_seq_blocks_for_a_new_one(self):
        buf = LatestFrameBuffer()
        buf.put(Frame(image="a", captured_at_ns=1, generation=1))
        _, seq = buf.get(after_seq=0, timeout=0.05)
        frame, seq2 = buf.get(after_seq=seq, timeout=0.05)  # no new frame since -> times out
        self.assertIsNone(frame)
        self.assertEqual(seq2, seq)

    def test_stats_start_at_zero(self):
        buf = LatestFrameBuffer()
        self.assertEqual(buf.stats(), FrameBufferStats(frames_captured=0, frames_consumed=0, frames_overwritten=0))

    def test_put_put_get_counts_the_first_frame_as_overwritten(self):
        """Faz 3 acceptance telemetry (put -> put -> get): the second put() overwrites a frame
        that no get() ever consumed -- that lost frame must count as overwritten, not just as
        the arithmetic gap between captured and consumed."""
        buf = LatestFrameBuffer()
        buf.put(Frame(image="a", captured_at_ns=1, generation=1))  # never consumed, about to be lost
        buf.put(Frame(image="b", captured_at_ns=2, generation=1))  # overwrites "a"
        frame, _ = buf.get(after_seq=0, timeout=0.05)

        self.assertEqual(frame.image, "b", "sanity: latest-wins still holds")
        stats = buf.stats()
        self.assertEqual(stats.frames_captured, 2)
        self.assertEqual(stats.frames_consumed, 1)
        self.assertEqual(stats.frames_overwritten, 1, "the unconsumed first frame must count as overwritten")

    def test_put_get_put_does_not_count_the_consumed_frame_as_overwritten(self):
        """Faz 3 acceptance telemetry (put -> get -> put): once a get() has actually consumed a
        frame, the next put() replacing it in the slot must NOT count it as overwritten -- it
        was seen by a consumer, it just isn't the current frame anymore."""
        buf = LatestFrameBuffer()
        buf.put(Frame(image="a", captured_at_ns=1, generation=1))
        frame, seq = buf.get(after_seq=0, timeout=0.05)  # consumes "a"
        self.assertEqual(frame.image, "a")
        buf.put(Frame(image="b", captured_at_ns=2, generation=1))  # replaces an already-consumed frame

        stats = buf.stats()
        self.assertEqual(stats.frames_captured, 2)
        self.assertEqual(stats.frames_consumed, 1)
        self.assertEqual(stats.frames_overwritten, 0, "a frame that was already consumed must not count as overwritten")

    def test_frames_captured_and_overwritten_invariant_holds_across_a_mixed_sequence(self):
        """Regression guard for the acceptance decision to define drop_rate over frames_captured
        (not frames_consumed + frames_overwritten): frames_captured must always be >= the sum of
        the other two, since the current slot's frame (if any) is neither consumed nor
        overwritten yet."""
        buf = LatestFrameBuffer()
        buf.put(Frame(image="a", captured_at_ns=1, generation=1))  # captured=1
        buf.put(Frame(image="b", captured_at_ns=2, generation=1))  # captured=2, overwritten=1 ("a" lost)
        buf.get(after_seq=0, timeout=0.05)  # consumes "b" -> consumed=1
        buf.put(Frame(image="c", captured_at_ns=3, generation=1))  # captured=3, "b" was consumed -> no overwrite

        stats = buf.stats()
        self.assertEqual((stats.frames_captured, stats.frames_consumed, stats.frames_overwritten), (3, 1, 1))
        self.assertGreaterEqual(stats.frames_captured, stats.frames_consumed + stats.frames_overwritten)


class TestCameraControlsOnOpen(unittest.TestCase):
    def _capture(self, calls, **cfg):
        def controls(index, disable):
            calls.append((index, disable))
            return True
        factory = FakeCapFactory([FakeCap(reads=good_reads())])
        return CameraCapture(fast_camera_cfg(**cfg), video_capture_factory=factory, camera_controls=controls)

    def test_open_applies_the_configured_dynamic_framerate_setting(self):
        calls = []
        capture = self._capture(calls, index=3, disable_dynamic_framerate=True)
        self.assertTrue(capture._open())
        self.assertEqual(calls, [(3, True)])
        capture.stop()

    def test_open_applies_false_too_so_the_camera_default_is_restored(self):
        calls = []
        capture = self._capture(calls, disable_dynamic_framerate=False)
        self.assertTrue(capture._open())
        self.assertEqual(calls, [(0, False)])
        capture.stop()

    def test_failed_control_write_does_not_fail_the_open(self):
        factory = FakeCapFactory([FakeCap(reads=good_reads())])
        capture = CameraCapture(fast_camera_cfg(), video_capture_factory=factory,
                                camera_controls=lambda index, disable: False)
        self.assertTrue(capture._open())
        capture.stop()

    def test_raising_control_write_does_not_fail_the_open_or_leak_the_handle(self):
        # Regression: an exception here used to escape _open(), kill the capture thread for
        # good and leave the just-opened handle unreleased.
        def boom(index, disable):
            raise UnicodeDecodeError("ascii", b"\xc3", 0, 1, "bad byte")
        factory = FakeCapFactory([FakeCap(reads=good_reads())])
        capture = CameraCapture(fast_camera_cfg(), video_capture_factory=factory, camera_controls=boom)
        self.assertTrue(capture._open())
        capture.stop()

    def test_controls_are_not_touched_when_the_camera_fails_to_open(self):
        calls = []
        factory = FakeCapFactory([FakeCap(opens=False)])
        capture = CameraCapture(fast_camera_cfg(), video_capture_factory=factory,
                                camera_controls=lambda i, d: calls.append((i, d)) or True)
        self.assertFalse(capture._open())
        self.assertEqual(calls, [])


class TestCameraCapture(unittest.TestCase):
    def test_publishes_frames_while_running(self):
        cap = FakeCap(opens=True, reads=good_reads())
        factory = FakeCapFactory([cap])
        capture = CameraCapture(fast_camera_cfg(), video_capture_factory=factory, camera_controls=no_controls)

        capture.start()
        try:
            frame, seq = capture.buffer.get(after_seq=0, timeout=2.0)
            self.assertIsNotNone(frame, "expected a frame to be published")
            self.assertEqual(capture.state, CaptureState.RUNNING)
            self.assertEqual(frame.generation, 1)
        finally:
            capture.stop()

    def test_stop_is_responsive_and_closes_camera(self):
        cap = FakeCap(opens=True, reads=good_reads())
        factory = FakeCapFactory([cap])
        capture = CameraCapture(fast_camera_cfg(), video_capture_factory=factory, camera_controls=no_controls)

        capture.start()
        capture.buffer.get(after_seq=0, timeout=2.0)  # wait until it's actually running
        start = time.monotonic()
        capture.stop(timeout=2.0)
        elapsed = time.monotonic() - start

        self.assertLess(elapsed, 1.5, "stop() should not block for long")
        self.assertEqual(capture.state, CaptureState.CLOSED)
        self.assertTrue(cap.released)

    def test_open_failure_retries_then_succeeds(self):
        failing_cap = FakeCap(opens=False)
        working_cap = FakeCap(opens=True, reads=good_reads())
        factory = FakeCapFactory([failing_cap, working_cap])
        capture = CameraCapture(fast_camera_cfg(), video_capture_factory=factory, camera_controls=no_controls)

        capture.start()
        try:
            frame, _ = capture.buffer.get(after_seq=0, timeout=2.0)
            self.assertIsNotNone(frame, "should eventually recover and publish a frame")
            self.assertEqual(capture.state, CaptureState.RUNNING)
        finally:
            capture.stop()

    def test_reconnects_after_consecutive_read_failures_and_bumps_generation(self):
        # read_failure_threshold=2 (fast_camera_cfg): two (False, None) reads trigger a
        # reconnect -- the first cap is then abandoned for a fresh one.
        first_cap = FakeCap(opens=True, reads=[(True, "f1"), (False, None), (False, None)])
        second_cap = FakeCap(opens=True, reads=[(True, "f2")] * 50)
        factory = FakeCapFactory([first_cap, second_cap])
        capture = CameraCapture(fast_camera_cfg(), video_capture_factory=factory, camera_controls=no_controls)

        capture.start()
        try:
            seq = 0
            last_frame = None
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                frame, seq = capture.buffer.get(after_seq=seq, timeout=0.5)
                if frame is not None:
                    last_frame = frame
                    if frame.generation == 2:
                        break
            self.assertIsNotNone(last_frame)
            self.assertEqual(last_frame.generation, 2, "should have reconnected onto a new generation")
            self.assertTrue(first_cap.released, "the old camera handle must be released on reconnect")
        finally:
            capture.stop()

    def test_stale_generation_frame_is_never_the_latest_after_reconnect(self):
        # Regression guard for the "no stale-generation frame processed" acceptance criterion:
        # once reconnected, the buffer's latest frame must never report the old generation.
        first_cap = FakeCap(opens=True, reads=[(False, None), (False, None)])
        second_cap = FakeCap(opens=True, reads=[(True, "f2")] * 50)
        factory = FakeCapFactory([first_cap, second_cap])
        capture = CameraCapture(fast_camera_cfg(), video_capture_factory=factory, camera_controls=no_controls)

        capture.start()
        try:
            seq = 0
            frame, seq = capture.buffer.get(after_seq=seq, timeout=2.0)
            self.assertIsNotNone(frame)
            self.assertEqual(frame.generation, 2)
        finally:
            capture.stop()

    def test_open_releases_camera_if_set_raises_after_open_succeeds(self):
        """Regression test (Faz 3 code review): _open() used to leak the underlying device
        handle if .set(...) raised after the factory call already opened it -- `cap` was never
        assigned to self._cap, so nothing else could ever release it either, which would wedge
        every subsequent reconnect attempt on a "device busy" error for real single-handle
        webcams."""
        cap = RaisingSetCap(opens=True)
        factory = FakeCapFactory([cap])
        capture = CameraCapture(fast_camera_cfg(), video_capture_factory=factory, camera_controls=no_controls)

        opened = capture._open()

        self.assertFalse(opened)
        self.assertTrue(cap.released, "camera handle must not leak when .set() raises after open")

    def test_stop_does_not_touch_camera_handle_when_capture_thread_is_stuck(self):
        """Regression test (Faz 3 code review): stop() used to unconditionally release the
        camera handle even when the capture thread failed to join in time -- racing with that
        thread's in-flight (blocking) .read() call on the same native cv2.VideoCapture object.
        Now stop() must leave the handle alone in that case and return promptly regardless."""
        unblock = threading.Event()
        cap = BlockingReadCap(unblock, opens=True, reads=good_reads())
        factory = FakeCapFactory([cap])
        capture = CameraCapture(fast_camera_cfg(), video_capture_factory=factory, camera_controls=no_controls)

        capture.start()
        try:
            deadline = time.monotonic() + 2.0
            while capture.state != CaptureState.RUNNING and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(capture.state, CaptureState.RUNNING, "setup: camera should be open before the stuck read")

            start = time.monotonic()
            capture.stop(timeout=0.2)
            elapsed = time.monotonic() - start

            self.assertLess(elapsed, 1.0, "stop() must return promptly even if the thread is stuck")
            self.assertFalse(cap.released, "must not release a handle the stuck thread might still be using")
            self.assertEqual(capture.state, CaptureState.CLOSED)
        finally:
            unblock.set()  # let the background thread's blocking read() return
            if capture._thread is not None:
                capture._thread.join(timeout=2.0)

    def test_start_raises_if_previous_thread_still_alive_after_stop_timeout(self):
        """Regression test (Faz 3 code review): start() used to spawn a second thread with no
        check at all, even if the previous one never noticed stop()'s _stop_event (stuck inside
        a blocking .read()) -- letting two threads race the same cv2.VideoCapture handle and
        self._generation. start() must now fail fast instead."""
        unblock = threading.Event()
        cap = BlockingReadCap(unblock, opens=True, reads=good_reads())
        factory = FakeCapFactory([cap])
        capture = CameraCapture(fast_camera_cfg(), video_capture_factory=factory, camera_controls=no_controls)

        capture.start()
        try:
            deadline = time.monotonic() + 2.0
            while capture.state != CaptureState.RUNNING and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(capture.state, CaptureState.RUNNING, "setup: camera should be open before the stuck read")

            capture.stop(timeout=0.2)  # times out; old thread is stuck inside .read()
            self.assertTrue(capture._thread.is_alive(), "setup: old thread must still be alive for this test")

            with self.assertRaises(RuntimeError):
                capture.start()
        finally:
            unblock.set()  # let the background thread's blocking read() return
            if capture._thread is not None:
                capture._thread.join(timeout=2.0)


class TestEmptyFrames(unittest.TestCase):
    def test_a_successful_read_without_an_image_counts_as_a_failed_one(self):
        reads = itertools.chain([(True, None), (True, np.zeros((0, 0, 3), np.uint8))], good_reads())
        capture = CameraCapture(CameraConfig(), video_capture_factory=lambda index: FakeCap(reads=reads),
                                camera_controls=no_controls)
        images, delivered, put = [], threading.Event(), capture.buffer.put

        def record(frame):
            images.append(frame.image)
            delivered.set()
            put(frame)
        capture.buffer.put = record
        capture.start()
        self.addCleanup(capture.stop)
        self.assertTrue(delivered.wait(2.0))
        self.assertIsInstance(images[0], str)


if __name__ == "__main__":
    unittest.main()
