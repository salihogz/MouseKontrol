"""config.py — nested, validated configuration (Mimari İlke #6: config fail-fast, never a
silent fallback to defaults on an invalid value).
"""

import math
import os
import sys
from dataclasses import MISSING, dataclass, field, fields
from pathlib import Path
from typing import Dict, Optional

import yaml

from .config_ui import ui
from .gestures.base import GestureConfigBase
from .gestures.registry import discover as discover_gestures


class ConfigError(Exception):
    """Raised on any invalid or unrecognized config value. Callers must treat this as fatal —
    never catch-and-continue with defaults."""


@dataclass
class CameraConfig:
    index: int = field(default=0, metadata=ui("Camera number", min=0, max=9, restart=True))
    width: int = field(default=640, metadata=ui("Width", min=160, max=4096, step=16, restart=True))
    height: int = field(default=480, metadata=ui("Height", min=120, max=2160, step=16, restart=True))
    fps: int = field(default=30, metadata=ui("FPS", min=5, max=120, restart=True))
    # Many webcams silently drop from 30 to 15 fps in dim light (exposure_dynamic_framerate).
    # True keeps the frame rate fixed (see camera_controls.py); False restores the camera's own
    # default behavior. Linux/v4l2-ctl only; elsewhere it is a no-op.
    disable_dynamic_framerate: bool = field(default=True, metadata=ui(
        "Keep the frame rate in dim light",
        restart=True,
        help="On: the camera keeps its FPS in dim light (the image may be darker or noisier). "
             "Off: the camera's own default. Linux only (v4l2-ctl)."))
    # Faz 3 (camera resilience, see capture.py): how many consecutive failed cap.read() calls
    # before giving up on the current device handle and reconnecting from scratch.
    read_failure_threshold: int = 5
    # Reconnect backoff schedule in seconds; the last value repeats once exhausted (e.g. with
    # the default [1, 2, 5, 10], attempts 5+ all wait 10s).
    reconnect_backoff_s: list = field(default_factory=lambda: [1.0, 2.0, 5.0, 10.0])
    # Processor-side: if no new frame arrives within this many seconds (camera DEGRADED/
    # RECONNECTING/still CONNECTING), treat it like a lost hand -- release any held button
    # (Mimari İlke #1, no stuck button) rather than silently freezing mid-drag.
    stale_frame_timeout_s: float = 0.5

    def validate(self):
        if not (0 <= self.index <= 63):
            raise ConfigError("camera.index must be within [0, 63]")
        if not (0 < self.width <= 16384 and 0 < self.height <= 16384):
            raise ConfigError("camera.width/height must be within (0, 16384]")
        if not (0 < self.fps <= 1000):
            raise ConfigError("camera.fps must be within (0, 1000]")
        if self.read_failure_threshold < 1:
            raise ConfigError("camera.read_failure_threshold must be >= 1")
        if not self.reconnect_backoff_s or any(b <= 0 for b in self.reconnect_backoff_s):
            raise ConfigError("camera.reconnect_backoff_s must be a non-empty list of positive numbers")
        if self.stale_frame_timeout_s <= 0:
            raise ConfigError("camera.stale_frame_timeout_s must be positive")


@dataclass
class TrackingConfig:
    model_path: str = ""  # resolved by load_config() if left empty
    min_hand_detection_confidence: float = 0.75
    min_hand_presence_confidence: float = 0.75
    min_tracking_confidence: float = 0.75
    # Off by default: it changes every measured pinch ratio and scroll angle, so the hand-tuned
    # gesture thresholds must be re-checked in the Diagnostics tab when it is switched on.
    aspect_correction: bool = field(default=False, metadata=ui(
        "Hand roll correction",
        help="On: the pinch ratio stays the same when the hand is turned sideways. After switching it "
             "on, re-check the thresholds in the Diagnostics tab."))

    def validate(self):
        for name in (
            "min_hand_detection_confidence",
            "min_hand_presence_confidence",
            "min_tracking_confidence",
        ):
            value = getattr(self, name)
            if not (0.0 <= value <= 1.0):
                raise ConfigError(f"tracking.{name} must be within [0, 1], got {value}")


