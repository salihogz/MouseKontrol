#!/usr/bin/env bash
#
# Installs MouseKontrol on Linux for the current user.
#
#   ./install.sh            install or update
#   ./install.sh --remove   remove (your settings are kept)
#   ./install.sh --yes      do not ask before the steps that need sudo
#
# Run from a copy of the repository it installs that copy; on its own it downloads the release
# named in VERSION. Everything goes to ~/.local/share/mousekontrol, except one udev rule (sudo),
# which lets the logged-in user create the virtual mouse.
#
# The program is built in a new folder and only takes the place of the old one once it passes its
# self-test, so a failed update leaves the working version alone.

set -euo pipefail

main() {
	readonly VERSION=0.1.0
	readonly REPO=https://github.com/salihogz/MouseKontrol
	readonly BASE=${XDG_DATA_HOME:-$HOME/.local/share}/mousekontrol
	readonly DATA=${XDG_DATA_HOME:-$HOME/.local/share}
	readonly RULE=/etc/udev/rules.d/60-mousekontrol-uinput.rules
	ASSUME_YES=no
	local action=install arg
	for arg in "$@"; do
		case $arg in
			--remove) action=remove ;;
			--yes) ASSUME_YES=yes ;;
			-h | --help) usage; return 0 ;;
			*) usage >&2; return 1 ;;
		esac
	done
	case ${LANGUAGE:-${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}} in tr*) TURKISH=yes ;; *) TURKISH=no ;; esac

	[[ $(uname -s) == Linux ]] || die "This installer is for Linux." "Bu kurulum Linux içindir."
	[[ $EUID -ne 0 ]] || die "Run it as your normal user, not as root (it asks for sudo when needed)." \
		"root olarak değil, normal kullanıcınızla çalıştırın (gerekince sudo sorar)."
	if [[ $action == remove ]]; then remove_all; else install_all; fi
}

usage() {
	echo "Usage: install.sh [--yes] [--remove]"
	echo "  --yes      do not ask before the steps that need sudo"
	echo "  --remove   remove MouseKontrol (your settings are kept)"
}

# say/die/ask: English text, Turkish text
text() { if [[ $TURKISH == yes ]]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }
say() { printf '%s\n' "$(text "$1" "$2")"; }
die() {
	printf '%s: %s\n' "$(text ERROR HATA)" "$(text "$1" "$2")" >&2
	exit 1
}
ask() {
	[[ $ASSUME_YES == no ]] || return 0
	# stdin may be the script itself (curl ... | bash), so the answer comes from the terminal.
	{ exec 3</dev/tty; } 2>/dev/null || return 1
	local answer
	printf '%s %s ' "$(text "$1" "$2")" "$(text '[Y/n]' '[E/h]')"
	read -r answer <&3 || answer=n
	exec 3<&-
	case $answer in '' | [YyEe]*) return 0 ;; *) return 1 ;; esac
}

find_python() {
	local candidate
	for candidate in python3 python3.14 python3.13 python3.12; do
		if command -v "$candidate" >/dev/null 2>&1 \
			&& "$candidate" -c 'import sys; sys.exit(not (3, 12) <= sys.version_info[:2] <= (3, 14))' 2>/dev/null; then
			command -v "$candidate"
			return 0
		fi
	done
	return 1
}

has_library() { "$PYTHON" -c 'import ctypes, sys; ctypes.CDLL(sys.argv[1])' "$1" 2>/dev/null; }

# Prints the kinds of system packages that are missing.
missing_parts() {
	"$PYTHON" -c 'import ensurepip, venv' 2>/dev/null || echo venv
	local lib
	for lib in libGLESv2.so.2 libEGL.so.1 libGL.so.1; do has_library "$lib" || { echo gl; break; }; done
	has_library libxkbcommon.so.0 && has_library libfontconfig.so.1 && has_library libdbus-1.so.3 \
		&& has_library libglib-2.0.so.0 || echo qt
	has_library libxcb-cursor.so.0 && has_library libxkbcommon-x11.so.0 || echo xcb
	if [[ $(uname -m) != x86_64 ]]; then
		command -v gcc >/dev/null 2>&1 && [[ -e /usr/include/linux/input.h ]] || echo compiler
	fi
	command -v v4l2-ctl >/dev/null 2>&1 || echo v4l
}

