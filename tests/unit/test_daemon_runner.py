"""gui/daemon_runner.py: runs a Daemon on its own thread, Qt-free."""
import queue
import threading
import unittest
import warnings
from pathlib import Path

import mousekontrol
from mousekontrol.gui.daemon_runner import DaemonRunner


class FakeDaemon:
    instances = []

    def __init__(self, config, sink):
        self.config = config
        self.sink = sink
        self.cmd_queue = queue.Queue()
        self.run_calls = 0
        FakeDaemon.instances.append(self)

    def run(self):
        self.run_calls += 1
        while self.cmd_queue.get() != "shutdown":
            pass


class ExplodingDaemon:
    def __init__(self, config, sink):
        raise RuntimeError("no camera")


class IgnoresShutdownDaemon:
    """Daemon that ignores shutdown command until released."""
    def __init__(self, release_event, reached_release, config, sink):
        self.release_event = release_event
        self.reached_release = reached_release
        self.config = config
        self.sink = sink
        self.cmd_queue = queue.Queue()
        self.run_calls = 0

    def run(self):
        self.run_calls += 1
        while True:
            cmd = self.cmd_queue.get()
            if cmd == "shutdown":
                self.reached_release.set()
                self.release_event.wait()
                break


class TestDaemonRunner(unittest.TestCase):
    def setUp(self):
        FakeDaemon.instances = []

    def test_start_runs_daemon_until_stop(self):
        runner = DaemonRunner("cfg", "sink", daemon_factory=FakeDaemon)
        runner.start()
        self.assertTrue(runner.wait_ready(2))
        self.assertTrue(runner.is_running())
        self.assertEqual((runner.daemon.config, runner.daemon.sink), ("cfg", "sink"))
        runner.stop(2)
        self.assertFalse(runner.is_running())
        self.assertIsNone(runner.error)

    def test_factory_error_is_recorded_not_raised(self):
        exits = []
        runner = DaemonRunner("cfg", None, daemon_factory=ExplodingDaemon, on_exit=exits.append)
        with self.assertLogs("mousekontrol", level="CRITICAL") as logs:
            runner.start()
            self.assertFalse(runner.wait_ready(2))
            runner._thread.join(2)
        self.assertEqual(len(logs.records), 1)
        self.assertIn("daemon thread crashed", logs.records[0].getMessage())
        self.assertIs(logs.records[0].exc_info[1], runner.error)
        self.assertIsInstance(runner.error, RuntimeError)
        self.assertEqual(len(exits), 1)
        self.assertIs(exits[0], runner.error)

    def test_stale_generation_crash_is_not_logged(self):
        release = threading.Event()
        entered = threading.Event()
        calls = [0]

        def factory(config, sink):
            calls[0] += 1
            if calls[0] > 1:
                return FakeDaemon(config, sink)
            entered.set()
            release.wait(timeout=5)
            raise RuntimeError("stale boom")

        runner = DaemonRunner("cfg", None, daemon_factory=factory)
        runner.start()
        old_thread = runner._thread
        self.assertTrue(entered.wait(2))
        runner.start()   # run 1 is now stale
        self.assertTrue(runner.wait_ready(2))
        with self.assertNoLogs("mousekontrol", level="CRITICAL"):
            release.set()
            old_thread.join(2)
        self.assertFalse(old_thread.is_alive())
        self.assertIsNone(runner.error)
        runner.stop(2)

    def test_stop_requested_tracks_the_current_run(self):
        runner = DaemonRunner("cfg", None, daemon_factory=FakeDaemon)
        self.assertFalse(runner.stop_requested)
        runner.start()
        runner.wait_ready(2)
        self.assertFalse(runner.stop_requested)
        runner.stop(2)
        self.assertTrue(runner.stop_requested)
        runner.start()
        self.assertFalse(runner.stop_requested)
        runner.stop(2)

    def test_stop_requested_is_visible_inside_on_exit(self):
        seen = []
        holder = []
        runner = DaemonRunner("cfg", None, daemon_factory=FakeDaemon,
                              on_exit=lambda error: seen.append(holder[0].stop_requested))
        holder.append(runner)
        runner.start()
        runner.wait_ready(2)
        runner.stop(2)
        self.assertEqual(seen, [True])

    def test_restart_builds_a_fresh_daemon_with_the_new_config(self):
        runner = DaemonRunner("cfg1", None, daemon_factory=FakeDaemon)
        runner.start()
        runner.wait_ready(2)
        first = runner.daemon
        runner.restart("cfg2")
        self.assertTrue(runner.wait_ready(2))
        self.assertIsNot(runner.daemon, first)
        self.assertEqual(runner.daemon.config, "cfg2")
        self.assertEqual(first.run_calls, 1)
        runner.stop(2)

    def test_stop_without_start_is_a_noop(self):
        DaemonRunner("cfg", None, daemon_factory=FakeDaemon).stop(0.1)

    def test_stop_during_factory_construction(self):
        """stop() during factory construction should cause daemon to exit promptly after build."""
        factory_ready = threading.Event()
        factory_release = threading.Event()

        def slow_factory(config, sink):
            factory_ready.set()
            factory_release.wait(timeout=5)
            return FakeDaemon(config, sink)

        runner = DaemonRunner("cfg", None, daemon_factory=slow_factory)
        runner.start()
        # Wait for factory to be constructing
        factory_ready.wait(timeout=2)
        self.assertIsNone(runner.daemon)
        # Call stop while factory is still constructing
        runner.stop(timeout=0.1)
        self.assertTrue(runner.is_running())  # thread still blocked in factory
        # Release factory
        factory_release.set()
        # Give daemon time to build and process shutdown
        runner._thread.join(timeout=2)
        self.assertFalse(runner.is_running())
        self.assertIsNone(runner.error)

    def test_restart_with_thread_that_does_not_stop_raises_error(self):
        """restart() raises RuntimeError if previous daemon doesn't stop within timeout."""
        run1_release = threading.Event()
        run1_reached_release = threading.Event()

        def ignores_shutdown_factory(config, sink):
            return IgnoresShutdownDaemon(run1_release, run1_reached_release, config, sink)

        runner = DaemonRunner("cfg", None, daemon_factory=ignores_shutdown_factory)
        runner.start()
        runner.wait_ready(2)
        old_thread = runner._thread

        # Try to restart with a short timeout; should fail because daemon ignores shutdown
        with self.assertRaises(RuntimeError) as cm:
            runner.restart(new_config="cfg2", timeout=0.1)
        self.assertIn("did not stop", str(cm.exception))

        # Verify no second thread was started
        self.assertIs(runner._thread, old_thread)

        # Release and clean up
        run1_release.set()
        runner.stop(1)

    def test_on_exit_fires_exactly_once_after_normal_stop(self):
        """on_exit callback should fire exactly once when daemon stops normally."""
        exit_calls = []
        runner = DaemonRunner("cfg", None, daemon_factory=FakeDaemon, on_exit=exit_calls.append)
        runner.start()
        runner.wait_ready(2)
        runner.stop(2)
        runner._thread.join(2)
        self.assertEqual(len(exit_calls), 1)
        self.assertIsNone(exit_calls[0])

    def test_stale_thread_does_not_overwrite_new_run(self):
        """Stale thread finishing late does not clobber new run's daemon/error/on_exit.

        This test EXERCISES the generation guard: run 1 is constructed as IgnoresShutdownDaemon,
        enters its finally block (the critical section), and attempts a stale write. The generation
        check must prevent it from writing daemon/error or calling on_exit.
        """
        exits = []
        run1_release = threading.Event()
        run1_reached_release = threading.Event()
        call_count = [0]

        def multi_daemon_factory(config, sink):
            # Return IgnoresShutdownDaemon on first call (run 1), FakeDaemon on subsequent (run 2+)
            call_count[0] += 1
            if call_count[0] == 1:
                return IgnoresShutdownDaemon(run1_release, run1_reached_release, config, sink)
            else:
                return FakeDaemon(config, sink)

        runner = DaemonRunner("cfg1", None, daemon_factory=multi_daemon_factory, on_exit=exits.append)

        # Start run 1
        runner.start()
        runner.wait_ready(2)
        run1_thread = runner._thread
        run1_daemon = runner.daemon

        # Start run 2 (run 1 becomes stale)
        runner.start()
        runner.wait_ready(2)
        run2_daemon = runner.daemon
        self.assertIsNot(run2_daemon, run1_daemon, "run 2 should have a different daemon")

        # Send shutdown to run 1 so it advances to the finally block
        run1_daemon.cmd_queue.put("shutdown")

        # Wait for run 1 to reach the release point in finally (deterministic handshake)
        self.assertTrue(run1_reached_release.wait(2), "run 1 should reach finally block")

        # Release run 1 and wait for it to exit
        run1_release.set()
        run1_thread.join(2)
        self.assertFalse(run1_thread.is_alive(), "run 1 thread should be dead")

        # While run 2 is still alive, verify its state was not clobbered by run 1's stale write
        self.assertIs(runner.daemon, run2_daemon, "run 2's daemon should not be overwritten by stale run 1")
        self.assertIsNone(runner.error, "error should still be None")
        self.assertTrue(runner.is_running(), "run 2 should still be running")
        self.assertEqual(exits, [], "on_exit should NOT have been called for stale run 1")
        self.assertTrue(runner._ready.is_set(), "_ready should still be set for run 2")

        # Clean up: stop run 2
        runner.stop(2)
        runner._thread.join(2)
        # After run 2 exits, on_exit should have been called exactly once (for run 2, not run 1)
        self.assertEqual(exits, [None], "on_exit should be called exactly once for run 2")

    def test_on_exit_does_not_deadlock(self):
        """on_exit called outside lock; can safely acquire the lock if needed.

        This test proves on_exit is called WITHOUT holding the runner's lock.
        If called with lock held, on_exit attempting to acquire it would deadlock.
        """
        lock_acquired = []
        on_exit_done = threading.Event()

        def on_exit_that_acquires_lock(error):
            # Try to acquire the runner's lock with a timeout
            # If on_exit is called WITH the lock held, this will timeout (deadlock condition)
            acquired = runner._lock.acquire(timeout=1.0)
            lock_acquired.append(acquired)
            if acquired:
                runner._lock.release()
            on_exit_done.set()

        runner = DaemonRunner("cfg", None, daemon_factory=FakeDaemon, on_exit=on_exit_that_acquires_lock)
        runner.start()
        runner.wait_ready(2)
        runner.stop(2)
        runner._thread.join(2)

        # Wait for on_exit callback to finish
        self.assertTrue(on_exit_done.wait(timeout=2), "on_exit should have been called")

        # Assert that the lock was successfully acquired (not deadlocked)
        self.assertEqual(len(lock_acquired), 1, "on_exit should have attempted lock acquisition")
        self.assertTrue(lock_acquired[0], "on_exit should have acquired the lock (not deadlocked)")


class TestSourceHasNoWarnings(unittest.TestCase):
    def test_every_module_compiles_without_a_warning(self):
        # Python 3.14 warns about `return` inside `finally` each time the program starts.
        for path in Path(mousekontrol.__file__).parent.rglob("*.py"):
            with warnings.catch_warnings():
                warnings.simplefilter("error")
                compile(path.read_text(encoding="utf-8"), str(path), "exec")


if __name__ == "__main__":
    unittest.main()