@dataclass
class MotionConfig:
    # Tuned 2026-08-15 after real-world testing: user reported needing too much physical hand
    # movement to reach screen edges, and jittery/unstable cursor tracking. roi_margin_x/y
    # raised (0.23/0.27 -> 0.32/0.36) for higher gain -- a SMALLER mapped region of the camera
    # frame covers the FULL screen, so a given hand movement now translates to more cursor
    # movement (see cursor_mapper.CursorMapper.process(): raw_nx = (mcp_x - mx) / (1 - 2*mx),
    # so a larger margin shrinks the denominator and amplifies the same input delta). min_cutoff
    # lowered (0.015 -> 0.010) for more baseline smoothing to compensate -- higher gain also
    # amplifies raw hand-tracking jitter, so the filter needs to work harder to stay stable.
    # smooth_beta/min_cutoff lowered further (0.05/0.010 -> 0.03/0.006) after the user asked
    # for more stability/less jitter specifically. OneEuroFilter tuning direction: lower
    # min_cutoff = smoother baseline (less jitter when the hand is still/slow, more lag);
    # lower beta = less jitter during fast movement too (also more lag/rubber-band feel).
    # These are starting points, not final answers -- tune to taste in
    # ~/.config/mousekontrol/config.yaml, no code change needed.
    smooth_beta: float = field(default=0.03, metadata=ui(
        "Smoothing in fast motion (beta)", min=0.001, max=0.2, step=0.001, restart=True,
        help="Lower = less jitter, more lag"))
    min_cutoff: float = field(default=0.006, metadata=ui(
        "Base smoothing (min cutoff)", min=0.001, max=0.05, step=0.001, restart=True,
        help="Lower = less jitter when the hand is still"))
    max_delta: float = field(default=0.28, metadata=ui(
        "Jump limit", min=0.05, max=0.6, step=0.01))
    max_jump_frames: int = field(default=3, metadata=ui(
        "Frames before a jump is accepted", min=1, max=10))
    roi_margin_x: float = field(default=0.32, metadata=ui(
        "Horizontal margin", min=0.0, max=0.45, step=0.01,
        help="Higher = less hand movement covers the whole screen"))
    roi_margin_y: float = field(default=0.36, metadata=ui(
        "Vertical margin", min=0.0, max=0.45, step=0.01))

    def validate(self):
        if not (0.0 <= self.roi_margin_x < 0.5):
            raise ConfigError(f"motion.roi_margin_x must be within [0, 0.5), got {self.roi_margin_x}")
        if not (0.0 <= self.roi_margin_y < 0.5):
            raise ConfigError(f"motion.roi_margin_y must be within [0, 0.5), got {self.roi_margin_y}")
        if self.max_jump_frames < 1:
            raise ConfigError("motion.max_jump_frames must be >= 1")
        # OneEuroFilter divides by min_cutoff (alpha = 1 / (1 + 1/(2*pi*cutoff*te))): 0 raises
        # ZeroDivisionError the first frame the filtered velocity is exactly 0 (hand perfectly
        # still, or clamped at an ROI edge) and kills the processor loop; negative is nonsense.
        if not self.min_cutoff > 0:
            raise ConfigError(f"motion.min_cutoff must be > 0, got {self.min_cutoff}")
        if not self.smooth_beta >= 0:
            raise ConfigError(f"motion.smooth_beta must be >= 0, got {self.smooth_beta}")
        if not self.max_delta > 0:
            raise ConfigError(f"motion.max_delta must be > 0, got {self.max_delta}")


@dataclass
class InputConfig:
    backend: str = "auto"  # evdev on Linux, win32 on Windows (input_backend.create_backend)
    device_name: str = "MouseKontrol Virtual Pointer"
    # "Virtual canvas" size CursorMapper's pixel-space math and EvdevBackend's normalization
    # both use -- does NOT need to match the real screen resolution (see input_backend.py's
    # PointerBackend docstring: the system scales it to the real output).
    virtual_width: int = 1920
    virtual_height: int = 1080

    def validate(self):
        if self.backend not in ("auto", "evdev", "win32"):
            raise ConfigError(f"input.backend must be one of auto/evdev/win32, got {self.backend!r}")
        if self.virtual_width <= 0 or self.virtual_height <= 0:
            raise ConfigError("input.virtual_width/virtual_height must be positive")


@dataclass
class ControlConfig:
    # Faz 4: the mousekontrolctl Unix socket. Disabling this leaves the GUI (mousekontrol-gui)
    # as the only controller.
    enabled: bool = True
    socket_path: str = ""  # resolved by load_config() if left empty (XDG_RUNTIME_DIR)

    def validate(self):
        pass


@dataclass
class DaemonConfig:
    start_active: bool = field(default=False, metadata=ui(
        "Start active", restart=True,
        help="On: hand control works as soon as MouseKontrol starts, without pressing Activate"))
    # DEPRECATED and ignored: the cv2 preview window was removed in favor of mousekontrol-gui.
    # The key is still accepted (config fail-fast must not break existing config files that
    # set it) and Daemon logs a warning when it is true.
    debug_preview: bool = False

    def validate(self):
        pass


@dataclass
class GuiConfig:
    language: str = "auto"  # "auto" follows the system locale, see i18n.py

    def validate(self):
        if self.language not in ("auto", "en", "tr"):
            raise ConfigError(f"gui.language must be one of auto/en/tr, got {self.language!r}")


