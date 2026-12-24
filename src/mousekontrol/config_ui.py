"""config_ui.py — UI metadata for config dataclass fields (Qt-free).

A config field opts into the settings window by carrying `metadata=ui(...)`:

    notches_per_pixel: float = field(default=0.025, metadata=ui(
        "Scroll speed", min=0.005, max=0.2, step=0.005))

Fields without this metadata are invisible to the GUI. The GUI builds its forms by walking
list_ui_fields() over each config object, so a new gesture's config class shows up
automatically once its fields are annotated (see gestures/registry.py's discovery).
"""

from dataclasses import MISSING, dataclass, fields
from typing import Any, Optional


@dataclass(frozen=True)
class UiMeta:
    label: str  # English; the GUI translates label and help through i18n.tr()
    min: Optional[float] = None
    max: Optional[float] = None
    step: Optional[float] = None
    help: str = ""
    restart: bool = False  # True: change only takes effect after the daemon restarts


def ui(label, min=None, max=None, step=None, help="", restart=False) -> dict:
    return {"ui": UiMeta(label, min, max, step, help, restart)}


@dataclass(frozen=True)
class UiField:
    name: str
    value: Any
    meta: UiMeta
    kind: str  # "bool" | "int" | "float"


def _kind_of(name, default) -> str:
    # bool first: bool is a subclass of int.
    if isinstance(default, bool):
        return "bool"
    if isinstance(default, int):
        return "int"
    if isinstance(default, float):
        return "float"
    raise TypeError(f"config field {name!r} has unsupported UI default type {type(default).__name__}")


def _present(kind, value, default):
    """The value to show for a field of declared `kind`. YAML can hold a runtime value of a
    different type than the declaration (`reengage_timeout: 1` in a float field, or a string):
    ints widen to float, anything else incompatible falls back to the default."""
    if isinstance(value, bool):
        return value if kind == "bool" else default
    if kind == "int":
        return value if isinstance(value, int) else default
    if kind == "float":
        return float(value) if isinstance(value, (int, float)) else default
    return default


def list_ui_fields(cfg) -> list:
    result = []
    for f in fields(cfg):
        meta = f.metadata.get("ui")
        if meta is None:
            continue
        default = field_default(cfg, f.name)
        kind = _kind_of(f.name, default)
        result.append(UiField(f.name, _present(kind, getattr(cfg, f.name), default), meta, kind))
    return result


def field_default(cfg, name: str):
    for f in fields(cfg):
        if f.name == name:
            if f.default is not MISSING:
                return f.default
            if f.default_factory is not MISSING:
                return f.default_factory()
            break
    raise KeyError(f"{type(cfg).__name__} has no defaulted field {name!r}")
