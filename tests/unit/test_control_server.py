"""Faz 4: ControlServer unit tests. Uses a REAL socket.socket(AF_UNIX) pair -- unlike
test_capture.py's fake camera, a real Unix socket is cheap/fast/deterministic enough in-process
that no fake/mock is needed here.
"""
import json
import queue
import socket
import tempfile
import threading
import time
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

from mousekontrol.config import ControlConfig
from mousekontrol.control_server import ControlServer, ControlServerUnavailable


@dataclass
class FakeStatusSnapshot:
    active: bool = True
    capture_state: str = "RUNNING"
    frames_captured: int = 100
    frames_consumed: int = 95
    frames_overwritten: int = 5
    drop_rate: float = 0.05
    fps: float = 30.0


class FakeDaemon:
    def __init__(self):
        self.status_snapshot_calls = 0

    def status_snapshot(self):
        self.status_snapshot_calls += 1
        return FakeStatusSnapshot()


class _LineClient:
    """Deliberately NOT using socket.makefile(): a makefile()-wrapped object keeps the
    underlying socket's fd from actually closing (via its internal _io_refs count) until the
    makefile object itself is garbage-collected, which is not deterministic/immediate enough
    for these tests -- an accidentally-kept-alive reference (e.g. a discarded `_` unpacking
    target) can delay a client's sock.close() by a whole GC cycle, during which the server's
    single accept-loop thread sits blocked on that connection instead of accepting the next
    one. Plain recv()-based buffering sidesteps this class of bug entirely."""

    def __init__(self, sock: socket.socket):
        self._sock = sock
        self._buf = b""

    def send(self, payload) -> None:
        line = payload if isinstance(payload, str) else json.dumps(payload)
        self._sock.sendall((line + "\n").encode("utf-8"))

    def read_line(self):
        while b"\n" not in self._buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                break
            self._buf += chunk
        if b"\n" not in self._buf:
            return json.loads(self._buf) if self._buf else None
        line, self._buf = self._buf.split(b"\n", 1)
        return json.loads(line)

    def close(self) -> None:
        self._sock.close()


