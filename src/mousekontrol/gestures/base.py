"""gestures/base.py — Gesture Protocol + GestureConfigBase. Faz 1 defined the Gesture Protocol
skeleton early per the plan's Faz 1 scope (point 39 of the user's architecture review: "Faz 1:
Gesture Protocol skeleton"). Faz 5 adds the auto-discovery contract these interfaces support --
see gestures/registry.py's discover(), which every gesture module plugs into by exposing
GESTURE_CLASS/CONFIG_CLASS at module level.
"""

from dataclasses import dataclass, field
from typing import List, Optional, Protocol

from ..config_ui import ui
from ..intents import Intent


@dataclass
class GestureFrame:
    """The narrow view of a tracked hand that gesture logic is allowed to see (Mimari İlke
    #5: CursorMapper and Gesture never merge — a Gesture never sees raw tracking internals).
    """
    landmarks: list
    hand_size: float
    cursor: tuple          # (x, y) filtered cursor coordinate, this frame
    timestamp: float
    edge_margin: float = 1.0  # see cursor_mapper.edge_margin(); negative = a fingertip is off-image
    #: Set while a gesture keeps the pointer away from the hand (see Gesture.held_pointer).
    held_pointer: Optional[tuple] = None

    @property
    def pointer(self) -> tuple:
        """Where the user sees the pointer, i.e. where a click starting now belongs."""
        return self.cursor if self.held_pointer is None else self.held_pointer


@dataclass(frozen=True)
class DiagValue:
    """One live measurement a gesture compares against a threshold, for the GUI's Diagnostics
    tab. kind "max": ok while value <= limit; kind "min": ok while value >= limit; kind "info": no
    condition, the gesture does not depend on it (limit is unused)."""
    value: float
    limit: float
    kind: str

    @property
    def ok(self) -> bool:
        if self.kind == "info":
            return True
        return self.value <= self.limit if self.kind == "max" else self.value >= self.limit


@dataclass
class GestureConfigBase:
    """Common fields every gesture's CONFIG_CLASS must have (Faz 5 discovery contract, see
    gestures/registry.py). Concrete gesture configs subclass this and add their own
    fields/defaults/validate() — same per-dataclass validate() pattern config.py's
    CameraConfig/MotionConfig/etc. already use independently, no shared validate() logic here.
    """
    enabled: bool = field(default=True, metadata=ui("Enabled", restart=True))
    priority: int = 0

    def validate(self):
        """No-op by default — subclasses override this to raise ConfigError on invalid
        values (Mimari İlke #6). Having a default here means a future gesture module that
        forgets to override this fails safely (passes validation) instead of crashing
        load_config() with an AttributeError."""
        pass


class Gesture(Protocol):
    """Faz 5 priority convention: HIGHER priority number runs first (gestures/registry.py's
    build_gesture_list() sorts descending). With only one gesture in existence today this has
    no observable effect — it exists so right-click/scroll (planned next) land with correct,
    already-tested ordering instead of retrofitting it later.

    Optional: diagnostics(frame) -> dict[str, DiagValue], a pure read-only view of the numbers
    this gesture thresholds on (queried via getattr, never required).
    Optional: held_pointer, the (x, y) this gesture is keeping the pointer at, or None; and
    cancel_click(), called while a higher-priority gesture owns the mouse: a click in progress
    must then end without clicking.
    """
    name: str
    priority: int

    def reset(self) -> None:
        """Called on daemon STOP and on construction. Must clear all internal state."""
        ...

    def on_hand_lost(self) -> List[Intent]:
        """Called once when tracking stops seeing a hand. May emit cleanup Intents (e.g.
        button_up if a drag was in progress)."""
        ...

    def evaluate(self, frame: GestureFrame) -> List[Intent]:
        """Called once per frame while a hand is tracked and the daemon is active."""
        ...
