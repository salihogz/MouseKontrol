#!/usr/bin/env bash
#
# Installs MouseKontrol as a systemd user service (no sudo).
#
#   scripts/install_service.sh            install (does not start it)
#   scripts/install_service.sh --remove   stop and remove
#
# The unit points at this repository's .venv; run the script again after moving the repository.

set -euo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
readonly ROOT
readonly UNIT_DIR=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
readonly UNIT=$UNIT_DIR/mousekontrol.service
readonly BIN=$ROOT/.venv/bin/mousekontrol

if [[ ${1-} == --remove ]]; then
	systemctl --user disable --now mousekontrol 2>/dev/null || true
	rm -f "$UNIT"
	systemctl --user daemon-reload
	echo "MouseKontrol service removed."
	exit 0
fi
[[ -z ${1-} ]] || { echo "Usage: $0 [--remove]" >&2; exit 1; }
[[ -x $BIN ]] || {
	echo "ERROR: $BIN not found. First run:  python3 -m venv .venv && .venv/bin/pip install -e ." >&2
	exit 1
}
# These characters are special to sed or inside a quoted ExecStart.
[[ $BIN != *['|&\"%$']* ]] || { echo "ERROR: unsupported character in path: $BIN" >&2; exit 1; }

mkdir -p "$UNIT_DIR"
rm -f "$UNIT"    # may be a symlink from an older setup; never write through it
sed -e "s|@EXEC@|$BIN|" "$ROOT/systemd/mousekontrol.service.in" >"$UNIT"
systemctl --user daemon-reload
echo "Installed: $UNIT"
echo "Start now and at every login:  systemctl --user enable --now mousekontrol"