# packages_for <manager> <part>...
packages_for() {
	local manager=$1 part
	shift
	for part in "$@"; do
		case $manager:$part in
			apt-get:venv) echo "${PYTHON##*/}-venv" ;;
			apt-get:gl) echo libgles2 libegl1 libgl1 ;;
			apt-get:qt) echo libxkbcommon0 libfontconfig1 libdbus-1-3 libglib2.0-0 ;;
			apt-get:xcb) echo libxcb-cursor0 libxkbcommon-x11-0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 \
				libxcb-randr0 libxcb-render-util0 libxcb-shape0 libxcb-xinerama0 ;;
			apt-get:compiler) echo gcc "${PYTHON##*/}-dev" ;;
			apt-get:v4l) echo v4l-utils ;;
			dnf:venv) echo python3-pip ;;
			dnf:gl) echo libglvnd-gles libglvnd-egl libglvnd-glx ;;
			dnf:qt) echo libxkbcommon fontconfig dbus-libs glib2 ;;
			dnf:xcb) echo xcb-util-cursor libxkbcommon-x11 xcb-util-wm xcb-util-image xcb-util-keysyms \
				xcb-util-renderutil ;;
			dnf:compiler) echo gcc "${PYTHON##*/}-devel" ;;
			dnf:v4l) echo v4l-utils ;;
			pacman:venv) echo python ;;
			pacman:gl) echo libglvnd ;;
			pacman:qt) echo libxkbcommon fontconfig dbus glib2 ;;
			pacman:xcb) echo xcb-util-cursor libxkbcommon-x11 xcb-util-wm xcb-util-image xcb-util-keysyms \
				xcb-util-renderutil ;;
			pacman:compiler) echo gcc ;;
			pacman:v4l) echo v4l-utils ;;
		esac
	done
}

install_system_packages() {
	local parts manager='' candidate
	mapfile -t parts < <(missing_parts)
	[[ ${#parts[@]} -gt 0 ]] || return 0
	for candidate in apt-get dnf pacman; do
		if command -v "$candidate" >/dev/null 2>&1; then
			manager=$candidate
			break
		fi
	done
	if [[ -n $manager ]] && command -v sudo >/dev/null 2>&1; then
		local -a packages command
		mapfile -t packages < <(packages_for "$manager" "${parts[@]}" | tr ' ' '\n')
		case $manager in
			apt-get) command=(sudo apt-get install -y "${packages[@]}") ;;
			dnf) command=(sudo dnf install -y "${packages[@]}") ;;
			pacman) command=(sudo pacman -S --needed --noconfirm "${packages[@]}") ;;
		esac
		say "Some system packages are missing. This command installs them:" \
			"Bazı sistem paketleri eksik. Bu komut onları kurar:"
		printf '    %s\n' "${command[*]}"
		if ask "Run it now?" "Şimdi çalıştırılsın mı?"; then
			[[ $manager != apt-get ]] || sudo apt-get update </dev/null || true
			"${command[@]}" </dev/null \
				|| say "That did not work; trying to go on." "Bu olmadı; devam etmeyi deniyorum."
		fi
	fi
	mapfile -t parts < <(missing_parts)
	for candidate in "${parts[@]}"; do
		case $candidate in
			venv) die "Python's venv module is missing." "Python'un venv modülü eksik." ;;
			gl) die "libGLESv2.so.2, libEGL.so.1 or libGL.so.1 is missing; install your distribution's package for it." \
				"libGLESv2.so.2, libEGL.so.1 ya da libGL.so.1 eksik; dağıtımınızın bunu içeren paketini kurun." ;;
			compiler) die "gcc and the Linux headers are needed on this processor type." \
				"Bu işlemci türünde gcc ve Linux başlık dosyaları gerekiyor." ;;
			v4l) say "Note: without v4l-utils the camera may drop to 15 FPS in dim light." \
				"Not: v4l-utils olmadan kamera loş ışıkta 15 FPS'e düşebilir." ;;
		esac
	done
}

