"""gestures package — Gesture/GestureFrame/GestureConfigBase are the stable interfaces every
gesture module implements. Faz 5's registry.py discovers concrete gesture modules (pkgutil-based,
discovered ∩ config-enabled) instead of this package hardcoding them.
"""

from .base import Gesture, GestureConfigBase, GestureFrame

__all__ = ["Gesture", "GestureConfigBase", "GestureFrame"]
