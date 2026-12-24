"""daemon.py has no other unit tests -- Daemon.__init__ needs a real camera/mediapipe model/
evdev device, all too heavy for a unit test (see capture.py/input_backend.py for how those
pieces are tested in isolation instead). _release_and_reset_gestures() only touches
self.gestures/self.backend though, so it's tested here by building a bare instance via
__new__() (skipping __init__ entirely) and wiring in fakes.

Regression test for the Faz 3 soak-test finding: a hand leaving the camera's view for 43-60s
and returning replayed a stale click_lock_pos as an instant spurious click at the old screen
position, because the ordinary "no hand detected this frame" path only called
gesture.on_hand_lost() (which deliberately does NOT clear click_lock_pos/is_click_state -- a
Faz-0 "known quirk") without also calling gesture.reset(). Fixed by routing that path through
_release_and_reset_gestures(), which does both -- this test locks that down at the unit level.
"""
import logging
import queue
import threading
import unittest
from collections import deque
from unittest.mock import MagicMock, patch

import numpy as np

from mousekontrol.capture import Frame, FrameBufferStats
from mousekontrol.cursor_mapper import Point
from mousekontrol.daemon import Daemon, _raise_keyboard_interrupt, main
from mousekontrol.gestures.base import DiagValue
from mousekontrol.intents import Intent


class FakeGesture:
    def __init__(self):
        self.on_hand_lost_calls = 0
        self.reset_calls = 0

    def on_hand_lost(self):
        self.on_hand_lost_calls += 1
        return [Intent("button_up")]

    def reset(self):
        self.reset_calls += 1


class FakeBackend:
    def __init__(self):
        self.applied_intents = []
        self.release_all_calls = 0

    def move_abs(self, x, y):
        self.applied_intents.append(("move", x, y))

    def button_down(self, button="left"):
        self.applied_intents.append(("button_down", button))

    def button_up(self, button="left"):
        self.applied_intents.append(("button_up", button))

    def click(self, x, y, button="left"):
        self.applied_intents.append(("click", x, y, button))

    def scroll(self, delta):
        self.applied_intents.append(("scroll", delta))

    def release_all(self):
        self.release_all_calls += 1

    def close(self):
        self.close_calls = getattr(self, "close_calls", 0) + 1


class FakeTracker:
    def __init__(self):
        self.close_calls = 0

    def close(self):
        self.close_calls += 1


def make_bare_daemon(gestures):
    """A Daemon with only .gestures/.backend wired -- everything __init__ would otherwise set
    up (camera, tracker, evdev device, config, logger) is skipped on purpose."""
    daemon = Daemon.__new__(Daemon)
    daemon.gestures = gestures
    daemon.backend = FakeBackend()
    return daemon


def make_command_daemon(gestures=None, active=False):
    """Faz 4: a bare Daemon wired just enough for _apply_command()/_drain_commands() --
    self.active (lock-protected property), self.cmd_queue, plus the same
    .gestures/.backend _release_and_reset_gestures() needs, and a MagicMock logger since
    _apply_command logs on 'shutdown'/unknown commands."""
    daemon = Daemon.__new__(Daemon)
    daemon.gestures = gestures if gestures is not None else []
    daemon.backend = FakeBackend()
    daemon.logger = MagicMock()
    daemon._active = active
    daemon._active_lock = threading.Lock()
    daemon.cmd_queue = queue.Queue()
    return daemon