def _connect(sock_path, timeout=2.0) -> _LineClient:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    sock.connect(str(sock_path))
    return _LineClient(sock)


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Unix sockets only")
class ControlServerTestCase(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        # Nested under a "mousekontrol" subdir the server creates itself, mirroring real usage
        # ($XDG_RUNTIME_DIR/mousekontrol/control.sock -- XDG_RUNTIME_DIR already exists with its
        # own permissions; the server creates/chmods a dedicated subdir under it).
        self.sock_path = Path(self._tmpdir.name) / "mousekontrol" / "control.sock"
        self.cmd_queue = queue.Queue()
        self.daemon = FakeDaemon()
        self.server = ControlServer(ControlConfig(socket_path=str(self.sock_path)), self.cmd_queue, self.daemon)
        self.addCleanup(self.server.stop)

    def start(self):
        self.server.start()


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Unix sockets only")
class TestControlServerHappyPath(ControlServerTestCase):
    def test_status_returns_daemon_snapshot_fields(self):
        self.start()
        client = _connect(self.sock_path)
        self.addCleanup(client.close)
        client.send({"cmd": "status"})
        resp = client.read_line()

        self.assertTrue(resp["ok"])
        self.assertEqual(resp["active"], True)
        self.assertEqual(resp["capture_state"], "RUNNING")
        self.assertEqual(resp["frames_captured"], 100)
        self.assertEqual(resp["drop_rate"], 0.05)
        self.assertEqual(self.daemon.status_snapshot_calls, 1)

    def test_activate_deactivate_toggle_shutdown_are_queued_not_applied_directly(self):
        """Decision D: ControlServer never mutates Daemon state itself -- it only queues."""
        self.start()
        for cmd in ("activate", "deactivate", "toggle", "shutdown"):
            client = _connect(self.sock_path)
            client.send({"cmd": cmd})
            resp = client.read_line()
            client.close()

            self.assertEqual(resp, {"ok": True, "queued": cmd})
            self.assertEqual(self.cmd_queue.get_nowait(), cmd)

    def test_multiple_commands_on_one_connection(self):
        self.start()
        client = _connect(self.sock_path)
        self.addCleanup(client.close)
        client.send({"cmd": "activate"})
        client.send({"cmd": "status"})

        resp1 = client.read_line()
        resp2 = client.read_line()

        self.assertEqual(resp1, {"ok": True, "queued": "activate"})
        self.assertTrue(resp2["ok"])
        self.assertEqual(self.cmd_queue.get_nowait(), "activate")


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Unix sockets only")
class TestControlServerErrorPaths(ControlServerTestCase):
    def test_unknown_command_returns_error(self):
        self.start()
        client = _connect(self.sock_path)
        self.addCleanup(client.close)
        client.send({"cmd": "frobnicate"})
        resp = client.read_line()

        self.assertFalse(resp["ok"])
        self.assertEqual(resp["error"], "unknown_cmd")
        self.assertTrue(self.cmd_queue.empty())

    def test_malformed_json_returns_error_without_crashing_server(self):
        self.start()
        client = _connect(self.sock_path)
        client.send("not valid json{{{")
        resp = client.read_line()
        client.close()  # done with this connection -- ControlServer handles one at a time
        self.assertFalse(resp["ok"])
        self.assertEqual(resp["error"], "invalid_json")

        # Server must still be usable afterwards -- a bad line on one connection shouldn't
        # wedge the accept-loop thread.
        client2 = _connect(self.sock_path)
        self.addCleanup(client2.close)
        client2.send({"cmd": "status"})
        resp2 = client2.read_line()
        self.assertTrue(resp2["ok"])

    def test_missing_cmd_field_returns_error(self):
        self.start()
        client = _connect(self.sock_path)
        self.addCleanup(client.close)
        client.send({"foo": "bar"})
        resp = client.read_line()

        self.assertFalse(resp["ok"])
        self.assertEqual(resp["error"], "invalid_request")

    def test_blank_line_is_ignored_not_an_error(self):
        self.start()
        client = _connect(self.sock_path)
        self.addCleanup(client.close)
        client.send("")  # a bare newline
        client.send({"cmd": "status"})

        resp = client.read_line()  # the only response should be for "status", not the blank line
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["capture_state"], "RUNNING")

    def test_idle_connection_is_dropped_and_does_not_wedge_the_server(self):
        """Regression test: a connection that connects but never sends anything (or a client
        that hangs) must not permanently block the single-threaded accept-loop from serving
        anyone else -- found while writing test_malformed_json_returns_error_without_crashing_
        server, which originally (by test bug) left a connection open and wedged a second
        client's request indefinitely."""
        self.server._connection_idle_timeout_s = 0.2  # shrink for a fast test
        self.start()
        idle_client = _connect(self.sock_path)
        self.addCleanup(idle_client.close)
        # idle_client sends nothing and is never closed by the test.

        time.sleep(0.5)  # let the server's per-connection idle timeout fire

        other_client = _connect(self.sock_path)
        self.addCleanup(other_client.close)
        other_client.send({"cmd": "status"})
        resp = other_client.read_line()
        self.assertTrue(resp["ok"], "an idle connection must not block other clients")

    def test_client_disconnect_before_reading_response_does_not_crash_server(self):
        self.start()
        client = _connect(self.sock_path)
        client.send({"cmd": "activate"})
        client.close()  # disconnect immediately, never read the response

        time.sleep(0.2)  # let the accept-loop thread process the broken pipe

        # Server must still accept new connections afterwards.
        client2 = _connect(self.sock_path)
        self.addCleanup(client2.close)
        client2.send({"cmd": "status"})
        resp = client2.read_line()
        self.assertTrue(resp["ok"])


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Unix sockets only")
class TestControlServerLifecycle(ControlServerTestCase):
    def test_start_twice_raises_runtime_error(self):
        self.start()
        with self.assertRaises(RuntimeError):
            self.server.start()

    def test_stop_without_start_does_not_raise(self):
        self.server.stop()  # no assertion needed -- must simply not raise

    def test_stop_is_responsive(self):
        self.start()
        start = time.monotonic()
        self.server.stop()
        elapsed = time.monotonic() - start
        # Decision: accept() is timeout-based (0.5s), not a truly blocking native call like
        # capture.py's cap.read() -- stop() must return promptly, not rely on join() timing out.
        self.assertLess(elapsed, 1.5, "stop() should not block for long")

    def test_socket_file_removed_after_stop(self):
        self.start()
        self.assertTrue(self.sock_path.exists())
        self.server.stop()
        self.assertFalse(self.sock_path.exists())

    def test_directory_and_socket_permissions(self):
        self.start()
        dir_mode = self.sock_path.parent.stat().st_mode & 0o777
        sock_mode = self.sock_path.stat().st_mode & 0o777
        self.assertEqual(dir_mode, 0o700, "control socket directory must be 0700")
        self.assertEqual(sock_mode, 0o600, "control socket file must be 0600")

    def test_stale_socket_file_is_cleaned_up_and_bind_succeeds(self):
        # A dead socket file at the path, exactly what an unclean previous exit leaves behind
        # (SIGKILL never got to unlink it): bound once, listener gone. A plain regular file is
        # NOT a stale socket and is refused instead of deleted (tests/unit/
        # test_security_hardening.py::TestControlSocketPathSafety).
        self.sock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        dead = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        dead.bind(str(self.sock_path))
        dead.close()

        self.start()  # must not raise -- the stale file should be detected and removed

        client = _connect(self.sock_path)
        self.addCleanup(client.close)
        client.send({"cmd": "status"})
        resp = client.read_line()
        self.assertTrue(resp["ok"])

    def test_probe_timeout_is_not_treated_as_stale_and_keeps_the_socket_file(self):
        # A live listener with a full backlog makes connect() time out. Only "connection
        # refused" proves staleness; unlinking here let a second instance steal the path.
        self.sock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        live = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        live.bind(str(self.sock_path))
        live.listen(1)
        self.addCleanup(live.close)

        with mock.patch("socket.socket.connect", side_effect=socket.timeout("timed out")):
            with self.assertRaises(ControlServerUnavailable):
                self.server._probe_and_clear_stale(self.sock_path)
        self.assertTrue(self.sock_path.exists(), "a live instance's socket must not be unlinked")

    def test_two_instances_starting_at_once_over_a_stale_socket(self):
        # Both probed the dead socket before either removed it; the second one then removed the
        # first one's live socket and both ran.
        self.sock_path.parent.mkdir(parents=True, mode=0o700)
        dead = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        dead.bind(str(self.sock_path))
        dead.close()
        other = ControlServer(ControlConfig(socket_path=str(self.sock_path)), queue.Queue(), FakeDaemon())
        self.addCleanup(other.stop)
        started, threads, real_unlink = [], [], Path.unlink

        def start(server):
            try:
                server.start()
                started.append(server)
            except ControlServerUnavailable:
                pass

        def unlink(path, *args, **kwargs):
            if not threads:      # the first instance is about to remove it: let the other one run
                threads.append(threading.Thread(target=start, args=(other,)))
                threads[0].start()
                threads[0].join(0.5)
            real_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", unlink):
            start(self.server)
            threads[0].join(5)
        self.assertEqual(started, [self.server])

    def test_non_utf8_request_gets_an_error_reply_not_an_empty_one(self):
        self.start()
        client = _connect(self.sock_path)
        self.addCleanup(client.close)
        client._sock.sendall(b"\xff\xfe\n")
        resp = client.read_line()
        self.assertFalse(resp["ok"])

    def test_socket_already_in_use_raises_control_server_unavailable(self):
        self.start()  # first instance, genuinely listening

        second_queue = queue.Queue()
        second_server = ControlServer(ControlConfig(socket_path=str(self.sock_path)), second_queue, FakeDaemon())
        with self.assertRaises(ControlServerUnavailable):
            second_server.start()

        # The first (real) instance must be untouched by the second's failed start attempt.
        client = _connect(self.sock_path)
        self.addCleanup(client.close)
        client.send({"cmd": "status"})
        resp = client.read_line()
        self.assertTrue(resp["ok"])


if __name__ == "__main__":
    unittest.main()
