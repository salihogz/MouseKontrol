"""logging_setup.py — rotating file log + console stream, ASCII-only messages required.

ASCII-only is not a style preference: Faz 0 discovered that under the LC_ALL=C locale fix
(required for MediaPipe's Tasks API — see mediapipe_mouse.py/tracking.py) combined with
non-tty stdout (systemd/journald in Faz 4, or any piped output), Python resolves the stream
encoding to ASCII, and any Unicode character in a log message raises UnicodeEncodeError.
Log messages must stay plain ASCII; enforced here defensively via an error-replacing
formatter rather than trusting every call site.

Level policy (per the plan): INFO = lifecycle/reconnect/start-stop/gesture events; DEBUG =
per-frame/gesture-transition detail; WARNING = degraded operation (camera loss, dropped
frames); ERROR = input backend / model / unexpected exceptions.
"""

import logging
import logging.handlers
import sys
from pathlib import Path


class _AsciiSafeFormatter(logging.Formatter):
    """Backstop: replaces any non-ASCII character rather than letting the handler crash.
    The real fix is "don't put Unicode in log calls" — this just prevents a crash if one
    slips through."""

    def format(self, record):
        msg = super().format(record)
        return msg.encode("ascii", errors="replace").decode("ascii")


def setup_logging(logging_cfg, logger_name="mousekontrol") -> logging.Logger:
    log_dir = Path(logging_cfg.dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "mousekontrol.log"

    formatter = _AsciiSafeFormatter(
        fmt="[%(asctime)s.%(msecs)03d] %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.handlers.RotatingFileHandler(
        log_path, maxBytes=logging_cfg.max_bytes, backupCount=logging_cfg.backup_count,
        encoding="utf-8",  # explicit on purpose, see _AsciiSafeFormatter docstring
    )
    file_handler.setFormatter(formatter)

    handlers = [file_handler]
    if sys.stderr is not None:  # None in a Windows program without a console
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        handlers.append(stream_handler)

    logger = logging.getLogger(logger_name)
    logger.setLevel(getattr(logging, logging_cfg.level))
    # Close before dropping: setup_logging runs on every Daemon construction (GUI restarts), and
    # clear() alone would leak one open log file per restart.
    for old in list(logger.handlers):
        logger.removeHandler(old)
        old.close()
    for handler in handlers:
        logger.addHandler(handler)
    logger.propagate = False

    return logger
