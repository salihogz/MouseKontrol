"""scripts/install_desktop.sh, run on a copy of the needed files with its own HOME."""
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import mousekontrol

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


@unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "geteuid") and os.geteuid(),
                     "Linux, as a normal user")
class TestInstaller(unittest.TestCase):
    """install.sh without a download; the full installation runs in packaging/try_install.sh (CI)."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.data = self.home / ".local/share"

    def _run(self, *args, lang="C"):
        # No sudo in PATH: these tests must not be able to change the system.
        tools = self.home / "tools"
        if not tools.exists():
            tools.mkdir()
            for name in ("bash", "uname", "rm", "rmdir", "grep"):
                (tools / name).symlink_to(shutil.which(name))
        return subprocess.run([shutil.which("bash"), str(ROOT / "install.sh"), *args],
                              env={"PATH": str(tools), "HOME": str(self.home), "LANG": lang},
                              stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8")

    def _entry(self, program):
        entry = self.data / "applications/mousekontrol.desktop"
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text(f'[Desktop Entry]\nExec="{program}"\n')
        return entry

    def test_remove_deletes_the_installation_and_keeps_settings_and_other_files(self):
        base = self.data / "mousekontrol"
        (base / "app-abcdefgh/bin").mkdir(parents=True)
        (base / "current").symlink_to("app-abcdefgh")
        (base / "models").mkdir()
        settings = self.home / ".config/mousekontrol/config.yaml"
        settings.parent.mkdir(parents=True)
        settings.write_text("x")
        entry = self._entry(base / "current/bin/mousekontrol-gui")
        result = self._run("--remove")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([p.name for p in base.iterdir()], ["models"])
        self.assertFalse(entry.exists())
        self.assertTrue(settings.exists())

    def test_remove_keeps_a_menu_entry_of_another_copy(self):
        entry = self._entry("/somewhere/MouseKontrol/.venv/bin/mousekontrol-gui")
        self.assertEqual(self._run("--remove").returncode, 0)
        self.assertTrue(entry.exists())

    def test_an_unknown_option_changes_nothing(self):
        result = self._run("--rmove")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Usage", result.stderr)
        self.assertEqual([p.name for p in self.home.iterdir()], ["tools"])

    def test_messages_follow_the_system_language(self):
        self.assertIn("was removed", self._run("--remove").stdout)
        self.assertIn("kaldırıldı", self._run("--remove", lang="tr_TR.UTF-8").stdout)

    def test_the_version_matches_the_package(self):
        self.assertIn(f"readonly VERSION={mousekontrol.__version__}\n",
                      (ROOT / "install.sh").read_text(encoding="utf-8"))
        self.assertIn(f'version = "{mousekontrol.__version__}"',
                      (ROOT / "pyproject.toml").read_text(encoding="utf-8"))


class TestModelLicense(unittest.TestCase):
    def test_the_apache_license_ships_next_to_the_hand_model(self):
        text = (ROOT / "src/mousekontrol/data/hand_landmarker.LICENSE").read_text(encoding="utf-8")
        self.assertIn("Version 2.0, January 2004", text)
        self.assertIn("END OF TERMS AND CONDITIONS", text)
        self.assertIn("data/hand_landmarker.LICENSE", (ROOT / "pyproject.toml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
