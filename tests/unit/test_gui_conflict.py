"""gui/conflict.py: detect another running mousekontrol instance via its control socket."""
import sys
import json
import os
import socket
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

from mousekontrol.gui.conflict import resolve_service_conflict, service_is_running, stop_service


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Unix sockets only")
class TestServiceIsRunning(unittest.TestCase):
    def test_false_when_socket_missing(self):
        self.assertFalse(service_is_running("/nonexistent/control.sock"))

    def test_true_when_a_server_answers_status(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "control.sock")
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(path)
        server.listen(1)
        self.addCleanup(server.close)

        def answer():
            conn, _ = server.accept()
            reader = conn.makefile("r")
            reader.readline()
            reader.close()
            conn.sendall((json.dumps({"ok": True, "active": False}) + "\n").encode())
            conn.close()

        threading.Thread(target=answer, daemon=True).start()
        self.assertTrue(service_is_running(path))


class TestStopService(unittest.TestCase):
    def test_returns_false_on_non_linux(self):
        with mock.patch("mousekontrol.gui.conflict.sys.platform", "darwin"):
            self.assertFalse(stop_service())

    @unittest.skipUnless(sys.platform.startswith("linux"), "systemd")
    def test_undecodable_systemctl_output_does_not_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = os.path.join(tmp, "systemctl")
            with open(fake, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\nprintf '\\377' >&2\nexit 5\n")
            os.chmod(fake, 0o755)
            with mock.patch.dict(os.environ, {"PATH": tmp + os.pathsep + os.environ["PATH"]}):
                self.assertFalse(stop_service())

    def test_returns_false_when_systemctl_missing(self):
        with mock.patch("mousekontrol.gui.conflict.sys.platform", "linux"):
            with mock.patch("mousekontrol.gui.conflict.subprocess.run") as mock_run:
                mock_run.side_effect = OSError("systemctl not found")
                self.assertFalse(stop_service())

    def test_returns_false_on_timeout(self):
        with mock.patch("mousekontrol.gui.conflict.sys.platform", "linux"):
            with mock.patch("mousekontrol.gui.conflict.subprocess.run") as mock_run:
                mock_run.side_effect = subprocess.TimeoutExpired("systemctl", 15)
                self.assertFalse(stop_service())


class TestResolveServiceConflict(unittest.TestCase):
    def _resolve(self, running, ask=True, stopped=True):
        """`running` is the sequence of answers service_is_running gives, one per call."""
        errors = []
        with mock.patch("mousekontrol.gui.conflict.service_is_running", side_effect=running) as is_running, \
                mock.patch("mousekontrol.gui.conflict.stop_service", return_value=stopped) as stop:
            code = resolve_service_conflict("sock", lambda: ask, lambda title, text: errors.append((title, text)))
        return code, errors, is_running, stop

    def test_nothing_running_continues_without_asking_or_stopping(self):
        code, errors, _, stop = self._resolve([False], ask=False)
        self.assertIsNone(code)
        stop.assert_not_called()
        self.assertEqual(errors, [])

    def test_user_declines_exits_cleanly_without_stopping(self):
        code, errors, _, stop = self._resolve([True], ask=False)
        self.assertEqual(code, 0)
        stop.assert_not_called()
        self.assertEqual(errors, [])

    def test_stopped_and_socket_free_continues(self):
        code, errors, _, stop = self._resolve([True, False])
        self.assertIsNone(code)
        stop.assert_called_once_with()
        self.assertEqual(errors, [])

    def test_stop_failure_shows_the_error_and_exits_nonzero(self):
        code, errors, _, _ = self._resolve([True, True], stopped=False)
        self.assertEqual(code, 1)
        self.assertEqual(errors[0][0], "Could not stop it")

    def test_socket_still_answered_after_a_successful_stop_is_an_error(self):
        # systemctl stop worked, but a second GUI / manual `mousekontrol` still owns the socket.
        code, errors, is_running, _ = self._resolve([True, True], stopped=True)
        self.assertEqual(code, 1)
        self.assertEqual(errors[0][0], "Could not stop it")
        self.assertEqual(is_running.call_count, 2)


if __name__ == "__main__":
    unittest.main()