@dataclass
class LoggingConfig:
    level: str = "INFO"
    dir: str = ""  # resolved by load_config() if left empty
    max_bytes: int = 5_000_000
    backup_count: int = 3

    def validate(self):
        if self.level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
            raise ConfigError(f"logging.level must be one of DEBUG/INFO/WARNING/ERROR, got {self.level!r}")
        if self.max_bytes <= 0:
            raise ConfigError("logging.max_bytes must be positive")
        if self.backup_count < 0:
            raise ConfigError("logging.backup_count must be >= 0")


@dataclass
class Config:
    camera: CameraConfig = field(default_factory=CameraConfig)
    tracking: TrackingConfig = field(default_factory=TrackingConfig)
    motion: MotionConfig = field(default_factory=MotionConfig)
    gestures: Dict[str, GestureConfigBase] = field(
        default_factory=lambda: {
            name: reg.config_class() for name, reg in discover_gestures().items()
        }
    )
    input: InputConfig = field(default_factory=InputConfig)
    control: ControlConfig = field(default_factory=ControlConfig)
    daemon: DaemonConfig = field(default_factory=DaemonConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    gui: GuiConfig = field(default_factory=GuiConfig)

    def validate(self):
        self.camera.validate()
        self.tracking.validate()
        self.motion.validate()
        for gesture_name, gesture_cfg in self.gestures.items():
            gesture_cfg.validate()
        self.input.validate()
        self.control.validate()
        self.daemon.validate()
        self.logging.validate()
        self.gui.validate()


def _default_of_field(instance, key: str):
    for f in fields(instance):
        if f.name == key:
            if f.default is not MISSING:
                return f.default
            if f.default_factory is not MISSING:
                return f.default_factory()
    return None


def _coerce(path: str, value, default):
    """Strictly type-checks a YAML value against the field's declared type (taken from its
    default) and returns it, widened int -> float where the field is a float. Python's
    truthiness would otherwise turn start_active: "false" into True, a NaN threshold would
    silently disable a gesture, and a str in a numeric field would crash validate() with a raw
    TypeError instead of a ConfigError (Mimari İlke #6: invalid config is fatal and clear)."""
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise ConfigError(f"{path} must be true or false, got {value!r}")
        return value
    if isinstance(default, int):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(f"{path} must be an integer, got {value!r}")
        return value
    if isinstance(default, float):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"{path} must be a number, got {value!r}")
        number = float(value)
        if not math.isfinite(number):
            raise ConfigError(f"{path} must be a finite number, got {value!r}")
        return number
    if isinstance(default, str):
        if not isinstance(value, str):
            raise ConfigError(f"{path} must be a string, got {value!r}")
        if "\x00" in value:
            raise ConfigError(f"{path} must not contain NUL bytes")
        return value
    if isinstance(default, list):
        if not isinstance(value, list):
            raise ConfigError(f"{path} must be a list, got {value!r}")
        items = []
        for item in value:
            if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item):
                raise ConfigError(f"{path} must be a list of finite numbers, got {value!r}")
            items.append(float(item))
        return items
    return value


def _apply_section(instance, data: Optional[dict], section_name: str):
    if data is None:
        return
    if not isinstance(data, dict):
        raise ConfigError(f"{section_name} must be a mapping of setting -> value, got {data!r}")
    # Allow-list is the dataclass FIELDS, not hasattr(): hasattr also accepts methods such as
    # `validate`, and setattr-ing a number over one made cfg.validate() raise a raw TypeError.
    allowed = {f.name for f in fields(instance)}
    for key, value in data.items():
        if not isinstance(key, str) or key not in allowed:
            raise ConfigError(f"unknown config key: {section_name}.{key}")
        setattr(instance, key, _coerce(f"{section_name}.{key}", value, _default_of_field(instance, key)))


def _user_dir(xdg_name: str, home_fallback: str, windows_name: str) -> Path:
    """Our folder in the user's config/data/state area. An empty variable counts as unset (XDG
    spec); it used to give a path relative to the current directory."""
    base = os.environ.get(windows_name if sys.platform == "win32" else xdg_name)
    return (Path(base) if base else Path.home() / home_fallback) / "mousekontrol"


def resolve_config_path(explicit: Optional[Path] = None) -> Path:
    if explicit:
        return explicit
    return _user_dir("XDG_CONFIG_HOME", ".config", "APPDATA") / "config.yaml"


#: Files shipped inside the package (config template, hand model, icon).
DATA_DIR = Path(__file__).resolve().parent / "data"


def _default_config_template_path() -> Path:
    return DATA_DIR / "default_config.yaml"


def _default_model_path() -> str:
    candidate = DATA_DIR / "hand_landmarker.task"
    if candidate.exists():
        return str(candidate)
    return str(_user_dir("XDG_DATA_HOME", ".local/share", "LOCALAPPDATA") / "models" / "hand_landmarker.task")


