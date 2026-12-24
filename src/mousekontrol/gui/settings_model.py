"""gui/settings_model.py — Qt-free model behind the settings tabs.

Edits are applied immediately to the SAME config dataclass instances the running Daemon holds
(gesture objects keep `self.cfg` and read thresholds per frame), which is what makes live
tuning work. Every edit is validated with the owning section's validate(); a ConfigError
restores the previous value and is returned as text for the GUI to show (Mimari İlke #6: an
invalid value is never applied).

Cross-field rules (e.g. exit threshold > enter threshold) are checked after each single edit,
so the order of edits matters: to raise an enter threshold above the current exit threshold,
raise the exit threshold first.

Values are type-checked against the field's UI kind before being applied, so a wrong-typed
value never reaches the live config.
"""

import dataclasses
import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from ..config import Config, ConfigError
from ..config_ui import field_default, list_ui_fields


def _same(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)
    return a == b


@dataclass(frozen=True)
class Section:
    key: str       # dotted prefix, e.g. "gestures.scroll"
    title: str
    target: object


class SettingsModel:
    def __init__(self, config: Config):
        self.config = config
        self._baseline: Dict[str, Any] = self._snapshot()          # last load/save/revert
        self._started: Dict[str, Any] = dict(self._baseline)       # values the daemon started with

    def sections(self) -> List[Section]:
        result = [
            Section(f"gestures.{name}", name, cfg)
            for name, cfg in sorted(self.config.gestures.items())
        ]
        result.append(Section("tracking", "tracking", self.config.tracking))
        result.append(Section("motion", "motion", self.config.motion))
        result.append(Section("camera", "camera", self.config.camera))
        result.append(Section("daemon", "daemon", self.config.daemon))
        return result

    # --- helpers ---------------------------------------------------------------------------
    def _resolve(self, dotted: str):
        """Returns (section, field_name) for a dotted key, or raises KeyError."""
        prefix, _, name = dotted.rpartition(".")
        for section in self.sections():
            if section.key == prefix:
                if name not in {f.name for f in list_ui_fields(section.target)}:
                    raise KeyError(dotted)
                return section, name
        raise KeyError(dotted)

    def _snapshot(self) -> Dict[str, Any]:
        snap = {}
        for section in self.sections():
            for f in list_ui_fields(section.target):
                snap[f"{section.key}.{f.name}"] = f.value
        return snap

    def _restart_keys(self) -> set:
        keys = set()
        for section in self.sections():
            for f in list_ui_fields(section.target):
                if f.meta.restart:
                    keys.add(f"{section.key}.{f.name}")
        return keys

    # --- public API ------------------------------------------------------------------------
    def get_value(self, dotted: str):
        section, name = self._resolve(dotted)
        return getattr(section.target, name)

    def section_of(self, dotted: str):
        """The config object that holds this setting."""
        return self._resolve(dotted)[0].target

    def set_value(self, dotted: str, value) -> Optional[str]:
        section, name = self._resolve(dotted)
        kind = next(f.kind for f in list_ui_fields(section.target) if f.name == name)
        if kind == "bool":
            ok = isinstance(value, bool)
        elif kind == "int":
            ok = isinstance(value, int) and not isinstance(value, bool)
        else:  # float: plain ints are accepted and coerced so the config keeps its float type
            ok = isinstance(value, (int, float)) and not isinstance(value, bool)
            if ok:
                value = float(value)
        if not ok:
            return f"{dotted} expects {kind}, got {type(value).__name__}"
        # Validate a COPY first and only then write the live object: the daemon thread reads
        # this same config, so set-then-roll-back exposed a rejected value (e.g. an inverted
        # click enter/exit pair) to the processor loop for the duration of the check.
        try:
            dataclasses.replace(section.target, **{name: value}).validate()
        except ConfigError as exc:
            return str(exc)
        except Exception as exc:
            return f"{type(exc).__name__}: {exc}"
        setattr(section.target, name, value)
        return None

    def reset_to_default(self, dotted: str) -> Optional[str]:
        section, name = self._resolve(dotted)
        return self.set_value(dotted, field_default(section.target, name))

    def dirty(self) -> Dict[str, Any]:
        current = self._snapshot()
        return {k: v for k, v in current.items() if not _same(v, self._baseline[k])}

    def restart_pending(self) -> bool:
        current = self._snapshot()
        return any(not _same(current[k], self._started[k]) for k in self._restart_keys())

    def mark_saved(self) -> None:
        self._baseline = self._snapshot()

    def mark_restarted(self) -> None:
        self._started = self._snapshot()

    def revert(self) -> None:
        for dotted, value in self._baseline.items():
            section, name = self._resolve(dotted)
            setattr(section.target, name, value)
