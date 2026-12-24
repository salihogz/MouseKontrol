"""gui/conflict.py — is another mousekontrol (e.g. the systemd service) already running?

Two instances cannot coexist: the control socket and the virtual input device are single-owner.
Detection reuses mousekontrolctl's own client (cli._send), so "running" means exactly "answers
`status` on the configured control socket".
"""

import subprocess
import sys
from typing import Callable, Optional

from ..cli import _send
from ..i18n import tr


def service_is_running(socket_path: str) -> bool:
    try:
        _send(socket_path, "status")
        return True
    except (ConnectionError, OSError, ValueError):
        return False


def stop_service() -> bool:
    """Linux-only convenience for the 'Stop service and continue' dialog button."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        result = subprocess.run(
            # Output is not read: decoding a localized message fails under the forced C locale.
            ["systemctl", "--user", "stop", "mousekontrol"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def resolve_service_conflict(socket_path: str, ask_stop: Callable[[], bool],
                             show_error: Callable[[str, str], object]) -> Optional[int]:
    """Make sure the control socket is free before the GUI starts its own daemon.

    Returns None to continue starting, or the process exit code to stop with (0: the user chose
    to quit, 1: the service could not be stopped). The socket is re-checked after stopping
    because `systemctl stop` can succeed while another instance (a second GUI, a manual
    `mousekontrol`) still answers on it.
    """
    if not service_is_running(socket_path):
        return None
    if not ask_stop():
        return 0
    if stop_service() and not service_is_running(socket_path):
        return None
    show_error(tr("Could not stop it"),
               tr("MouseKontrol is still running. If another window is open, close it; if you "
                  "started it in a terminal, stop it there."))
    return 1