def make_runnable_daemon(initial_commands=()):
    """Faz 4: a bare Daemon wired with everything run()'s main loop and its `finally:` cleanup
    touch, EXCEPT the real hardware-backed pieces (camera/mediapipe/evdev) -- CameraCapture is
    patched by the caller (see TestShutdownUsesGracefulCleanupPath) since run() constructs one
    itself. control.enabled is false and no preview sink is set, so run() doesn't also need
    ControlServer/a sink wired -- those are exercised for real in
    docs/faz3_acceptance_report.md-style hardware acceptance, not here."""
    daemon = Daemon.__new__(Daemon)
    daemon.config = MagicMock()
    daemon.config.control.enabled = False
    daemon.logger = MagicMock()
    daemon.gestures = []
    daemon.backend = FakeBackend()
    daemon.tracker = FakeTracker()
    daemon._active = False
    daemon._active_lock = threading.Lock()
    daemon.cmd_queue = queue.Queue()
    for cmd in initial_commands:
        daemon.cmd_queue.put(cmd)
    daemon.frame_count = 0
    daemon.perf_times = {"mediapipe": deque(maxlen=60), "processing": deque(maxlen=60)}
    daemon._font = None
    daemon._last_display_frame = None
    daemon._prev_captured_at_ns = None
    daemon._last_generation = 0
    daemon._pipeline_stalled = False
    daemon._last_fps = 0.0
    daemon._hand_seen_at = None
    daemon.capture = None
    daemon.preview = None
    daemon._preview_sink = None
    daemon.diagnostics_enabled = False
    daemon._diag_lock = threading.Lock()
    daemon._latest_diag = {}
    daemon._diag_failed = set()
    daemon._gesture_error_logged_at = {}
    daemon._detect_failures = 0
    daemon.control_server = None
    return daemon


class BrokenCleanupGesture(FakeGesture):
    def on_hand_lost(self):
        raise RuntimeError("corrupt state")

    def reset(self):
        raise RuntimeError("corrupt state")


class TestReleaseAndResetGestures(unittest.TestCase):
    def test_a_raising_gesture_neither_skips_others_nor_the_final_release(self):
        # Regression: one raise here used to skip the remaining gestures and
        # backend.release_all(), and escaped into the failure handler / shutdown path.
        good = FakeGesture()
        daemon = make_bare_daemon([BrokenCleanupGesture(), good])

        with self.assertLogs(level="ERROR"):
            daemon.logger = logging.getLogger("test_release_isolation")
            daemon._release_and_reset_gestures()

        self.assertEqual(good.on_hand_lost_calls, 1)
        self.assertEqual(good.reset_calls, 1)
        self.assertEqual(daemon.backend.release_all_calls, 1)

    def test_calls_on_hand_lost_then_reset_on_every_gesture(self):
        gesture = FakeGesture()
        daemon = make_bare_daemon([gesture])

        daemon._release_and_reset_gestures()

        self.assertEqual(gesture.on_hand_lost_calls, 1)
        self.assertEqual(gesture.reset_calls, 1, "reset() must be called, not just on_hand_lost()")

    def test_applies_intents_returned_by_on_hand_lost(self):
        gesture = FakeGesture()  # returns [Intent("button_up")]
        daemon = make_bare_daemon([gesture])

        daemon._release_and_reset_gestures()

        self.assertIn(("button_up", "left"), daemon.backend.applied_intents)

    def test_calls_backend_release_all(self):
        daemon = make_bare_daemon([FakeGesture()])

        daemon._release_and_reset_gestures()

        self.assertEqual(daemon.backend.release_all_calls, 1)

    def test_resets_every_gesture_even_with_multiple_gestures(self):
        gestures = [FakeGesture(), FakeGesture(), FakeGesture()]
        daemon = make_bare_daemon(gestures)

        daemon._release_and_reset_gestures()

        for gesture in gestures:
            self.assertEqual(gesture.reset_calls, 1)


