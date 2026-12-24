"""Security / robustness hardening found by the final audit: strict config typing, safe control
socket path handling, bounded socket input, mode-preserving config writes."""
import json
import os
import queue
import socket
import stat
import tempfile
import threading
import unittest
from pathlib import Path

import yaml

from mousekontrol.config import DATA_DIR, ConfigError, ControlConfig, load_config
from mousekontrol.config_writer import save_changes
from mousekontrol.control_server import ControlServer, ControlServerUnavailable


def _yaml_for(path: str, value) -> str:
    data, cur = {}, None
    cur = data
    *parents, leaf = path.split(".")
    for part in parents:
        cur = cur.setdefault(part, {})
    cur[leaf] = value
    return yaml.safe_dump(data)


class TestConfigRejectsBadTypes(unittest.TestCase):
    def _load(self, text: str):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "c.yaml"
        path.write_text(text, encoding="utf-8")
        return load_config(path)

    def assertRejected(self, key, value):
        with self.assertRaises(ConfigError, msg=f"{key}={value!r} must raise ConfigError"):
            self._load(_yaml_for(key, value))

    def test_wrong_types_raise_configerror_not_typeerror(self):
        for key, value in [
            ("camera.index", "x"), ("camera.index", None), ("camera.index", 1.5), ("camera.index", True),
            ("camera.index", [1]), ("camera.fps", "30"), ("camera.fps", None), ("camera.width", "wide"),
            ("motion.roi_margin_x", "a"), ("motion.roi_margin_x", None), ("motion.max_jump_frames", 1.5),
            ("gestures.scroll.notches_per_pixel", "x"), ("gestures.scroll.enter_frames", "2"),
            ("tracking.min_tracking_confidence", "hi"), ("logging.max_bytes", None),
            ("input.virtual_width", "x"), ("logging.level", 5),
        ]:
            self.assertRejected(key, value)

    def test_booleans_must_be_real_booleans(self):
        # "false" (a non-empty string) is truthy: start_active: "false" used to START ACTIVE.
        for key, value in [("daemon.start_active", "false"), ("daemon.start_active", 3),
                           ("daemon.start_active", None), ("gestures.scroll.invert", "no"),
                           ("gestures.scroll.invert", 0), ("camera.disable_dynamic_framerate", "yes"),
                           ("camera.disable_dynamic_framerate", [])]:
            self.assertRejected(key, value)

    def test_non_finite_and_absurd_numbers_are_rejected(self):
        for key, value in [("camera.fps", float("nan")), ("camera.fps", float("inf")),
                           ("camera.fps", 10**12), ("camera.width", 99999999), ("camera.index", 10**30),
                           ("motion.roi_margin_x", float("nan")), ("motion.roi_margin_x", 1e308),
                           ("gestures.scroll.notches_per_pixel", float("nan")),
                           ("gestures.pinch_click.click_enter_threshold", float("nan"))]:
            self.assertRejected(key, value)

    def test_strings_must_be_strings_without_nul_bytes(self):
        for key, value in [("control.socket_path", 123), ("control.socket_path", "a\x00b"),
                           ("tracking.model_path", 5), ("logging.dir", ["x"])]:
            self.assertRejected(key, value)

    def test_non_mapping_sections_raise_configerror(self):
        for text in ["camera: 5\n", "camera: [1, 2]\n", "gestures: [a]\n", "gestures:\n  scroll: 5\n",
                     "motion: text\n", "- just\n- a list\n"]:
            with self.assertRaises(ConfigError, msg=text):
                self._load(text)

    def test_backoff_list_items_must_be_positive_finite_numbers(self):
        for value in (["x"], [1.0, None], [True], [float("nan")], [0], "5", 5, []):
            self.assertRejected("camera.reconnect_backoff_s", value)

    def test_int_is_accepted_for_a_float_field_and_coerced(self):
        cfg = self._load(_yaml_for("motion.smooth_beta", 1))
        self.assertEqual(cfg.motion.smooth_beta, 1.0)
        self.assertIsInstance(cfg.motion.smooth_beta, float)

    def test_the_shipped_default_config_still_loads(self):
        path = DATA_DIR / "default_config.yaml"
        cfg = load_config(path)
        self.assertTrue(cfg.camera.disable_dynamic_framerate)


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Unix sockets only")
class _ServerCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.cmd_queue = queue.Queue()

    def make_server(self, sock_path: Path) -> ControlServer:
        server = ControlServer(ControlConfig(socket_path=str(sock_path)), self.cmd_queue, _FakeDaemon())
        self.addCleanup(server.stop)
        return server


