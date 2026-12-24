#!/usr/bin/env bash
# CI: runs install.sh in a bare container (as root in it, /repo = this repository) as a normal
# user with sudo: fresh install, download path, update, failed update, removal.
set -euo pipefail

if command -v apt-get >/dev/null; then
	apt-get update -qq && apt-get install -y -qq sudo python3 curl >/dev/null
elif command -v dnf >/dev/null; then
	dnf install -y -q sudo python3 curl tar gzip >/dev/null
else
	pacman -Syu --noconfirm --needed sudo python curl >/dev/null
fi
useradd -m tester
echo 'tester ALL=(ALL) NOPASSWD: ALL' >/etc/sudoers.d/tester
# Only the files of the repository, as in a release archive (/repo may hold a .venv).
mkdir -p /tmp/pack/MouseKontrol-x
cp -R /repo/{src,scripts,desktop,udev,packaging,install.sh,pyproject.toml,README.md,LICENSE} /tmp/pack/MouseKontrol-x/
tar -czf /tmp/release.tar.gz -C /tmp/pack MouseKontrol-x
chmod 644 /tmp/release.tar.gz

cat >/tmp/steps.sh <<'STEPS'
set -euo pipefail
base=$HOME/.local/share/mousekontrol
gui=$base/current/bin/mousekontrol-gui
entry=$HOME/.local/share/applications/mousekontrol.desktop
check() { "$@" || { echo "FAILED: $*" >&2; exit 1; }; }
export MOUSEKONTROL_URL=file:///tmp/release.tar.gz

echo "=== install, piped like curl | bash"
bash -s -- --yes </repo/install.sh
check grep -qxF "Exec=\"$gui\"" "$entry"
check test -f /etc/udev/rules.d/60-mousekontrol-uinput.rules
QT_QPA_PLATFORM=offscreen "$gui" --self-test
du -sh "$base"/app-* | cut -f1
first=$(readlink "$base/current")

echo "=== update from a copy of the repository"
cp -R /tmp/pack/MouseKontrol-x "$HOME/copy"
bash "$HOME/copy/install.sh" --yes >/dev/null
second=$(readlink "$base/current")
check test "$first" != "$second"
check test "$(ls -d "$base"/app-* | wc -l)" = 1

echo "=== a broken update changes nothing"
echo 'raise RuntimeError("broken")' >"$HOME/copy/src/mousekontrol/tracking.py"
if bash "$HOME/copy/install.sh" --yes >/dev/null 2>&1; then echo "FAILED: it was accepted" >&2; exit 1; fi
check test "$(readlink "$base/current")" = "$second"
check test "$(ls -d "$base"/app-* | wc -l)" = 1
QT_QPA_PLATFORM=offscreen "$gui" --self-test

echo "=== remove"
mkdir -p "$HOME/.config/mousekontrol" && touch "$HOME/.config/mousekontrol/config.yaml"
bash -s -- --remove --yes </repo/install.sh
check test ! -e "$base"
check test ! -e "$entry"
check test ! -e /etc/udev/rules.d/60-mousekontrol-uinput.rules
check test -e "$HOME/.config/mousekontrol/config.yaml"
echo "=== OK"
STEPS
chmod 755 /tmp/pack /tmp/steps.sh
sudo -iu tester bash /tmp/steps.sh