class TestApplyCommand(unittest.TestCase):
    """Faz 4: _apply_command() is the single path BOTH the control socket (ControlServer) and
    the GUI funnel through -- Mimari İlke: gesture/active state has
    exactly one owner, the processor thread that calls this."""

    def test_activate_sets_active_true(self):
        daemon = make_command_daemon(active=False)
        keep_running = daemon._apply_command("activate")
        self.assertTrue(keep_running)
        self.assertTrue(daemon.active)

    def test_activate_when_already_active_is_a_no_op(self):
        daemon = make_command_daemon(active=True)
        daemon._apply_command("activate")
        self.assertTrue(daemon.active)

    def test_deactivate_releases_gestures_and_sets_active_false(self):
        gesture = FakeGesture()
        daemon = make_command_daemon(gestures=[gesture], active=True)
        daemon._apply_command("deactivate")
        self.assertFalse(daemon.active)
        self.assertEqual(gesture.reset_calls, 1, "must go through the same reset path as the 'm' key")

    def test_deactivate_when_already_inactive_does_not_release_again(self):
        """Mirrors the pre-Faz-4 'm' key behavior: releasing is only meaningful (and only
        logged/applied) when transitioning from active to inactive."""
        gesture = FakeGesture()
        daemon = make_command_daemon(gestures=[gesture], active=False)
        daemon._apply_command("deactivate")
        self.assertEqual(gesture.reset_calls, 0)

    def test_toggle_flips_active_and_releases_when_turning_off(self):
        gesture = FakeGesture()
        daemon = make_command_daemon(gestures=[gesture], active=True)
        daemon._apply_command("toggle")
        self.assertFalse(daemon.active)
        self.assertEqual(gesture.reset_calls, 1)

    def test_toggle_flips_active_without_releasing_when_turning_on(self):
        gesture = FakeGesture()
        daemon = make_command_daemon(gestures=[gesture], active=False)
        daemon._apply_command("toggle")
        self.assertTrue(daemon.active)
        self.assertEqual(gesture.reset_calls, 0)

    def test_shutdown_returns_false_without_touching_active(self):
        daemon = make_command_daemon(active=True)
        keep_running = daemon._apply_command("shutdown")
        self.assertFalse(keep_running)
        self.assertTrue(daemon.active, "shutdown itself doesn't deactivate -- run()'s finally: cleanup does")

    def test_unknown_command_is_ignored_and_keeps_running(self):
        daemon = make_command_daemon()
        keep_running = daemon._apply_command("frobnicate")
        self.assertTrue(keep_running)


class TestDrainCommands(unittest.TestCase):
    def test_applies_all_queued_commands_in_order(self):
        daemon = make_command_daemon(active=False)
        daemon.cmd_queue.put("activate")
        daemon.cmd_queue.put("toggle")  # active -> inactive

        keep_running = daemon._drain_commands()

        self.assertTrue(keep_running)
        self.assertFalse(daemon.active)

    def test_empty_queue_returns_true_without_blocking(self):
        daemon = make_command_daemon()
        self.assertTrue(daemon._drain_commands())

    def test_stops_at_shutdown_leaving_later_commands_unapplied(self):
        daemon = make_command_daemon(active=False)
        daemon.cmd_queue.put("shutdown")
        daemon.cmd_queue.put("activate")  # must NOT be applied -- draining stops at shutdown

        keep_running = daemon._drain_commands()

        self.assertFalse(keep_running)
        self.assertFalse(daemon.active)
        self.assertEqual(daemon.cmd_queue.get_nowait(), "activate", "left in the queue, untouched")


class TestSigtermHandling(unittest.TestCase):
    """Faz 4's most critical fix: systemctl --user stop sends SIGTERM by default, and Python's
    default SIGTERM disposition skips every finally: block (capture.stop(),
    _release_and_reset_gestures() -- including the button release --, backend.close()) --
    silently reintroducing the exact stuck-button risk Mimari İlke #1 exists to prevent. See
    daemon.py's _raise_keyboard_interrupt docstring."""

    def test_sigterm_handler_raises_keyboard_interrupt(self):
        with self.assertRaises(KeyboardInterrupt):
            _raise_keyboard_interrupt(None, None)

    def test_main_registers_sigterm_handler(self):
        with patch("mousekontrol.daemon.load_config", return_value=MagicMock()), patch(
            "mousekontrol.daemon.Daemon"
        ) as mock_daemon_cls, patch("sys.argv", ["mousekontrol"]), patch(
            "mousekontrol.daemon.signal.signal"
        ) as mock_signal:
            mock_daemon_cls.return_value.run.side_effect = KeyboardInterrupt

            with self.assertRaises(SystemExit):
                main()

            import signal as signal_module
            mock_signal.assert_any_call(signal_module.SIGTERM, _raise_keyboard_interrupt)


