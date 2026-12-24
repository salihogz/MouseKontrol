"""control_server.py — Faz 4: Unix domain socket control server for `mousekontrolctl`.

Protocol: newline-delimited JSON, one request per line, one response per line. Request:
`{"cmd": "activate"|"deactivate"|"toggle"|"shutdown"|"status"}`. Response is always
`{"ok": true, ...}` or `{"ok": false, "error": "<code>", "message": "..."}` -- callers never
need to string-match anything beyond the "ok" field and an "error" code.

Mimari İlke (gesture/active state has exactly one owner, the Daemon.run() processor thread):
this server NEVER mutates Daemon state directly. activate/deactivate/toggle/shutdown are
pushed onto a shared cmd_queue.Queue and applied later by the processor thread itself (see
daemon.py's _apply_command/_drain_commands) -- this class only ever reads, for `status`, via
daemon.status_snapshot() (itself a read-only, already lock-protected view). This is the same
"single consumer owns the mutation" discipline capture.py's LatestFrameBuffer established for
camera frames, applied here to control commands instead.

Runs its own accept-loop thread. The listening socket is given a short accept() timeout
(settimeout, not a truly blocking call) specifically so stop() can never get stuck the way
capture.py's stop() can on a wedged cap.read() -- there is no long-lived native blocking call
here that a Python-level stop_event can't interrupt promptly.
"""

import json
import logging
import os
import socket
import stat
import threading
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Optional

logger = logging.getLogger("mousekontrol")

_ACCEPT_TIMEOUT_S = 0.5
# Connections are handled one at a time on the single accept-loop thread (no concurrency
# needed for this daemon's actual usage pattern: a mousekontrolctl invocation connects, sends
# one command, reads one response, exits). Without a per-connection timeout, though, a client
# that connects and then goes idle (hangs, network hiccup, forgets to close) would wedge the
# WHOLE control plane indefinitely, since the accept-loop can't service anyone else while
# blocked inside _handle_connection() -- same "no unbounded native blocking" discipline
# capture.py and this module's own accept() timeout already apply.
_CONNECTION_IDLE_TIMEOUT_S = 5.0

#: Longest accepted request line in bytes. Real requests are ~20 bytes; without a cap a client
#: that never sends a newline could make the server buffer unbounded memory.
_MAX_REQUEST_BYTES = 4096

#: Commands already waiting for the processor thread before new ones are refused as "busy"
#: (the queue is unbounded, so a same-user flood could otherwise grow it without limit).
_MAX_PENDING_COMMANDS = 100
_QUEUED_COMMANDS = ("activate", "deactivate", "toggle", "shutdown")


class ControlServerUnavailable(Exception):
    """Raised when the control socket cannot be bound -- either a real conflict (another
    mousekontrol instance is already listening on this path) or an OS-level bind failure.
    Fatal at daemon startup, same tier as InputBackendUnavailable -- see daemon.main()."""


