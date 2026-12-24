"""gestures/registry.py — Faz 5: pkgutil-based gesture discovery. Replaces Faz 1's hardcoded
single-gesture wiring in daemon.py. A gesture module is discoverable if it defines two
module-level names: GESTURE_CLASS (a class implementing the Gesture protocol, see
gestures/base.py) and CONFIG_CLASS (that gesture's config dataclass, subclassing
GestureConfigBase). The registry key is the module's own filename (e.g. pinch_click.py ->
"pinch_click"), matching the config.yaml section name — no separate name constant to keep in
sync.

A module that raises on import, or is missing either required name, is skipped with a logged
warning rather than crashing daemon startup — one broken/misconfigured gesture module must never
take the whole daemon down.
"""

import importlib
import logging
import pkgutil
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, List, Optional

import mousekontrol.gestures as _gestures_pkg

from .base import Gesture, GestureConfigBase

logger = logging.getLogger("mousekontrol")


@dataclass(frozen=True)
class GestureRegistration:
    gesture_class: type
    config_class: type


@lru_cache(maxsize=1)
def discover() -> Dict[str, GestureRegistration]:
    """Scans this package for gesture modules. Memoized — callers (config.py, daemon.py) can
    call this freely without re-scanning; tests that need a fresh scan (e.g. after injecting a
    temporary module) must call discover.cache_clear() first."""
    registrations: Dict[str, GestureRegistration] = {}
    skipped: Dict[str, str] = {}
    for module_info in pkgutil.iter_modules(_gestures_pkg.__path__):
        name = module_info.name
        try:
            module = importlib.import_module(f"mousekontrol.gestures.{name}")
            gesture_class = getattr(module, "GESTURE_CLASS", None)
            config_class = getattr(module, "CONFIG_CLASS", None)
            if gesture_class is None or config_class is None:
                continue
            registrations[name] = GestureRegistration(gesture_class, config_class)
        except Exception as exc:
            logger.warning(f"gestures.registry: skipping {name!r} — {exc}")
            skipped[name] = str(exc)
    discover.last_skipped = skipped
    return registrations


discover.last_skipped = {}


def build_gesture_list(
    gesture_configs: Dict[str, GestureConfigBase],
    discovered: Optional[Dict[str, GestureRegistration]] = None,
) -> List[Gesture]:
    """Intersects gesture_configs (from Config.gestures) with discover()'s registrations,
    instantiates each enabled gesture via its GESTURE_CLASS(cfg), and returns them sorted by
    priority descending — higher priority runs first (see Gesture protocol docstring).
    `discovered` defaults to a real discover() call; tests pass a fake dict to avoid touching
    the real package scan."""
    if discovered is None:
        discovered = discover()
    gestures: List[Gesture] = []
    for name, cfg in gesture_configs.items():
        if not cfg.enabled:
            continue
        registration = discovered.get(name)
        if registration is None:
            continue
        gestures.append(registration.gesture_class(cfg))
    gestures.sort(key=lambda g: g.priority, reverse=True)
    return gestures
