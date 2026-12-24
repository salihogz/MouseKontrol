"""gui/tabs/settings.py — a scrollable form generated from config UI metadata.

One QGroupBox per SettingsModel section whose key matches one of `key_prefixes` (a prefix
ending in "." matches that namespace, e.g. "gestures."; otherwise the key must match exactly).
Because the rows come from list_ui_fields(), a new gesture's annotated config shows up here with
no GUI change.
"""

from PySide6.QtWidgets import QGroupBox, QScrollArea, QVBoxLayout, QWidget

from ...config_ui import list_ui_fields
from ...i18n import display_name
from ..widgets import SettingRow


def _matches(key: str, prefixes) -> bool:
    return any(key.startswith(p) if p.endswith(".") else key == p for p in prefixes)


class SettingsTab(QScrollArea):
    def __init__(self, model, key_prefixes, on_changed, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.rows = {}
        self._boxes = []  # (box, section title)
        content = QWidget()
        layout = QVBoxLayout(content)
        for section in model.sections():
            if not _matches(section.key, key_prefixes):
                continue
            box = QGroupBox(display_name(section.title))
            self._boxes.append((box, section.title))
            box_layout = QVBoxLayout(box)
            for ui_field in list_ui_fields(section.target):
                row = SettingRow(model, section.key, ui_field, on_changed)
                self.rows[f"{section.key}.{ui_field.name}"] = row
                box_layout.addWidget(row)
            layout.addWidget(box)
        layout.addStretch(1)
        self.setWidget(content)

    def retranslate(self) -> None:
        for box, title in self._boxes:
            box.setTitle(display_name(title))
        for row in self.rows.values():
            row.retranslate()

    def reload(self) -> None:
        for row in self.rows.values():
            row.reload()
