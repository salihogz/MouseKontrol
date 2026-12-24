"""i18n.py — GUI language (Qt-free). English source strings are the keys: tr() returns the
Turkish text when the language is "tr" and the key itself otherwise, so a missing translation
shows English instead of failing. Log messages are never translated (they must stay ASCII, see
logging_setup.py).
"""

import ctypes
import os
import sys

from .i18n_tr import NAMES_TR, TR

#: Setting value -> text in the language selector (language names are never translated).
LANGUAGES = {"auto": "Automatic", "en": "English", "tr": "Türkçe"}

#: Readable names for config sections and Diagnostics measurements. A new gesture works without
#: an entry here; its raw identifier is shown.
NAMES = {
    "pinch_click": "Left click and drag",
    "right_click": "Right click",
    "scroll": "Scroll",
    "tracking": "Hand tracking",
    "motion": "Cursor movement",
    "camera": "Camera",
    "daemon": "Startup",
    "pinch_ratio": "Index-thumb distance",
    "index_nearest": "Index closer to thumb than middle",
    "middle_reach": "Middle finger extension",
    "edge_margin": "Distance to image edge (info only)",
    "ring_pinch_ratio": "Ring-thumb distance",
    "ring_reach": "Ring finger extension",
    "index_angle": "Index finger straightness (deg)",
    "middle_angle": "Middle finger straightness (deg)",
    "ring_angle": "Ring finger curl (deg)",
    "pinky_angle": "Little finger curl (deg)",
    "together": "Index-middle spacing",
    "spread_deg": "Index-middle angle (deg)",
    "tilt_deg": "Palm tilt (deg)",
    "roll_deg": "Hand roll (deg)",
}

_language = "en"


def detect_language(env=None) -> str:
    """"tr" for a Turkish system locale, else "en". C/POSIX values are skipped: start scripts
    force LC_ALL=C for MediaPipe, which says nothing about the user's language."""
    env = os.environ if env is None else env
    for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = env.get(name, "").split(":")[0]
        if value and value.split(".")[0] not in ("C", "POSIX"):
            return "tr" if value.lower().startswith("tr") else "en"
    if sys.platform == "win32" and env is os.environ:
        # Windows sets none of these; the low 10 bits are the primary language, 0x1f = Turkish.
        if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x1F:
            return "tr"
    return "en"


def set_language(setting: str) -> None:
    """Accepts a gui.language value: "auto", "en" or "tr"."""
    global _language
    _language = detect_language() if setting == "auto" else setting


def tr(text: str, **values) -> str:
    if _language == "tr":
        text = TR.get(text, text)
    return text.format(**values) if values else text


def display_name(key: str) -> str:
    if _language == "tr" and key in NAMES_TR:
        return NAMES_TR[key]
    return NAMES.get(key, key)
