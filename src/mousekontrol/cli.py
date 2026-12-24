"""cli.py — `mousekontrolctl` (Faz 4). Thin client for control_server.py's Unix socket:
connects, sends one newline-delimited JSON command, prints the response, exits. Reuses
config.load_config() (same as daemon.py's main()) rather than re-deriving the socket path --
a single source of truth for where the socket lives, and --config/a custom config file
consistently targets the same daemon instance for both mousekontrol and mousekontrolctl.
"""

import argparse
import json
import socket
import sys

from .config import ConfigError, existing_config_path, load_config

_COMMANDS = ("activate", "deactivate", "toggle", "status", "shutdown")
_SOCKET_TIMEOUT_S = 5.0
#: A status/ack reply is a few hundred bytes; never buffer more than this from the socket
#: (the path comes from config and could be a rogue listener).
_MAX_RESPONSE_BYTES = 65536


def _send(socket_path: str, cmd: str) -> dict:
    if not hasattr(socket, "AF_UNIX"):
        raise ConnectionError("mousekontrolctl is not available on Windows; use the MouseKontrol window")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(_SOCKET_TIMEOUT_S)
    try:
        sock.connect(socket_path)
    except OSError as exc:
        sock.close()
        raise ConnectionError(
            f"could not connect to mousekontrol control socket at {socket_path}: {exc}. "
            "Is the daemon running? (systemctl --user status mousekontrol)"
        ) from exc

    reader = None
    try:
        sock.sendall((json.dumps({"cmd": cmd}) + "\n").encode("utf-8"))
        reader = sock.makefile("r")
        line = reader.readline(_MAX_RESPONSE_BYTES + 1)
    finally:
        if reader is not None:
            reader.close()
        sock.close()

    if not line:
        raise ConnectionError("daemon closed the connection without sending a response")
    if len(line) > _MAX_RESPONSE_BYTES:
        raise ConnectionError("control socket response too large; refusing to read more")
    return json.loads(line)


def _format_status(resp: dict) -> str:
    active = "ACTIVE" if resp.get("active") else "IDLE"
    return (
        f"{active} | capture={resp.get('capture_state')} | fps={resp.get('fps', 0):.0f} | "
        f"drop_rate={resp.get('drop_rate', 0) * 100:.1f}% | "
        f"cap={resp.get('frames_captured')} consumed={resp.get('frames_consumed')} "
        f"drop={resp.get('frames_overwritten')}"
    )


def main():
    parser = argparse.ArgumentParser(prog="mousekontrolctl")
    parser.add_argument("command", choices=_COMMANDS)
    parser.add_argument("--config", type=str, default=None, help="Path to config.yaml (default: XDG config dir)")
    args = parser.parse_args()

    try:
        config = load_config(existing_config_path(args.config))
    except ConfigError as e:
        print(f"[FATAL] Invalid config: {e}", file=sys.stderr)
        sys.exit(1)

    try:
        resp = _send(config.control.socket_path, args.command)
    except (ConnectionError, OSError, json.JSONDecodeError) as exc:
        print(f"[FATAL] {exc}", file=sys.stderr)
        sys.exit(1)

    if not resp.get("ok"):
        print(f"[ERROR] {resp.get('error')}: {resp.get('message')}", file=sys.stderr)
        sys.exit(1)

    if args.command == "status":
        print(_format_status(resp))
    else:
        print(f"OK ({args.command})")


if __name__ == "__main__":
    main()