class _FakeDaemon:
    def status_snapshot(self):
        from dataclasses import make_dataclass
        return make_dataclass("S", [("active", bool)])(True)


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Unix sockets only")
class TestControlSocketPathSafety(_ServerCase):
    def test_existing_regular_file_is_never_deleted(self):
        victim = self.root / "precious.txt"
        victim.write_text("keep me", encoding="utf-8")
        with self.assertRaises(ControlServerUnavailable):
            self.make_server(victim).start()
        self.assertEqual(victim.read_text(encoding="utf-8"), "keep me")

    def test_existing_directory_at_the_socket_path_is_never_deleted(self):
        victim = self.root / "adir"
        victim.mkdir()
        with self.assertRaises(ControlServerUnavailable):
            self.make_server(victim).start()
        self.assertTrue(victim.is_dir())

    def test_stale_socket_file_is_still_cleaned_up(self):
        sock_path = self.root / "mk" / "control.sock"
        sock_path.parent.mkdir(mode=0o700)
        stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stale.bind(str(sock_path))
        stale.close()   # leaves a dead socket file behind, like a SIGKILLed daemon
        server = self.make_server(sock_path)
        server.start()
        self.assertTrue(stat.S_ISSOCK(os.stat(sock_path).st_mode))

    def test_existing_world_writable_parent_is_refused_and_left_untouched(self):
        parent = self.root / "shared"
        parent.mkdir()
        os.chmod(parent, 0o777)
        with self.assertRaises(ControlServerUnavailable):
            self.make_server(parent / "control.sock").start()
        self.assertEqual(stat.S_IMODE(os.stat(parent).st_mode), 0o777)

    def test_existing_private_parent_keeps_its_mode(self):
        parent = self.root / "mine"
        parent.mkdir(mode=0o750)
        os.chmod(parent, 0o750)
        self.make_server(parent / "control.sock").start()
        self.assertEqual(stat.S_IMODE(os.stat(parent).st_mode), 0o750)

    def test_newly_created_parent_is_private(self):
        sock_path = self.root / "fresh" / "control.sock"
        self.make_server(sock_path).start()
        self.assertEqual(stat.S_IMODE(os.stat(sock_path.parent).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(sock_path).st_mode), 0o600)


def _connect(path: Path) -> socket.socket:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(3.0)
    s.connect(str(path))
    return s


def _read_line(sock: socket.socket) -> dict:
    buf = b""
    while b"\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
    return json.loads(buf.split(b"\n", 1)[0])


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Unix sockets only")
class TestControlSocketInputBounds(_ServerCase):
    def start(self):
        sock_path = self.root / "mk" / "control.sock"
        self.make_server(sock_path).start()
        return sock_path

    def test_oversized_request_line_is_rejected_without_unbounded_buffering(self):
        sock_path = self.start()
        client = _connect(sock_path)
        self.addCleanup(client.close)
        try:
            client.sendall(b"x" * 300_000)      # no newline, far above any sane request
        except (BrokenPipeError, ConnectionResetError):
            pass    # the server already answered and hung up while we were still sending
        reply = _read_line(client)
        self.assertEqual(reply["error"], "request_too_large")
        # the server is still alive for the next client
        second = _connect(sock_path)
        self.addCleanup(second.close)
        second.sendall(b'{"cmd": "status"}\n')
        self.assertTrue(_read_line(second)["ok"])

    def test_a_normal_request_just_under_the_limit_still_works(self):
        sock_path = self.start()
        client = _connect(sock_path)
        self.addCleanup(client.close)
        client.sendall(b'{"cmd": "status", "pad": "' + b"a" * 2000 + b'"}\n')
        self.assertTrue(_read_line(client)["ok"])

    def test_command_flood_is_refused_when_the_queue_is_backed_up(self):
        sock_path = self.start()
        for _ in range(100):
            self.cmd_queue.put("toggle")
        client = _connect(sock_path)
        self.addCleanup(client.close)
        client.sendall(b'{"cmd": "toggle"}\n')
        reply = _read_line(client)
        self.assertEqual((reply["ok"], reply["error"]), (False, "busy"))
        self.assertEqual(self.cmd_queue.qsize(), 100)   # the refused command was not queued


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Unix sockets only")
class TestCliClientBounds(unittest.TestCase):
    def test_send_gives_up_on_an_endless_unterminated_response(self):
        from mousekontrol.cli import _send

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "rogue.sock")
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(path)
        server.listen(1)
        self.addCleanup(server.close)

        def serve():
            conn, _ = server.accept()
            try:
                conn.recv(4096)
                conn.sendall(b"y" * 2_000_000)      # never sends a newline
            except OSError:
                pass
            finally:
                conn.close()

        threading.Thread(target=serve, daemon=True).start()
        with self.assertRaises(ConnectionError):
            _send(path, "status")


