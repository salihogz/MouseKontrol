MouseKontrol itself is under the MIT license (LICENSE).

This Windows package also contains other projects' software, unchanged. Their license texts are
in the folders next to this file. In particular:

- Qt 6.11.2, PySide6 6.11.2 and Shiboken6 6.11.2 (The Qt Company): GNU LGPL version 3
  (LGPL-3.0.txt, which builds on GPL-3.0.txt). They are separate DLL and .pyd files under
  _internal\PySide6 and _internal\shiboken6, and may be replaced with your own build.
  Source code: https://download.qt.io/official_releases/qt/ and
  https://download.qt.io/official_releases/QtForPython/
- OpenCV: Apache License 2.0; it includes FFmpeg under the GNU LGPL version 2.1
  (opencv-contrib-python, LICENSE-3RD-PARTY.txt).
- MediaPipe, its hand model and FlatBuffers: Apache License 2.0 (mediapipe folder).
- Python: PSF License (python folder).

MouseKontrol's source code and build recipe: https://github.com/salihogz/MouseKontrol
