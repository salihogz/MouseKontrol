# MouseKontrol

**English** | [Türkçe](README.tr.md)

Control the mouse with your hand through a webcam. MediaPipe tracks the hand. On Linux a virtual
pointer (`evdev`/`uinput`) moves the cursor, so it works on both X11 and Wayland; on Windows it
uses `SendInput`. Camera images are processed on your computer and are never saved or sent anywhere.

> **Status:** MouseKontrol is used and tested on Linux. **On Windows it has not been tried with a
> real camera and hand yet;** only the installation and the automated tests have passed there.

## Gestures

| Gesture | Action |
|---|---|
| Move your hand | Move the cursor |
| Pinch index finger and thumb | Left click; hold to drag |
| Pinch ring finger and thumb | Right click |
| Index and middle fingers together, ring and little fingers curled; move the hand up or down | Scroll |

## Requirements

- Linux or Windows 10/11, Python 3.12 or newer, a webcam
- Linux: write access to `/dev/uinput` (step 2 below)
- Linux, optional: `v4l-utils`, which lets MouseKontrol stop the camera from dropping its FPS in dim light

macOS is not supported.

## Install on Linux

1. Get the code and install it:

   ```bash
   git clone https://github.com/salihogz/MouseKontrol.git
   cd MouseKontrol
   python3 -m venv .venv
   .venv/bin/pip install -e .
   ```

2. Allow the virtual mouse (once):

   ```bash
   sudo cp udev/60-mousekontrol-uinput.rules /etc/udev/rules.d/
   sudo modprobe uinput
   sudo udevadm control --reload-rules
   sudo udevadm trigger /dev/uinput
   ```

   If `test -w /dev/uinput && echo OK` does not print `OK`, log out and back in.

3. Add it to your application menu (optional):

   ```bash
   scripts/install_desktop.sh      # --remove undoes it
   ```

## Install on Windows (untested with a real camera)

In PowerShell, inside the downloaded MouseKontrol folder:

```powershell
py -m venv .venv
.venv\Scripts\pip install -e .
.venv\Scripts\mousekontrol-gui
```

Windows ignores MouseKontrol over programs that run as administrator, unless MouseKontrol runs as
administrator too. The background service and `mousekontrolctl` are Linux-only.

## Use

Open MouseKontrol from the menu or run `.venv/bin/mousekontrol-gui`, then press **Activate**.

- **Status:** camera preview, and the Activate/Pause button
- **Gestures**, **Camera and cursor:** settings. Changes apply immediately; those marked `↻` need
  **Apply and restart**. **Save** keeps them for next time.
- **Diagnostics:** live measurements against their thresholds, useful for tuning a gesture

The window is available in English and Turkish; choose the language at the bottom left.

### Without the window (Linux)

```bash
scripts/install_service.sh                      # --remove undoes it
systemctl --user enable --now mousekontrol
.venv/bin/mousekontrolctl activate              # also: deactivate, toggle, status, shutdown
```

It starts paused unless **Start active** is on (**Camera and cursor** tab, or
`daemon.start_active` in the settings file). The window
and the service cannot run at the same time.

Settings file: `~/.config/mousekontrol/config.yaml`. Log: `~/.local/state/mousekontrol/`.
On Windows: `%APPDATA%\mousekontrol\config.yaml` and `%LOCALAPPDATA%\mousekontrol\`.

## Troubleshooting

- **No access to the virtual mouse device:** repeat step 2 of the Linux installation.
- **`libGLESv2.so.2` not found (Linux):** install it; on Debian and Ubuntu: `sudo apt install libgles2`.
- **FPS stays around 15:** install `v4l-utils` and use more light.
- **The camera keeps disconnecting:** often USB power saving. MouseKontrol reconnects by itself;
  to fix the cause, see [`docs/faz3_camera_autosuspend.md`](docs/faz3_camera_autosuspend.md) (Turkish).
- **A gesture is not recognized:** watch its values in **Diagnostics** and adjust the thresholds.

## Development

```bash
.venv/bin/python -m unittest discover -s tests/unit
```

- A new gesture is one module in `src/mousekontrol/gestures/`; it is found automatically.
- Interface texts are English in the code, with Turkish in `src/mousekontrol/i18n_tr.py`.
- Log messages must be ASCII: MediaPipe needs the C locale (it fails under `tr_TR.UTF-8`).

Design notes and test reports are in `docs/` (Turkish).

## License

[MIT](LICENSE).

`src/mousekontrol/data/hand_landmarker.task` is Google's MediaPipe Hand Landmarker model
([Apache License 2.0](src/mousekontrol/data/hand_landmarker.LICENSE)).