class TestShutdownUsesGracefulCleanupPath(unittest.TestCase):
    """The invariant the user specifically asked to lock down: a 'shutdown' command applied by
    run()'s own loop (exactly what ControlServer's mousekontrolctl-triggered command, or
    the GUI's window-close, push into cmd_queue -- decision D: ControlServer/
    the GUI never trigger cleanup themselves) goes through the SAME single graceful
    cleanup sequence as SIGINT/SIGTERM, not some separate/shortcut teardown."""

    def test_shutdown_command_triggers_full_cleanup_sequence(self):
        daemon = make_runnable_daemon(initial_commands=["shutdown"])

        with patch("mousekontrol.daemon.CameraCapture") as mock_capture_cls:
            mock_capture = mock_capture_cls.return_value
            daemon.run()

        # _drain_commands() sees "shutdown" on the very first loop iteration, before
        # capture.buffer.get() is ever called -- so the exact frame-processing path doesn't
        # need exercising here, only that the finally: cleanup ran in full.
        mock_capture.start.assert_called_once()
        mock_capture.stop.assert_called_once()
        self.assertEqual(daemon.backend.release_all_calls, 1, "_stop() must release any held button")
        self.assertEqual(daemon.tracker.close_calls, 1)
        self.assertEqual(daemon.backend.close_calls, 1)
        daemon.logger.info.assert_any_call("System Shutdown Cleanly")


class TestMainKeyboardInterruptHandling(unittest.TestCase):
    """Regression test (Faz 3 soak test): Ctrl+C landing inside CameraCapture's buffer.get()
    wait raised KeyboardInterrupt, which does NOT subclass Exception -- so main()'s
    `except Exception` never caught it, and it propagated past an already-clean
    Daemon.run()-finally shutdown as a raw traceback with a nonzero exit code, looking like a
    crash even though nothing was actually left in a bad state. main() must now catch it and
    exit 0."""

    def test_keyboard_interrupt_during_run_exits_zero_without_traceback(self):
        with patch("mousekontrol.daemon.load_config", return_value=MagicMock()), patch(
            "mousekontrol.daemon.Daemon"
        ) as mock_daemon_cls, patch("sys.argv", ["mousekontrol"]), patch(
            "mousekontrol.daemon.signal.signal"
        ):
            # signal.signal patched so this test doesn't leave a real SIGTERM handler
            # registered on the test process -- see TestSigtermHandling for that behavior
            # tested directly.
            mock_daemon_cls.return_value.run.side_effect = KeyboardInterrupt

            with self.assertRaises(SystemExit) as ctx:
                main()

            self.assertEqual(ctx.exception.code, 0, "Ctrl+C is an expected stop, not an error")


class FakeSink:
    def __init__(self):
        self.start_calls = 0
        self.stop_calls = 0
        self.frames = []

    def start(self):
        self.start_calls += 1

    def publish(self, image, status_text, status_color, fps):
        self.frames.append((status_text, fps))

    def stop(self, timeout=2.0):
        self.stop_calls += 1


class ExplodingGesture:
    name = "exploder"

    def __init__(self):
        self.reset_calls = 0
        self.on_hand_lost_calls = 0

    def evaluate(self, frame):
        raise ValueError("boom")

    def on_hand_lost(self):
        self.on_hand_lost_calls += 1
        return [Intent("button_up")]

    def reset(self):
        self.reset_calls += 1


class OkGesture:
    name = "ok"
    is_scrolling = True

    def evaluate(self, frame):
        return [Intent("move", 1.0, 2.0)]

    def on_hand_lost(self):
        return []

    def reset(self):
        pass


class ScriptedGesture(OkGesture):
    name = "scripted"
    is_scrolling = False

    def __init__(self, intents):
        self.intents = intents

    def evaluate(self, frame):
        return list(self.intents)


class DraggingGesture(OkGesture):
    name = "drag"
    is_scrolling = False
    is_dragging = True

    def evaluate(self, frame):
        return [Intent("move", 10.0, 10.0)]


