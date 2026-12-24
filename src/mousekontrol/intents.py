"""intents.py — the small set of primitives a Gesture may emit toward an input backend
(Mimari İlke #4: Gesture -> Intent -> InputBackend; drag is NOT its own kind, it's a gesture-
level state expressed as button_down + move* + button_up).
"""

from dataclasses import dataclass
from typing import Optional

VALID_KINDS = ("move", "click", "button_down", "button_up", "scroll")


@dataclass
class Intent:
    kind: str  # one of VALID_KINDS
    x: Optional[float] = None
    y: Optional[float] = None
    button: str = "left"
    scroll_delta: int = 0

    def __post_init__(self):
        if self.kind not in VALID_KINDS:
            raise ValueError(f"Invalid Intent kind: {self.kind!r} (must be one of {VALID_KINDS})")