class ControlServer:
    def __init__(self, control_cfg, cmd_queue, daemon):
        self.cfg = control_cfg
        self.cmd_queue = cmd_queue
        self.daemon = daemon

        self._sock: Optional[socket.socket] = None
        self._sock_path: Optional[Path] = None
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        # Instance attribute, not used directly as the module constant in _run(), so tests can
        # shrink it for speed (same pattern as input_backend.py's _move_settle_delay_s).
        self._connection_idle_timeout_s = _CONNECTION_IDLE_TIMEOUT_S

    def start(self) -> None:
        # Fail-fast lifecycle guard, same decision/pattern as capture.py's CameraCapture.start().
        if self._thread is not None and self._thread.is_alive():
            raise RuntimeError(
                "ControlServer.start() called while a previous accept-loop thread is still "
                "alive -- refusing to bind a second socket."
            )

        sock_path = Path(self.cfg.socket_path)
        self._prepare_socket_dir(sock_path.parent)

        with self._startup_lock(sock_path):
            self._probe_and_clear_stale(sock_path)

            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                sock.bind(str(sock_path))
            except OSError as exc:
                sock.close()
                raise ControlServerUnavailable(
                    f"could not bind control socket at {sock_path}: {exc}") from exc
            os.chmod(sock_path, 0o600)
            sock.listen(5)
        sock.settimeout(_ACCEPT_TIMEOUT_S)

        self._sock = sock
        self._sock_path = sock_path
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="mousekontrol-control", daemon=True)
        self._thread.start()
        logger.info(f"[control] listening on {sock_path}")

    @staticmethod
    @contextmanager
    def _startup_lock(sock_path: Path):
        """One instance at a time from the probe until listen(). Two that started together both
        found the same dead socket, and the slower one then removed the other's live socket. The
        lock file stays behind (removing it would bring the race back); the lock itself ends
        with the process."""
        import fcntl  # not on Windows, where this server is never started

        lock_path = sock_path.with_name(sock_path.name + ".lock")
        try:
            fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        except OSError as exc:
            raise ControlServerUnavailable(f"could not open {lock_path}: {exc}") from exc
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    @staticmethod
    def _prepare_socket_dir(parent: Path) -> None:
        """A directory we create is made private (0700). An EXISTING directory is never chmod'ed
        (the config's socket_path could point anywhere, e.g. /tmp/x.sock must not turn /tmp
        into 0700): it must already belong to this user and not be group/world-writable,
        otherwise another local user could swap or pre-create the socket there."""
        if not parent.exists():
            parent.mkdir(parents=True, mode=0o700)
            os.chmod(parent, 0o700)  # mkdir()'s mode is subject to umask; be explicit.
            return
        info = os.stat(parent)
        if not stat.S_ISDIR(info.st_mode):
            raise ControlServerUnavailable(f"control socket parent {parent} is not a directory")
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ControlServerUnavailable(
                f"refusing to place the control socket in {parent}: it must be owned by this user "
                "and not writable by group/others (set control.socket_path to a private directory)"
            )

    def _probe_and_clear_stale(self, sock_path: Path) -> None:
        """Decision C: a socket path that already exists is either a live listener (a real
        conflict -- fail fast, do NOT delete another running instance's socket) or a stale file
        left behind by an unclean previous exit (e.g. SIGKILL never got to unlink it) -- safe to
        remove. Distinguish the two by actually trying to connect, rather than assuming."""
        if not sock_path.exists():
            return
        # Only ever delete an actual (dead) socket file. A misconfigured socket_path pointing at
        # a regular file or directory must fail loudly instead of destroying someone's data.
        if not stat.S_ISSOCK(os.stat(sock_path).st_mode):
            raise ControlServerUnavailable(
                f"control.socket_path {sock_path} exists and is not a socket; refusing to remove it"
            )
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(_ACCEPT_TIMEOUT_S)
        try:
            probe.connect(str(sock_path))
        except (ConnectionRefusedError, FileNotFoundError):
            # Only "nobody is listening" proves the file is stale. A timeout (live listener whose
            # backlog is full / busy) or PermissionError must NOT be read as stale: unlinking a
            # live instance's socket lets a second instance rebind it and both then own the
            # camera and uinput while the first becomes unreachable.
            logger.warning(f"[control] removing stale socket file at {sock_path}")
            sock_path.unlink(missing_ok=True)
        except OSError as exc:
            raise ControlServerUnavailable(
                f"control socket {sock_path} could not be probed ({exc}); not removing it"
            ) from exc
        else:
            raise ControlServerUnavailable(
                f"control socket {sock_path} is already in use -- another mousekontrol "
                "instance appears to be running"
            )
        finally:
            probe.close()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            if self._thread.is_alive():
                # Structurally shouldn't happen -- accept() has a 0.5s timeout, not a truly
                # blocking native call -- but logged defensively rather than assumed.
                logger.warning("[control] accept-loop thread did not stop within timeout")
        if self._sock_path is not None:
            try:
                self._sock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                # Listening socket closed (stop() in progress) or another transient error --
                # either way, stop() owns final cleanup.
                break
            conn.settimeout(self._connection_idle_timeout_s)
            try:
                self._handle_connection(conn)
            except Exception as exc:
                logger.error(f"[control] connection handler error: {exc}")
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def _handle_connection(self, conn: socket.socket) -> None:
        # A single connection may carry multiple newline-delimited commands; keep reading until
        # the client closes (EOF), goes idle past _CONNECTION_IDLE_TIMEOUT_S, or disconnects
        # abruptly -- rather than assuming exactly one well-behaved request per connection.
        # Explicit utf-8 + errors="replace": the default strict locale decode raised
        # UnicodeDecodeError (a ValueError, not OSError) on a binary request, which escaped
        # this loop and left the client with an empty reply instead of invalid_request.
        f = conn.makefile("r", encoding="utf-8", errors="replace")
        while True:
            try:
                line = f.readline(_MAX_REQUEST_BYTES + 1)
            except OSError as exc:
                # Idle timeout, or the client disconnected abruptly mid-read (e.g. connection
                # reset) -- either way this connection is done, not a server-side problem.
                logger.warning(f"[control] connection read error, closing: {exc}")
                break
            if not line:
                break  # EOF: client closed the connection.
            if len(line) > _MAX_REQUEST_BYTES and not line.endswith("\n"):
                self._send_best_effort(conn, {"ok": False, "error": "request_too_large",
                                              "message": f"request exceeds {_MAX_REQUEST_BYTES} bytes"})
                break
            line = line.strip()
            if not line:
                continue  # Blank line: ignored, not an error -- no response expected for it.
            response = self._dispatch(line)
            try:
                conn.sendall((json.dumps(response) + "\n").encode("utf-8"))
            except OSError:
                # Client disconnected before the response could be written -- nothing more to
                # do for this connection.
                break

    @staticmethod
    def _send_best_effort(conn: socket.socket, response: dict) -> None:
        try:
            conn.sendall((json.dumps(response) + "\n").encode("utf-8"))
        except OSError:
            pass  # client already gone; nothing more to tell it

    def _dispatch(self, line: str) -> dict:
        try:
            data = json.loads(line)
        except json.JSONDecodeError as exc:
            return {"ok": False, "error": "invalid_json", "message": str(exc)}
        if not isinstance(data, dict) or "cmd" not in data:
            return {"ok": False, "error": "invalid_request", "message": 'expected {"cmd": ...}'}

        cmd = data["cmd"]
        if cmd == "status":
            return {"ok": True, **asdict(self.daemon.status_snapshot())}
        if cmd in _QUEUED_COMMANDS:
            # Fire-and-forget by design (decision D): this only confirms the command was
            # queued, not that it has been applied yet -- only the processor thread applies
            # commands, and it does so on its own next loop iteration.
            if self.cmd_queue.qsize() >= _MAX_PENDING_COMMANDS:
                return {"ok": False, "error": "busy", "message": "too many pending commands"}
            self.cmd_queue.put(cmd)
            return {"ok": True, "queued": cmd}
        return {"ok": False, "error": "unknown_cmd", "message": f"unknown cmd: {cmd!r}"}
