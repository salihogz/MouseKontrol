"""config_writer.py: comment-preserving, atomic, targeted config saves."""
import tempfile
import unittest
from pathlib import Path

import yaml

from mousekontrol.config_writer import save_changes

SAMPLE = """\
# top comment
camera:
  index: 0   # which camera
  fps: 30

gestures:
  pinch_click:
    enabled: true
    click_enter_threshold: 0.24  # tuned 2026-08-15
"""


class TestSaveChanges(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.path = Path(self._dir.name) / "config.yaml"
        self.path.write_text(SAMPLE, encoding="utf-8")

    def _load(self):
        return yaml.safe_load(self.path.read_text(encoding="utf-8"))

    def test_updates_only_the_changed_key_and_keeps_comments(self):
        save_changes(self.path, {"gestures.pinch_click.click_enter_threshold": 0.3})
        text = self.path.read_text(encoding="utf-8")
        self.assertEqual(self._load()["gestures"]["pinch_click"]["click_enter_threshold"], 0.3)
        self.assertIn("# top comment", text)
        self.assertIn("# which camera", text)
        self.assertIn("# tuned 2026-08-15", text)
        self.assertEqual(self._load()["camera"], {"index": 0, "fps": 30})

    def test_creates_missing_section_and_leaf(self):
        save_changes(self.path, {"gestures.scroll.invert": True, "motion.roi_margin_x": 0.4})
        data = self._load()
        self.assertIs(data["gestures"]["scroll"]["invert"], True)
        self.assertEqual(data["motion"]["roi_margin_x"], 0.4)
        self.assertTrue(data["gestures"]["pinch_click"]["enabled"])

    def test_value_types_survive(self):
        save_changes(self.path, {"camera.fps": 60, "gestures.pinch_click.enabled": False})
        data = self._load()
        self.assertEqual(data["camera"]["fps"], 60)
        self.assertIsInstance(data["camera"]["fps"], int)
        self.assertIs(data["gestures"]["pinch_click"]["enabled"], False)

    def test_missing_file_is_created(self):
        new = Path(self._dir.name) / "sub" / "fresh.yaml"
        save_changes(new, {"gestures.scroll.invert": False})
        self.assertEqual(yaml.safe_load(new.read_text(encoding="utf-8")),
                         {"gestures": {"scroll": {"invert": False}}})

    def test_no_temp_file_left_behind(self):
        save_changes(self.path, {"camera.fps": 25})
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["config.yaml"])

    def test_non_ascii_comment_roundtrips(self):
        self.path.write_text("# Türkçe yorum\ncamera:\n  fps: 30\n", encoding="utf-8")
        save_changes(self.path, {"camera.fps": 31})
        self.assertIn("# Türkçe yorum", self.path.read_text(encoding="utf-8"))

    def test_long_string_value_is_not_refolded(self):
        long_text = " ".join(f"word{i}" for i in range(80))
        save_changes(self.path, {"gestures.pinch_click.note": long_text})
        text = self.path.read_text(encoding="utf-8")
        self.assertIn(f"note: {long_text}\n", text)   # one line, not wrapped at 80 columns
        self.assertEqual(self._load()["gestures"]["pinch_click"]["note"], long_text)

    def test_corrupt_yaml_leaves_file_untouched(self):
        self.path.write_text("camera: [unclosed\n", encoding="utf-8")
        with self.assertRaises(Exception):
            save_changes(self.path, {"camera.fps": 31})
        self.assertEqual(self.path.read_text(encoding="utf-8"), "camera: [unclosed\n")


if __name__ == "__main__":
    unittest.main()
