"""gui/tabs_factory.py — adds the settings and diagnostics tabs to the main window."""

from .tabs.diagnostics import DiagnosticsTab
from .tabs.settings import SettingsTab


def add_settings_tabs(window, model, runner) -> None:
    on_changed = window.refresh_buttons
    window.add_tab(SettingsTab(model, ("gestures.",), on_changed), "Gestures")
    window.add_tab(SettingsTab(model, ("tracking", "motion", "camera", "daemon"), on_changed), "Camera and cursor")
    window.add_tab(DiagnosticsTab(runner), "Diagnostics")