@unittest.skipIf(os.name == "nt", "POSIX file modes and symlinks")
class TestConfigWriterPreservesFileMode(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_private_mode_is_preserved(self):
        path = self.root / "config.yaml"
        path.write_text("camera:\n  fps: 30\n", encoding="utf-8")
        os.chmod(path, 0o600)
        save_changes(path, {"camera.fps": 25})
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_symlinked_config_stays_a_symlink_and_the_target_is_updated(self):
        target = self.root / "real.yaml"
        target.write_text("camera:\n  fps: 30\n", encoding="utf-8")
        link = self.root / "config.yaml"
        link.symlink_to(target)
        save_changes(link, {"camera.fps": 25})
        self.assertTrue(link.is_symlink())
        self.assertEqual(yaml.safe_load(target.read_text(encoding="utf-8"))["camera"]["fps"], 25)


class _LM:
    def __init__(self, x, y, z=0.0):
        self.x, self.y, self.z = x, y, z


def _pinching_frame(raw):
    """A real pinch (index tip on the thumb, middle extended) with an arbitrary raw cursor."""
    from mousekontrol.gestures.base import GestureFrame

    lms = [_LM(0, 0) for _ in range(21)]
    lms[4] = _LM(0.50, 0.50)
    lms[8] = _LM(0.51, 0.50)
    lms[10] = _LM(0.50, 0.30)
    lms[12] = _LM(0.50, 0.10)
    lms[16] = _LM(0.52, 0.50)         # ring tip touching the thumb too: right_click pinches as well
    lms[14] = _LM(0.52, 0.30)
    lms[6] = _LM(0.51, 0.30)
    return GestureFrame(landmarks=lms, hand_size=0.5, cursor=raw, timestamp=1000.0)


class TestNonFiniteInputsNeverCrashGestures(unittest.TestCase):
    """Fuzzing found that a NaN/inf cursor made the 'Locked at RAW' log line raise
    (int(nan)), which propagated out of the processor loop and killed cursor control."""

    def _gestures(self):
        from mousekontrol.gestures.registry import discover

        return {n: r.gesture_class(r.config_class()) for n, r in discover().items()}

    def test_nan_and_inf_raw_cursor_do_not_raise(self):
        nan, inf = float("nan"), float("inf")
        for name, gesture in self._gestures().items():
            for raw in [(nan, 10.0), (10.0, nan), (inf, 5.0), (-inf, inf), (nan, nan)]:
                gesture.reset()
                try:
                    gesture.evaluate(_pinching_frame(raw))
                except Exception as exc:    # noqa: BLE001 - the assertion IS "no exception"
                    self.fail(f"{name} raised {type(exc).__name__} for raw cursor {raw}: {exc}")


class _RecordingBackend:
    def __init__(self):
        self.calls = []

    def move_abs(self, x, y):
        self.calls.append(("move", x, y))

    def click(self, x, y, button="left"):
        self.calls.append(("click", x, y, button))

    def button_down(self, button="left"):
        self.calls.append(("down", button))

    def button_up(self, button="left"):
        self.calls.append(("up", button))

    def scroll(self, delta):
        self.calls.append(("scroll", delta))


class TestApplyIntentsDropsCorruptCoordinates(unittest.TestCase):
    def test_non_finite_move_and_click_are_dropped_everything_else_passes(self):
        from mousekontrol.input_backend import apply_intents
        from mousekontrol.intents import Intent

        nan, inf = float("nan"), float("inf")
        backend = _RecordingBackend()
        with self.assertLogs("mousekontrol", level="WARNING") as logs:
            apply_intents(backend, [
                Intent("move", nan, 5.0), Intent("move", 5.0, inf), Intent("click", nan, nan),
                Intent("move", 1.0, 2.0), Intent("click", 3.0, 4.0, button="right"),
                Intent("button_down"), Intent("button_up"), Intent("scroll", scroll_delta=2),
            ])
        self.assertEqual(backend.calls, [("move", 1.0, 2.0), ("click", 3.0, 4.0, "right"),
                                         ("down", "left"), ("up", "left"), ("scroll", 2)])
        self.assertEqual(len(logs.records), 3)

    def test_move_without_coordinates_is_dropped_not_crashed(self):
        from mousekontrol.input_backend import apply_intents
        from mousekontrol.intents import Intent

        backend = _RecordingBackend()
        with self.assertLogs("mousekontrol", level="WARNING"):
            apply_intents(backend, [Intent("move")])
        self.assertEqual(backend.calls, [])


if __name__ == "__main__":
    unittest.main()