get_source() {
	local here=''
	[[ -z ${BASH_SOURCE[0]-} ]] || here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
	if [[ -n $here && -f $here/install.sh && -f $here/src/mousekontrol/__init__.py ]]; then
		SOURCE=$here
		return 0
	fi
	command -v curl >/dev/null 2>&1 || die "curl is needed." "curl gerekli."
	say "Downloading MouseKontrol $VERSION ..." "MouseKontrol $VERSION indiriliyor ..."
	SOURCE=$WORK/source
	mkdir "$SOURCE"
	curl -fsSL --retry 3 -o "$WORK/source.tar.gz" "${MOUSEKONTROL_URL:-$REPO/archive/refs/tags/v$VERSION.tar.gz}" \
		|| die "The download failed. Check your internet connection." \
			"İndirilemedi. İnternet bağlantınızı kontrol edin."
	tar -xzf "$WORK/source.tar.gz" -C "$SOURCE" --strip-components=1
	[[ -f $SOURCE/packaging/requirements.txt ]] || die "The download is not MouseKontrol." "İnen dosya MouseKontrol değil."
}

cleanup() {
	[[ -z ${WORK-} ]] || rm -rf -- "$WORK"
	[[ -z ${NEW-} ]] || rm -rf -- "$NEW"
}

install_all() {
	case $(uname -m) in x86_64 | aarch64) ;; *)
		die "Only 64-bit x86 and ARM computers are supported." "Yalnız 64 bit x86 ve ARM bilgisayarlar desteklenir." ;;
	esac
	if ! find_python >/dev/null && command -v dnf >/dev/null 2>&1 && command -v sudo >/dev/null 2>&1; then
		# Fedora moves to a new Python early, but keeps the previous ones next to it.
		say "This system's Python is not supported yet. This command adds Python 3.14 next to it:" \
			"Bu sistemin Python sürümü henüz desteklenmiyor. Bu komut yanına Python 3.14 ekler:"
		printf '    %s\n' "sudo dnf install -y python3.14"
		if ask "Run it now?" "Şimdi çalıştırılsın mı?"; then sudo dnf install -y python3.14 </dev/null || true; fi
	fi
	PYTHON=$(find_python) || die "Python 3.12, 3.13 or 3.14 is needed. Install it with your package manager, then run this again." \
		"Python 3.12, 3.13 ya da 3.14 gerekli. Paket yöneticinizle kurup bunu yeniden çalıştırın."
	readonly PYTHON
	trap cleanup EXIT
	WORK=$(mktemp -d)
	install_system_packages
	get_source

	mkdir -p "$BASE"
	NEW=$(mktemp -d "$BASE/app-XXXXXXXX")
	chmod 755 "$NEW"
	say "Installing (about 400 MB is downloaded the first time) ..." \
		"Kuruluyor (ilk seferde yaklaşık 400 MB iner) ..."
	"$PYTHON" -m venv "$NEW"
	"$NEW/bin/python" -m pip install --disable-pip-version-check --retries 10 --timeout 60 --no-deps \
		-r "$SOURCE/packaging/requirements.txt" </dev/null
	# Built from a copy: setuptools writes build/ and *.egg-info next to the source.
	mkdir "$WORK/build"
	cp -R "$SOURCE/src" "$SOURCE/pyproject.toml" "$SOURCE/README.md" "$SOURCE/LICENSE" "$WORK/build/"
	rm -rf "$WORK"/build/src/*.egg-info
	"$NEW/bin/python" -m pip install --disable-pip-version-check --no-deps "$WORK/build" </dev/null

	say "Testing the installation ..." "Kurulum sınanıyor ..."
	QT_QPA_PLATFORM=offscreen "$NEW/bin/mousekontrol-gui" --self-test "$WORK/report.txt" >"$WORK/log.txt" 2>&1 || {
		tail -n 30 "$WORK/log.txt" >&2
		die "The program does not start on this system (details above). Nothing was changed." \
			"Program bu sistemde çalışmıyor (ayrıntı yukarıda). Hiçbir şey değiştirilmedi."
	}

	ln -s "${NEW##*/}" "$BASE/current.new"
	mv -T "$BASE/current.new" "$BASE/current"
	local kept=$NEW old
	NEW=''
	MOUSEKONTROL_GUI=$BASE/current/bin/mousekontrol-gui bash "$SOURCE/scripts/install_desktop.sh" >/dev/null
	for old in "$BASE"/app-????????; do
		[[ $old == "$kept" ]] || rm -rf -- "$old"
	done

	allow_mouse
	say "" ""
	say "MouseKontrol is installed. Open it from your application menu." \
		"MouseKontrol kuruldu. Uygulama menüsünden açabilirsiniz."
	say "If it was open during the update, close it and open it again." \
		"Güncelleme sırasında açıktıysa kapatıp yeniden açın."
}