class TestCursorOwnership(unittest.TestCase):
    def test_lower_priority_move_is_dropped_while_a_higher_priority_gesture_is_dragging(self):
        # Regression: the scroll re-engage hold re-pinned the cursor every frame, so a drag
        # started inside the hold window ping-ponged and ended on the hold position.
        daemon = make_runnable_daemon()
        daemon.gestures = [DraggingGesture(), OkGesture()]
        daemon._evaluate_gestures(object(), "ACTIVE", (0, 255, 0))
        self.assertEqual(daemon.backend.applied_intents, [("move", 10.0, 10.0)])

    def _applied(self, *intent_lists):
        daemon = make_runnable_daemon()
        daemon.gestures = [ScriptedGesture(intents) for intents in intent_lists]
        daemon._evaluate_gestures(object(), "ACTIVE", (0, 255, 0))
        return daemon.backend.applied_intents

    def test_only_the_last_gestures_move_is_written_per_frame(self):
        # Writing both made the cursor hop hand -> lock position on every scrolling frame.
        self.assertEqual(
            self._applied([Intent("move", 1.0, 1.0)],
                          [Intent("move", 2.0, 2.0), Intent("scroll", scroll_delta=1)]),
            [("move", 2.0, 2.0), ("scroll", 1)])

    def test_a_move_directly_before_a_click_is_not_written(self):
        self.assertEqual(
            self._applied([Intent("move", 1.0, 1.0)], [Intent("click", 2.0, 2.0, button="right")]),
            [("click", 2.0, 2.0, "right")])

    def test_moves_around_a_button_press_are_kept(self):
        # Drag start: go to the lock position, press THERE, then follow the hand.
        self.assertEqual(
            self._applied([Intent("move", 1.0, 1.0), Intent("button_down"), Intent("move", 5.0, 5.0)]),
            [("move", 1.0, 1.0), ("button_down", "left"), ("move", 5.0, 5.0)])

    def test_a_corrupt_move_does_not_swallow_the_valid_one_before_it(self):
        self.assertEqual(
            self._applied([Intent("move", 1.0, 1.0)], [Intent("move", float("nan"), 2.0)]),
            [("move", 1.0, 1.0)])

    def test_button_press_before_a_failing_gesture_is_not_left_held(self):
        daemon = make_runnable_daemon()
        daemon.gestures = [ScriptedGesture([Intent("button_down")]), ExplodingGesture()]
        daemon._evaluate_gestures(object(), "ACTIVE", (0, 255, 0))
        kinds = [i[0] for i in daemon.backend.applied_intents]
        self.assertEqual(kinds, ["button_down", "button_up"])
        self.assertGreaterEqual(daemon.backend.release_all_calls, 1)


class TestDragOwnsTheMouse(unittest.TestCase):
    def test_a_lower_gesture_can_only_release_during_a_drag(self):
        daemon = make_runnable_daemon()
        daemon.gestures = [DraggingGesture(), ScriptedGesture([
            Intent("click", 2.0, 2.0, button="right"), Intent("scroll", scroll_delta=1),
            Intent("button_up")])]
        daemon._evaluate_gestures(object(), "ACTIVE", (0, 255, 0))
        self.assertEqual(daemon.backend.applied_intents, [("move", 10.0, 10.0), ("button_up", "left")])

    def test_buttons_are_released_before_waiting_for_the_camera(self):
        daemon = make_runnable_daemon(initial_commands=["shutdown"])
        released_at_stop = []
        with patch("mousekontrol.daemon.CameraCapture") as capture:
            capture.return_value.stop.side_effect = (
                lambda: released_at_stop.append(daemon.backend.release_all_calls))
            daemon.run()
        self.assertEqual(released_at_stop, [1])


class TestTrackerFailureIsolation(unittest.TestCase):
    def _run(self, frames, detect):
        daemon = make_runnable_daemon()
        daemon.mapper = MagicMock()
        daemon.tracker.detect = MagicMock(side_effect=detect)
        daemon._active = True
        served = []

        def get(seq, timeout=None):
            served.append(seq)
            if len(served) >= frames:
                daemon.cmd_queue.put("shutdown")
            return Frame(np.zeros((4, 4, 3), np.uint8), len(served) * 33_000_000, 1), seq + 1

        with patch("mousekontrol.daemon.CameraCapture") as capture_cls:
            buffer = capture_cls.return_value.buffer
            buffer.get.side_effect = get
            buffer.stats.return_value = FrameBufferStats(1, 1, 0)
            daemon.run()
        return daemon

    def test_a_single_detect_error_releases_the_button_and_keeps_running(self):
        daemon = self._run(3, [RuntimeError("graph"), None, None])
        self.assertEqual(daemon.tracker.detect.call_count, 3)
        self.assertEqual(daemon.logger.error.call_count, 1)
        self.assertGreaterEqual(daemon.backend.release_all_calls, 1)
        self.assertEqual(daemon._detect_failures, 0, "a good frame resets the counter")

    def test_aspect_correction_switch_reaches_the_gestures(self):
        lm = [Point(0.5, 0.4, 0.0) for _ in range(21)]
        for enabled, expected_y in ((False, 0.4), (True, 0.4 * 480 / 640)):
            daemon = make_runnable_daemon()
            daemon.config.tracking.aspect_correction = enabled
            daemon._active = True
            daemon.mapper = MagicMock()
            daemon.mapper.process.return_value = (1.0, 1.0, 1.0, 1.0)
            daemon.tracker.detect = MagicMock(return_value=MagicMock(landmarks=lm, hand_size=0.2))
            daemon._evaluate_gestures = MagicMock(return_value=("", (0, 0, 0)))

            def get(seq, timeout=None):
                daemon.cmd_queue.put("shutdown")
                return Frame(np.zeros((480, 640, 3), np.uint8), 1, 1), seq + 1

            with patch("mousekontrol.daemon.CameraCapture") as capture_cls:
                capture_cls.return_value.buffer.get.side_effect = get
                daemon.run()
            gframe = daemon._evaluate_gestures.call_args[0][0]
            self.assertAlmostEqual(gframe.landmarks[8].y, expected_y)
            self.assertAlmostEqual(gframe.edge_margin, 0.4)

    def test_a_permanently_broken_tracker_still_stops_the_daemon(self):
        with self.assertRaises(RuntimeError):
            self._run(1000, lambda image: (_ for _ in ()).throw(RuntimeError("graph")))


