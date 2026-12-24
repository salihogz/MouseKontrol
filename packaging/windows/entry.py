"""What MouseKontrol.exe runs (PyInstaller needs a script, not an entry point)."""
import sys

from mousekontrol.gui.app import main

sys.exit(main())