# The one step outside the home folder.
allow_mouse() {
	if [[ -w /dev/uinput ]]; then return 0; fi
	local rule=$SOURCE/udev/60-mousekontrol-uinput.rules
	say "MouseKontrol needs permission to create a virtual mouse. With sudo, this adds the rule" \
		"MouseKontrol'ün sanal fare oluşturmak için izne ihtiyacı var. sudo ile şu kural eklenir:"
	printf '    %s\n' "$RULE"
	if command -v sudo >/dev/null 2>&1 && ask "Add it now?" "Şimdi eklensin mi?" \
		&& sudo install -Dm644 "$rule" "$RULE" </dev/null; then
		sudo modprobe uinput </dev/null 2>/dev/null || true
		sudo udevadm control --reload-rules </dev/null 2>/dev/null || true
		sudo udevadm trigger --settle /dev/uinput </dev/null 2>/dev/null || true
		[[ -w /dev/uinput ]] || say "Log out and back in (or restart) once before using MouseKontrol." \
			"MouseKontrol'ü kullanmadan önce bir kez oturumu kapatıp açın (ya da yeniden başlatın)."
	else
		say "Skipped. Until then MouseKontrol opens but cannot move the mouse; run this installer again to add it." \
			"Atlandı. Eklenene kadar MouseKontrol açılır ama fareyi oynatamaz; eklemek için bu kurulumu yeniden çalıştırın."
	fi
}

remove_all() {
	local desktop='' old entry
	rm -f -- "$BASE/current"
	for old in "$BASE"/app-????????; do
		[[ ! -d $old ]] || rm -rf -- "$old"
	done
	rmdir -- "$BASE" 2>/dev/null || true
	command -v xdg-user-dir >/dev/null 2>&1 && desktop=$(xdg-user-dir DESKTOP 2>/dev/null || true)
	# Only entries that point to this installation: a developer's own entry stays.
	for entry in "$DATA/applications/mousekontrol.desktop" "${desktop:-$HOME/Desktop}/mousekontrol.desktop"; do
		if grep -qsF "Exec=\"$BASE/current/" "$entry"; then
			rm -f -- "$entry" "$DATA/icons/hicolor/scalable/apps/mousekontrol.svg"
		fi
	done
	if [[ -e $RULE ]]; then
		if command -v sudo >/dev/null 2>&1 \
			&& ask "Also remove the virtual mouse permission ($RULE, sudo)?" \
				"Sanal fare izni de kaldırılsın mı ($RULE, sudo)?"; then
			sudo rm -f -- "$RULE" </dev/null && { sudo udevadm control --reload-rules </dev/null 2>/dev/null || true; }
		fi
	fi
	say "MouseKontrol was removed. Your settings are still in ${XDG_CONFIG_HOME:-$HOME/.config}/mousekontrol." \
		"MouseKontrol kaldırıldı. Ayarlarınız ${XDG_CONFIG_HOME:-$HOME/.config}/mousekontrol içinde duruyor."
}

# Called last, so that a download cut off half way runs nothing.
main "$@"
