"""Language detection and completeness of the Turkish catalog."""
import ast
import string
import unittest
from pathlib import Path

import mousekontrol
from mousekontrol import i18n
from mousekontrol.config import Config
from mousekontrol.config_ui import list_ui_fields
from mousekontrol.i18n_tr import NAMES_TR, TR

PACKAGE = Path(mousekontrol.__file__).parent


def _tr_literals():
    """Every constant first argument of a tr(...) call in the package."""
    for path in PACKAGE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "tr"
                    and node.args and isinstance(node.args[0], ast.Constant)):
                yield path.name, node.args[0].value


def _fields(text):
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


class TestDetectLanguage(unittest.TestCase):
    def test_detection(self):
        for env, expected in (
            ({"LANG": "tr_TR.UTF-8"}, "tr"),
            ({"LANG": "de_DE.UTF-8"}, "en"),
            ({"LC_ALL": "C", "LANG": "tr_TR.UTF-8"}, "tr"),   # start scripts force LC_ALL=C
            ({"LANGUAGE": "en:tr", "LANG": "tr_TR.UTF-8"}, "en"),
            ({}, "en"),
        ):
            with self.subTest(env=env):
                self.assertEqual(i18n.detect_language(env), expected)


class TestCatalog(unittest.TestCase):
    def test_every_gui_string_has_a_turkish_text(self):
        literals = list(_tr_literals())
        self.assertGreater(len(literals), 20)   # the scan itself works
        missing = [item for item in literals if item[1] not in TR]
        self.assertEqual(missing, [])

    def test_every_config_label_and_help_has_a_turkish_text(self):
        config = Config()
        targets = [*config.gestures.values(), config.tracking, config.motion, config.camera,
                   config.daemon]
        texts = [t for cfg in targets for f in list_ui_fields(cfg) for t in (f.meta.label, f.meta.help) if t]
        self.assertGreater(len(texts), 30)
        self.assertEqual([t for t in texts if t not in TR], [])

    def test_placeholders_match(self):
        for english, turkish in TR.items():
            self.assertEqual(_fields(english), _fields(turkish), english)

    def test_every_name_is_translated(self):
        self.assertEqual(set(i18n.NAMES), set(NAMES_TR))


if __name__ == "__main__":
    unittest.main()
