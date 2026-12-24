# PyInstaller recipe for MouseKontrol.exe. Build on Windows, from the repository folder, with
# MouseKontrol installed:  pyinstaller --noconfirm packaging/windows/MouseKontrol.spec
# A folder, not one file: a one-file program unpacks itself again on every start.
import importlib.metadata
import os
import re
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules
from PySide6.QtGui import QGuiApplication, QIcon

ROOT = os.path.abspath(os.path.join(SPECPATH, "..", ".."))
ICON = os.path.join(workpath, "mousekontrol.ico")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_app = QGuiApplication.instance() or QGuiApplication([])
os.makedirs(workpath, exist_ok=True)
_svg = os.path.join(ROOT, "src", "mousekontrol", "data", "mousekontrol.svg")
if not QIcon(_svg).pixmap(256, 256).save(ICON, "ICO"):
    raise SystemExit("could not write the icon")

# License texts of everything that is bundled, one folder per project.
licenses = [(os.path.join(SPECPATH, "licenses"), "licenses"), (os.path.join(ROOT, "LICENSE"), "licenses"),
            (os.path.join(sys.base_prefix, "LICENSE.txt"), "licenses/python")]
with open(os.path.join(ROOT, "packaging", "requirements.txt"), encoding="utf-8") as _file:
    _names = [m[1] for m in map(re.compile(r"([\w.-]+)==").match, _file) if m]
for _name in _names:
    if _name.startswith("evdev"):
        continue
    _found = [f for f in importlib.metadata.files(_name)
              if re.match(r"(licen[sc]e|copying|notice)", f.name, re.I) and f.suffix not in (".py", ".pyc")]
    if not _found and _name not in ("PySide6-Essentials", "shiboken6", "flatbuffers"):  # see licenses/README.txt
        raise SystemExit(f"no license text in {_name}")
    for _path in _found:
        _inside = re.sub(r"^[^/]*\.dist-info/(licenses/)?", "", _path.parent.as_posix() + "/").strip("/")
        licenses.append((str(_path.locate()), "/".join(filter(None, ("licenses", _name, _inside)))))

a = Analysis(
    [os.path.join(SPECPATH, "entry.py")],
    pathex=[os.path.join(ROOT, "src")],
    datas=collect_data_files("mousekontrol") + collect_data_files("mediapipe")
          + licenses,
    binaries=collect_dynamic_libs("mediapipe"),
    # Gestures are found by scanning their folder, which PyInstaller cannot follow.
    hiddenimports=collect_submodules("mousekontrol", filter=lambda name: "evdev" not in name)
                  + ["mediapipe.tasks.c"],
    excludes=["tkinter", "sounddevice", "evdev"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="MouseKontrol", icon=ICON, console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="MouseKontrol", upx=False)
