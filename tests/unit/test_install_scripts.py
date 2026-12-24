"""scripts/install_desktop.sh, run on a copy of the needed files with its own HOME."""
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ICON = "src/mousekontrol/data/mousekontrol.svg"


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux desktop entry")
class TestInstallDesktop(unittest.TestCase):
    def _install(self, folder_name):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home, repo = Path(folder.name) / "home", Path(folder.name) / folder_name
        home.mkdir()
        for name in ("scripts/install_desktop.sh", "desktop/mousekontrol.desktop.in", ICON):
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, repo / name)
        self.program = repo / ".venv/bin/mousekontrol-gui"
        self.program.parent.mkdir(parents=True)
        self.program.write_text("#!/bin/sh\n")
        self.program.chmod(0o755)
        env = {"PATH": os.environ["PATH"], "HOME": str(home), "XDG_DATA_HOME": str(home / "data")}
        result = subprocess.run(["bash", str(repo / "scripts/install_desktop.sh")], env=env,
                                capture_output=True, text=True)
        return result, home / "data/applications/mousekontrol.desktop"

    def test_exec_is_one_word_whatever_the_folder_is_called(self):
        for name in ("MouseKontrol", "Mouse Kontrol", "it's (new); #1"):
            with self.subTest(name):
                result, entry = self._install(name)
                self.assertEqual(result.returncode, 0, result.stderr)
                line = next(x for x in entry.read_text(encoding="utf-8").splitlines() if x.startswith("Exec="))
                self.assertEqual(shlex.split(line[len("Exec="):]), [str(self.program)])
                if shutil.which("desktop-file-validate"):
                    check = subprocess.run(["desktop-file-validate", str(entry)], capture_output=True, text=True)
                    self.assertEqual(check.returncode, 0, check.stdout)

    def test_characters_special_inside_exec_are_refused(self):
        for char in '|&%$`"\\':
            with self.subTest(char):
                result, entry = self._install(f"a{char}b")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("unsupported character", result.stderr)
                self.assertFalse(entry.exists())


class TestModelLicense(unittest.TestCase):
    def test_the_apache_license_ships_next_to_the_hand_model(self):
        text = (ROOT / "src/mousekontrol/data/hand_landmarker.LICENSE").read_text(encoding="utf-8")
        self.assertIn("Version 2.0, January 2004", text)
        self.assertIn("END OF TERMS AND CONDITIONS", text)
        self.assertIn("data/hand_landmarker.LICENSE", (ROOT / "pyproject.toml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
