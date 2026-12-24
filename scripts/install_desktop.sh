#!/usr/bin/env bash
#
# Installs the MouseKontrol menu entry and icon (no sudo, current user only).
#
#   scripts/install_desktop.sh            install
#   scripts/install_desktop.sh --remove   remove
#
# Installs:
#   ~/.local/share/applications/mousekontrol.desktop       application menu entry
#   ~/.local/share/icons/hicolor/scalable/apps/mousekontrol.svg   icon
#   <Desktop>/mousekontrol.desktop                        desktop shortcut (if there is a desktop folder)
#
# Exec is an absolute path into this repository's .venv; run the script again after moving it.

set -euo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd) \
	|| { echo "Cannot resolve the repository directory" >&2; exit 1; }
readonly ROOT
readonly APPS_DIR=${XDG_DATA_HOME:-$HOME/.local/share}/applications
readonly ICON_DIR=${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps
readonly ENTRY=mousekontrol.desktop

desktop_dir() {
	local d=""
	command -v xdg-user-dir >/dev/null 2>&1 && d=$(xdg-user-dir DESKTOP 2>/dev/null || true)
	[[ -n $d && $d != "$HOME" ]] || d=$HOME/Desktop
	printf '%s' "$d"
}
DESKTOP=$(desktop_dir)
readonly DESKTOP

refresh_caches() {
	command -v update-desktop-database >/dev/null 2>&1 \
		&& update-desktop-database -q "$APPS_DIR" 2>/dev/null || true
	command -v gtk-update-icon-cache >/dev/null 2>&1 \
		&& gtk-update-icon-cache -q -t "${ICON_DIR%/scalable/apps}" 2>/dev/null || true
}

if [[ ${1-} == --remove ]]; then
	rm -f "$APPS_DIR/$ENTRY" "$ICON_DIR/mousekontrol.svg" "$DESKTOP/$ENTRY"
	refresh_caches
	echo "MouseKontrol menu entry and icon removed."
	exit 0
fi
[[ -z ${1-} ]] || { echo "Usage: $0 [--remove]" >&2; exit 1; }

# install.sh sets MOUSEKONTROL_GUI to the program it installed elsewhere.
readonly EXEC_BIN=${MOUSEKONTROL_GUI:-$ROOT/.venv/bin/mousekontrol-gui}
[[ -x $EXEC_BIN ]] || {
	echo "ERROR: $EXEC_BIN not found. First run:  python3 -m venv .venv && .venv/bin/pip install -e ." >&2
	exit 1
}
for f in desktop/mousekontrol.desktop.in src/mousekontrol/data/mousekontrol.svg; do
	[[ -f $ROOT/$f ]] || { echo "ERROR: missing source file: $f" >&2; exit 1; }
done

# These characters are special to sed ('|' is its delimiter below) or inside a quoted Exec.
for v in "$EXEC_BIN" "$ICON_DIR/mousekontrol.svg"; do
	[[ $v != *['|&\"%$`']* ]] || { echo "ERROR: unsupported character in path: $v" >&2; exit 1; }
done

install -Dm644 "$ROOT/src/mousekontrol/data/mousekontrol.svg" "$ICON_DIR/mousekontrol.svg"

mkdir -p "$APPS_DIR"
sed -e "s|@EXEC@|$EXEC_BIN|" -e "s|@ICON@|$ICON_DIR/mousekontrol.svg|" \
	"$ROOT/desktop/mousekontrol.desktop.in" >"$APPS_DIR/$ENTRY"
chmod 755 "$APPS_DIR/$ENTRY"
echo "Menu entry: $APPS_DIR/$ENTRY"
echo "Icon:       $ICON_DIR/mousekontrol.svg"

if [[ -d $DESKTOP ]]; then
	install -m755 "$APPS_DIR/$ENTRY" "$DESKTOP/$ENTRY"
	# GNOME does not run a .desktop file on the desktop until it is marked trusted.
	command -v gio >/dev/null 2>&1 \
		&& gio set "$DESKTOP/$ENTRY" metadata::trusted true 2>/dev/null || true
	echo "Desktop:    $DESKTOP/$ENTRY"
else
	echo "NOTE: no desktop folder ($DESKTOP); only the menu entry was installed."
fi
refresh_caches