class TestGestureFailureIsolation(unittest.TestCase):
    """One gesture raising must not end the processor loop (the single point of failure for
    cursor control): log, reset gestures, release the button, keep going."""

    def test_failing_gesture_does_not_raise_and_others_still_run(self):
        daemon = make_runnable_daemon()
        boom, ok = ExplodingGesture(), OkGesture()
        daemon.gestures = [boom, ok]
        text, _ = daemon._evaluate_gestures(object(), "ACTIVE", (0, 255, 0))
        self.assertEqual(text, "SCROLLING")                 # the healthy gesture still ran
        self.assertEqual(daemon.backend.applied_intents[-1][0], "move")

    def test_failure_resets_gestures_and_releases_the_button(self):
        daemon = make_runnable_daemon()
        boom = ExplodingGesture()
        daemon.gestures = [boom]
        daemon._evaluate_gestures(object(), "ACTIVE", (0, 255, 0))
        self.assertEqual(boom.reset_calls, 1)
        self.assertGreaterEqual(daemon.backend.release_all_calls, 1)
        self.assertEqual([i[0] for i in daemon.backend.applied_intents], ["button_up"])

    def test_repeated_failures_are_logged_once_per_interval(self):
        daemon = make_runnable_daemon()
        daemon.gestures = [ExplodingGesture()]
        for _ in range(50):
            daemon._evaluate_gestures(object(), "ACTIVE", (0, 255, 0))
        self.assertEqual(daemon.logger.error.call_count, 1)

    def test_a_backend_error_while_applying_intents_is_isolated_too(self):
        daemon = make_runnable_daemon()
        ok = OkGesture()
        daemon.gestures = [ok]
        daemon.backend.move_abs = MagicMock(side_effect=RuntimeError("uinput gone"))
        daemon._evaluate_gestures(object(), "ACTIVE", (0, 255, 0))
        daemon.logger.error.assert_called_once()