def _default_log_dir() -> str:
    return str(_user_dir("XDG_STATE_HOME", ".local/state", "LOCALAPPDATA"))


def _default_control_socket_path() -> str:
    if sys.platform == "win32":
        return ""  # no Unix sockets in Python there; the window is the only controller
    # Faz 4: XDG_RUNTIME_DIR is the correct category for this -- ephemeral, per-login-session,
    # and (per the XDG base dir spec, and enforced by systemd-logind in practice) already only
    # accessible to this user, matching the control socket's own 0700 dir / 0600 file
    # permissions (control_server.py) rather than relying on either alone.
    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return str(Path(xdg_runtime) / "mousekontrol" / "control.sock")


def ensure_config_exists(path: Optional[Path] = None) -> Path:
    # NOTE: every read_text()/write_text() call in this function passes encoding="utf-8"
    # explicitly. Without it, Path.read_text()/write_text() fall back to
    # locale.getpreferredencoding(), which Faz 0 found resolves to ASCII once LC_ALL=C is
    # forced (required for the MediaPipe Tasks API locale fix, see tracking.py) combined with
    # non-tty output — the exact same failure mode as the logging Unicode crash, but here it
    # crashes on reading/writing this config file if it (or its template) contains a single
    # non-ASCII character, e.g. an em dash in a comment. Same rule as logging_setup.py: be
    # explicit about encoding, don't rely on the ambient locale.
    cfg_path = resolve_config_path(path)
    if not cfg_path.exists():
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        template = _default_config_template_path()
        if template.exists():
            cfg_path.write_text(template.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            cfg_path.write_text(
                "# mousekontrol config (auto-generated, no template found)\n", encoding="utf-8"
            )
    return cfg_path


_TOP_LEVEL_SECTIONS = frozenset(
    {"camera", "tracking", "motion", "gestures", "input", "control", "daemon", "logging", "gui"}
)


def existing_config_path(option: Optional[str]) -> Optional[Path]:
    """The --config command line option. Only the default file is created when missing; a mistyped
    name must not quietly become a new file with default settings."""
    if option and not Path(option).exists():
        raise ConfigError(f"{option} does not exist")
    return Path(option) if option else None


def load_config(path: Optional[Path] = None) -> Config:
    """Loads and validates config. Raises ConfigError on any invalid/unrecognized value —
    callers must NOT catch this and silently fall back to defaults (Mimari İlke #6)."""
    try:
        return _load_config(path)
    except (yaml.YAMLError, OSError, ValueError, OverflowError, RecursionError) as exc:
        # The last three: numbers with hundreds of digits, thousands of nested brackets.
        raise ConfigError(f"{resolve_config_path(path)} could not be read: {exc}") from exc


def _load_config(path: Optional[Path]) -> Config:
    cfg_path = ensure_config_exists(path)
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{cfg_path}: top-level YAML must be a mapping")

    # Same fail-fast rule as every nested level: a typo'd section ("motions:") must not be
    # silently ignored in favor of defaults.
    unknown_sections = set(raw) - _TOP_LEVEL_SECTIONS
    if unknown_sections:
        raise ConfigError(f"unknown config section: {', '.join(sorted(map(str, unknown_sections)))}")

    cfg = Config()
    _apply_section(cfg.camera, raw.get("camera"), "camera")
    _apply_section(cfg.tracking, raw.get("tracking"), "tracking")
    _apply_section(cfg.motion, raw.get("motion"), "motion")

    gestures_raw = raw.get("gestures")
    if gestures_raw is None:
        gestures_raw = {}
    if not isinstance(gestures_raw, dict):
        raise ConfigError("gestures section must be a mapping of gesture name -> settings")
    for gesture_name, gesture_data in gestures_raw.items():
        if gesture_name not in cfg.gestures:
            why = getattr(discover_gestures, "last_skipped", {}).get(gesture_name)
            raise ConfigError(
                f"unknown gesture in config: {gesture_name!r}"
                + (f" (module was skipped at discovery: {why})" if why else "")
            )
        _apply_section(cfg.gestures[gesture_name], gesture_data, f"gestures.{gesture_name}")

    _apply_section(cfg.input, raw.get("input"), "input")
    _apply_section(cfg.control, raw.get("control"), "control")
    _apply_section(cfg.daemon, raw.get("daemon"), "daemon")
    _apply_section(cfg.logging, raw.get("logging"), "logging")
    _apply_section(cfg.gui, raw.get("gui"), "gui")

    if not cfg.tracking.model_path:
        cfg.tracking.model_path = _default_model_path()
    if not cfg.logging.dir:
        cfg.logging.dir = _default_log_dir()
    if not cfg.control.socket_path:
        cfg.control.socket_path = _default_control_socket_path()

    cfg.validate()
    return cfg
