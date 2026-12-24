#!/usr/bin/env python3
"""Faz 2 manual/physical verification script.

Moves the real cursor around using EvdevBackend and asks you to confirm each step with your
eyes -- this is the one part of Faz 2 that cannot be automated: it's checking whether GNOME/
libinput actually interprets the INPUT_PROP_POINTER virtual device the way the plan assumes.

Run from the repo root:
    .venv/bin/python scripts/verify_evdev_backend.py

See README.md if device creation fails (the udev rule is needed).
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mousekontrol.config import InputConfig
from mousekontrol.evdev_backend import EvdevBackend
from mousekontrol.input_backend import InputBackendUnavailable


def wait(prompt):
    input(f"\n>>> {prompt}\n    (press Enter to continue) ")


def main():
    cfg = InputConfig()
    backend = EvdevBackend(cfg)

    print(f"Creating the virtual pointer: '{cfg.device_name}' "
          f"({cfg.virtual_width}x{cfg.virtual_height} virtual canvas)...")
    try:
        backend.create()
    except InputBackendUnavailable as e:
        print(f"\n[FAILED] {e}\n")
        print("Install the udev rule described in README.md, then try again.")
        sys.exit(1)

    print("[OK] Device created.")
    wait("Waiting 1 second for the compositor to pick up the device...")
    time.sleep(1.0)

    w, h = cfg.virtual_width, cfg.virtual_height
    corners = [
        ("TOP LEFT", 5, 5),
        ("TOP RIGHT", w - 5, 5),
        ("BOTTOM RIGHT", w - 5, h - 5),
        ("BOTTOM LEFT", 5, h - 5),
        ("CENTER", w // 2, h // 2),
    ]

    for label, x, y in corners:
        backend.move_abs(x, y)
        wait(f"The cursor should be at {label}. Is it?")

    wait("Next: one CLICK at the center (make sure nothing important is there).")
    cx, cy = w // 2, h // 2
    backend.click(cx, cy)
    wait("Did the click happen (did whatever is there react)?")

    wait("Next: a short DRAG (left button held, 200 px to the right).")
    backend.move_abs(cx, cy)
    backend.button_down("left")
    time.sleep(0.2)
    for i in range(1, 21):
        backend.move_abs(cx + i * 10, cy)
        time.sleep(0.02)
    backend.button_up("left")
    wait("Did the drag (press, move, release) work as expected?")

    print("\nCleaning up...")
    backend.close()
    print("[OK] Device closed, all buttons released.")
    print("\nIf every step looked right, the virtual pointer works on this system.")


if __name__ == "__main__":
    main()