class TestDaemonInitFailureCleanup(unittest.TestCase):
    """If construction fails after the virtual input device was created, that device (and the
    tracker, if it was built) must be closed -- the GUI can retry, and every failed attempt
    used to leak another orphan uinput pointer."""

    def _patched(self, tracker_side_effect=None, gestures_side_effect=None):
        backend = MagicMock()
        tracker = MagicMock()
        patches = [
            patch("mousekontrol.daemon.setup_logging", return_value=MagicMock()),
            patch("mousekontrol.daemon.create_backend", return_value=backend),
            patch("mousekontrol.daemon.CursorMapper"),
            patch("mousekontrol.daemon.HandTracker", side_effect=tracker_side_effect, return_value=tracker),
            patch("mousekontrol.daemon.build_gesture_list", side_effect=gestures_side_effect, return_value=[]),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return backend, tracker

    def test_tracker_failure_closes_the_backend(self):
        backend, _ = self._patched(tracker_side_effect=RuntimeError("model missing"))
        with self.assertRaises(RuntimeError):
            Daemon(MagicMock())
        backend.close.assert_called_once()

    def test_gesture_build_failure_closes_tracker_and_backend(self):
        backend, tracker = self._patched(gestures_side_effect=ValueError("bad gesture"))
        with self.assertRaises(ValueError):
            Daemon(MagicMock())
        tracker.close.assert_called_once()
        backend.close.assert_called_once()

    def _logger_for_init(self, debug_preview):
        logger = MagicMock()
        backend = MagicMock()
        patches = [
            patch("mousekontrol.daemon.setup_logging", return_value=logger),
            patch("mousekontrol.daemon.create_backend", return_value=backend),
            patch("mousekontrol.daemon.CursorMapper"),
            patch("mousekontrol.daemon.HandTracker"),
            patch("mousekontrol.daemon.build_gesture_list", return_value=[]),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        config = MagicMock()
        config.daemon.debug_preview = debug_preview
        Daemon(config)
        return logger

    def test_deprecated_debug_preview_logs_a_warning(self):
        logger = self._logger_for_init(True)
        messages = " ".join(str(c.args[0]) for c in logger.warning.call_args_list)
        self.assertIn("debug_preview", messages)
        self.assertIn("mousekontrol-gui", messages)

    def test_no_deprecation_warning_when_debug_preview_is_off(self):
        logger = self._logger_for_init(False)
        messages = " ".join(str(c.args[0]) for c in logger.warning.call_args_list)
        self.assertNotIn("debug_preview", messages)

    def test_success_leaves_everything_open(self):
        backend, tracker = self._patched()
        Daemon(MagicMock())
        backend.close.assert_not_called()
        tracker.close.assert_not_called()


class TestPreviewSinkSelection(unittest.TestCase):
    def test_run_starts_and_stops_the_sink(self):
        daemon = make_runnable_daemon(initial_commands=["shutdown"])
        sink = FakeSink()
        daemon._preview_sink = sink
        with patch("mousekontrol.daemon.CameraCapture"):
            daemon.run()
        self.assertEqual(sink.start_calls, 1)
        self.assertEqual(sink.stop_calls, 1)


class DiagGesture:
    name = "diag"

    def diagnostics(self, frame):
        return {"x": DiagValue(1.0, 2.0, "max")}


class TestDiagnosticsSlot(unittest.TestCase):
    def test_update_collects_gestures_that_have_diagnostics(self):
        daemon = make_runnable_daemon()
        daemon.gestures = [DiagGesture(), FakeGesture()]   # FakeGesture has no diagnostics()
        daemon._update_diagnostics(object())
        self.assertEqual(set(daemon.latest_diagnostics()), {"diag"})
        self.assertTrue(daemon.latest_diagnostics()["diag"]["x"].ok)

    def test_latest_returns_a_copy_and_clear_empties_it(self):
        daemon = make_runnable_daemon()
        daemon.gestures = [DiagGesture()]
        daemon._update_diagnostics(object())
        snapshot = daemon.latest_diagnostics()
        snapshot.clear()
        self.assertEqual(set(daemon.latest_diagnostics()), {"diag"})
        daemon._clear_diagnostics()
        self.assertEqual(daemon.latest_diagnostics(), {})


class RaisingGesture:
    name = "boom"

    def diagnostics(self, frame):
        raise ValueError("bad")


class TestDiagnosticsFailureIsolated(unittest.TestCase):
    def test_raising_diagnostics_is_skipped_and_logged_once(self):
        daemon = make_runnable_daemon()
        daemon.gestures = [RaisingGesture(), DiagGesture()]
        daemon._update_diagnostics(object())
        daemon._update_diagnostics(object())
        self.assertEqual(set(daemon.latest_diagnostics()), {"diag"})
        self.assertEqual(daemon.logger.error.call_count + daemon.logger.warning.call_count, 1)


class TestStatusForScrolling(unittest.TestCase):
    def test_scrolling_gesture_reports_scrolling(self):
        daemon = make_runnable_daemon()
        gesture = type("G", (), {"is_scrolling": True})()
        text, _ = daemon._status_for(gesture, "ACTIVE", (0, 255, 0))
        self.assertEqual(text, "SCROLLING")


if __name__ == "__main__":
    unittest.main()
