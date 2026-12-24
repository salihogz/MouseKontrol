"""gui/errors.py — readable, translated text for errors the GUI shows."""

import re
import sys

from ..config_ui import list_ui_fields
from ..i18n import tr

# "<section>.<field> must be > <other field>" from the gesture configs' validate().
_GREATER = re.compile(r"^[\w.]+\.(\w+) must be > ([a-z_]+)\b")
# "gestures.scroll needs 0 < curl_max_deg < straight_min_deg <= 180"
_ORDERED = re.compile(r"needs 0 < ([a-z_]+) < ([a-z_]+)\b")


def describe_config_error(text: str, section_cfg) -> str:
    """Names the two settings by their labels when one limits the other; any other message
    (unreachable through the bounded controls) is returned unchanged."""
    labels = {f.name: f.meta.label for f in list_ui_fields(section_cfg)}
    match = _GREATER.match(text)
    if match:
        high, low = match.groups()
    else:
        match = _ORDERED.search(text)
        if not match:
            return text
        low, high = match.groups()
    if low not in labels or high not in labels:
        return text
    return tr("\"{low}\" must be lower than \"{high}\".", low=tr(labels[low]), high=tr(labels[high]))


def describe_daemon_error(error) -> str:
    # By class name: importing the classes would pull evdev into every GUI module.
    kind = type(error).__name__
    if kind == "InputBackendUnavailable" and sys.platform.startswith("linux"):
        return tr("No access to the virtual mouse device (/dev/uinput). Follow the setup steps in "
                  "the README. Details: {error}", error=error)
    if kind == "ControlServerUnavailable":
        return tr("The control socket is not available; another MouseKontrol may be running. "
                  "Details: {error}", error=error)
    return str(error)
