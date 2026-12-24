"""camera_controls.py — best-effort V4L2 camera control writes (Linux only, Qt-free).

Why this exists: many UVC webcams ship with `exposure_dynamic_framerate` ON, which lets the
camera quietly drop from 30 to 15 fps in dim rooms to lengthen exposure. OpenCV has no property
for it (the user's Chicony camera delivered 15 fps while reporting 30 until the control was
switched off with v4l2-ctl), so it is written through the v4l2-ctl command line tool. Every
failure -- non-Linux, v4l2-ctl missing, a camera without this control, a hung call -- is logged
and reported as False; the camera simply keeps running with its own setting.
"""

import logging
import subprocess
import sys
from typing import Callable

logger = logging.getLogger("mousekontrol")

_TIMEOUT_S = 5.0


def set_exposure_dynamic_framerate(index: int, enabled: bool, run: Callable = subprocess.run,
                                   platform: str = sys.platform) -> bool:
    """Writes exposure_dynamic_framerate (1 = camera may lower fps in low light, 0 = fixed fps)
    on /dev/video<index>. Returns True only if the write succeeded."""
    if not platform.startswith("linux"):
        return False
    device = f"/dev/video{index}"
    cmd = ["v4l2-ctl", "-d", device, f"--set-ctrl=exposure_dynamic_framerate={1 if enabled else 0}"]
    try:
        result = run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=_TIMEOUT_S)
    except FileNotFoundError:
        logger.warning("[camera] v4l2-ctl not found; cannot set exposure_dynamic_framerate "
                       "(install v4l-utils to control the camera's low-light fps drop)")
        return False
    except subprocess.TimeoutExpired:
        logger.warning(f"[camera] v4l2-ctl timed out setting exposure_dynamic_framerate on {device}")
        return False
    except OSError as exc:  # e.g. PermissionError; must never escape into the capture thread
        logger.warning(f"[camera] could not run v4l2-ctl: {exc}")
        return False
    if result.returncode != 0:
        reason = (result.stderr or "").strip() or f"exit code {result.returncode}"
        logger.warning(f"[camera] could not set exposure_dynamic_framerate on {device}: {reason}")
        return False
    logger.info(f"[camera] exposure_dynamic_framerate={1 if enabled else 0} on {device}")
    return True
