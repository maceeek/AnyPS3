#!/usr/bin/env bash
# Per-user Linux installation. Safe to run again to update from main.
set -euo pipefail

# When piped from curl, do nothing until Bash has received the complete body.
main() {
repo=https://github.com/maceeek/AnyPS3.git
ref=main
python=python3
wheelhouse=
system_packages=ask
usage() {
    cat <<'EOF'
Usage: bash install.sh [--repo URL_OR_PATH] [--ref BRANCH_OR_TAG] [--python PYTHON]
                       [--wheelhouse DIRECTORY] [--yes | --no-system-packages]

Installs AnyPS3 and its GUI for the current Linux user; rerun to update.
Missing system packages (Git, Python with venv, GCC, SDL2, Vulkan and glslang
development files) are installed with sudo on Arch, Debian/Ubuntu, Fedora and
openSUSE based systems. The exact command is shown and confirmed first.
--yes installs them without asking; --no-system-packages never does.
Everything else runs without sudo. Development checkouts are not modified.
App:     ${XDG_DATA_HOME:-~/.local/share}/anyps3-app
Library: ${XDG_DATA_HOME:-~/.local/share}/anyps3-library
Commands: ~/.local/bin/anyps3{,-gui,-manager}
--wheelhouse uses only predownloaded wheels (including setuptools), without PyPI.
EOF
}
die() { printf 'AnyPS3 installer: %s\n' "$*" >&2; exit 1; }
while (($#)); do
    case "$1" in
        --repo|--ref|--python|--wheelhouse)
            (($# >= 2)) && [[ -n "$2" ]] || die "Missing value for $1"
            case "$1" in
                --repo) repo=$2 ;; --ref) ref=$2 ;; --python) python=$2 ;;
                --wheelhouse) wheelhouse=$2 ;;
            esac
            shift 2 ;;
        --yes) system_packages=yes; shift ;;
        --no-system-packages) system_packages=no; shift ;;
        -h|--help) usage; exit 0 ;;
        *) die "Unknown option: $1 (see --help)" ;;
    esac
done
[[ $(uname -s) == Linux && $(uname -m) == x86_64 ]] || die 'Linux x86-64 is required.'
((EUID != 0)) || die 'Run this installer as your normal user, without sudo.'
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV LD_PRELOAD LD_LIBRARY_PATH
unset QT_PLUGIN_PATH QT_QPA_PLATFORM_PLUGIN_PATH QML2_IMPORT_PATH
# Each requirement is tested by using it, not by asking for a package name.
python_works() {
    "$python" -I -c 'import sys, venv, ensurepip; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null
}
library_present() {
    local libraries
    libraries=$(PATH="$PATH:/usr/sbin:/sbin" ldconfig -p 2>/dev/null) || return 1
    [[ "$libraries" == *[[:space:]]"$1"[.0-9]*' (libc6,x86-64'* ]]
}
# What PySide6 expects from the system. A desktop usually has all of it except xcb-cursor.
qt_libraries_present() {
    local name
    for name in GL EGL xkbcommon-x11 gthread-2.0 fontconfig dbus-1 xcb-cursor xcb-icccm xcb-keysyms xcb-xkb xcb-shape; do
        library_present "lib$name.so" || return 1
    done
}
# The headers, the calls and the libraries of a game build (anyps3/native_build.py --vulkan).
# A static glslang needs SPIRV-Tools as well.
graphics_build_works() { graphics_links || graphics_links -lSPIRV-Tools-opt -lSPIRV-Tools; }
graphics_links() {
    c++ -std=c++17 -x c++ - -x none -o /dev/null \
        -lvulkan -lglslang -lSPIRV -lglslang-default-resource-limits "$@" >/dev/null 2>&1 <<'CPP'
#include <vulkan/vulkan.h>
#include <glslang/Include/glslang_c_interface.h>
#include <glslang/Public/resource_limits_c.h>
#include <glslang/build_info.h>
int main() {
    VkInstance instance;
    VkInstanceCreateInfo info{};
    glslang_program_t* program = glslang_program_create();
    glslang_program_SPIRV_generate(program, GLSLANG_STAGE_VERTEX);
    return glslang_initialize_process() && glslang_default_resource() && !vkCreateInstance(&info, nullptr, &instance);
}
CPP
}
find_missing() {
    missing=()
    command -v git >/dev/null || missing+=(git)
    command -v flock >/dev/null || missing+=(flock)
    python_works || missing+=(python)
    command -v c++ >/dev/null || missing+=(compiler)
    graphics_build_works || missing+=(graphics)
    library_present libSDL2-2.0.so || missing+=(sdl2)
    qt_libraries_present || missing+=(qt)
}
# Distribution family, from os-release: a package manager's command alone proves nothing.
distribution() {
    local ID='' ID_LIKE='' name
    [[ -e /run/ostree-booted ]] && return   # an image-based system: packages belong in a container
    # shellcheck disable=SC1090
    . "${ANYPS3_INSTALLER_OS_RELEASE:-/etc/os-release}" 2>/dev/null || return 0
    for name in $ID $ID_LIKE; do
        case "$name" in
            arch|debian|fedora) echo "$name"; return ;;
            ubuntu) echo debian; return ;;
            suse|opensuse*) echo suse; return ;;
        esac
    done
}
packages_for() {
    case "$1:$2" in
        *:git) echo git ;;
        *:flock) echo util-linux ;;
        arch:python) echo python ;;            debian:python) echo python3 python3-venv ;;
        fedora:python|suse:python) echo python3 ;;
        arch:compiler) echo gcc ;;             debian:compiler) echo g++ libc6-dev ;;
        fedora:compiler|suse:compiler) echo gcc-c++ ;;
        arch:graphics) echo vulkan-headers vulkan-icd-loader glslang ;;
        debian:graphics) echo libvulkan-dev glslang-dev spirv-tools ;;
        fedora:graphics) echo vulkan-headers vulkan-loader-devel glslang-devel spirv-tools-devel ;;
        suse:graphics) echo vulkan-devel glslang-devel ;;
        arch:sdl2) echo sdl2-compat ;;         debian:sdl2) echo libsdl2-2.0-0 ;;
        fedora:sdl2) echo SDL2 ;;              suse:sdl2) echo libSDL2-2_0-0 ;;
        arch:qt) echo libglvnd libxkbcommon-x11 glib2 fontconfig dbus xcb-util-cursor xcb-util-wm xcb-util-keysyms ;;
        debian:qt) echo libgl1 libegl1 libxkbcommon-x11-0 libglib2.0-0 libfontconfig1 libdbus-1-3 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-xkb1 libxcb-shape0 ;;
        fedora:qt) echo libglvnd-glx libglvnd-egl libxkbcommon-x11 glib2 fontconfig dbus-libs xcb-util-cursor xcb-util-wm xcb-util-keysyms ;;
        suse:qt) echo Mesa-libGL1 Mesa-libEGL1 libxkbcommon-x11-0 libgthread-2_0-0 fontconfig libdbus-1-3 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-xkb1 libxcb-shape0 ;;
    esac
}
install_missing() {
    local family item answer packages=() command=()
    family=$(distribution)
    printf 'Missing on this system: %s\n' "${missing[*]}"
    if [[ -z "$family" ]]; then
        printf 'Automatic installation does not know this distribution. Install these with its package manager.\n'
        return
    fi
    for item in "${missing[@]}"; do
        read -r -a answer <<<"$(packages_for "$family" "$item")"
        packages+=("${answer[@]}")
    done
    case "$family" in
        arch) command=(sudo pacman -S --needed --noconfirm "${packages[@]}") ;;
        debian) command=(sudo apt-get install -y "${packages[@]}") ;;
        fedora) command=(sudo dnf install -y "${packages[@]}") ;;
        suse) command=(sudo zypper --non-interactive install "${packages[@]}") ;;
    esac
    printf 'They can be installed with:\n  %s\n' "${command[*]}"
    if [[ $system_packages == no ]]; then return; fi
    if [[ $system_packages == ask ]]; then
        # Standard input is this script when it is piped from curl.
        if ! { exec 8<>/dev/tty; } 2>/dev/null; then
            printf 'There is no terminal to ask on. Run the command yourself, or use --yes.\n'
            return
        fi
        printf 'Run this command now? [y/N] ' >&8
        read -r -u 8 answer || answer=
        exec 8>&-
        if [[ ! "$answer" =~ ^[Yy]([Ee][Ss])?$ ]]; then return; fi
    fi
    if ! command -v sudo >/dev/null; then
        printf 'sudo is not available. Run the command above as root without it.\n'
        return
    fi
    if [[ $family == debian ]]; then sudo apt-get update </dev/null || true; fi
    "${command[@]}" </dev/null || printf 'The package manager reported an error (see above). Updating the system first often helps.\n'
}
find_missing
if ((${#missing[@]})); then
    install_missing
    hash -r
    find_missing
fi
for item in ${missing[@]+"${missing[@]}"}; do
    case "$item" in
        python) die 'Python 3.11+ with venv and ensurepip is required. If your system has a newer one under another name, use --python.' ;;
        git|flock) die "Missing $item; install it with your distribution's package manager." ;;
        *) printf 'Warning: %s is still missing. The app installs, but building or playing games will fail until it is there.\n' "$item" >&2 ;;
    esac
done
if ! compgen -G '/usr/share/vulkan/icd.d/*.json' >/dev/null && ! compgen -G '/etc/vulkan/icd.d/*.json' >/dev/null; then
    printf 'Warning: no Vulkan driver was found. Install the one for your graphics card; this script does not choose it for you.\n' >&2
fi
# PIP_TARGET/PIP_PREFIX and user configuration can otherwise redirect a venv
# installation into a development tree. Package sources must be explicit.
for variable in ${!PIP_@}; do unset "$variable"; done
export PIP_CONFIG_FILE=/dev/null
pip_options=()
if [[ -n "$wheelhouse" ]]; then
    [[ -d "$wheelhouse" ]] || die "Wheel directory not found: $wheelhouse"
    wheelhouse=$(cd "$wheelhouse" && pwd -P)
    pip_options=(--no-index --find-links "$wheelhouse")
fi

data_dir=${XDG_DATA_HOME:-$HOME/.local/share}
config_dir=${XDG_CONFIG_HOME:-$HOME/.config}/anyps3-app
app_dir=$data_dir/anyps3-app
library_dir=$data_dir/anyps3-library
bin_dir=$HOME/.local/bin
desktop_dir=$data_dir/applications
for path in "$data_dir" "$config_dir" "$bin_dir"; do
    [[ "$path" == /* && "$path" != *$'\n'* && "$path" != *$'\r'* ]] || die 'HOME and XDG paths must be absolute, single-line paths.'
done
# setuptools expands dollar variables while constructing an editable install.
[[ "$data_dir" != *'$'* ]] || die 'Python packaging cannot install under a path containing $. Set XDG_DATA_HOME to an absolute path without $.'
if [[ -e "$app_dir" && ! -f "$app_dir/.installer-owned" ]]; then
    die "Refusing to overwrite an unmanaged directory: $app_dir"
fi
mkdir -p "$app_dir/releases" "$bin_dir" "$desktop_dir"
touch "$app_dir/.installer-owned"
exec 9>"$app_dir/.install.lock"
flock -n 9 || die 'Another AnyPS3 installation is in progress.'
[[ ! -e "$app_dir/current" || -L "$app_dir/current" ]] || die 'The current installation pointer is not a symlink.'

# Never overwrite an unrelated command or desktop entry, including broken links.
check_link() {
    if [[ -e "$1" || -L "$1" ]]; then
        [[ -L "$1" && $(readlink -- "$1") == "$2" ]] || die "Unrelated file already exists: $1"
    fi
}
for name in anyps3 anyps3-manager anyps3-gui; do
    check_link "$bin_dir/$name" "$app_dir/current/launchers/$name"
done
check_link "$desktop_dir/anyps3.desktop" "$app_dir/current/anyps3.desktop"

release=$(mktemp -d "$app_dir/releases/release.XXXXXXXX")
cleanup() {
    status=$?
    if [[ $(readlink -- "$app_dir/current" 2>/dev/null || true) != "$release" ]]; then
        rm -rf -- "$release"
        rm -f -- "$app_dir/.current-$$"
        printf 'Installation did not activate; the previous version is unchanged.\n' >&2
    fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
if [[ -d "$repo" ]]; then repo=$(cd "$repo" && pwd -P); fi
printf 'Installing AnyPS3 from %s (%s)…\n' "$repo" "$ref"
# A new clone never shares a development checkout, Git objects, or its venv.
git clone --quiet --no-hardlinks --depth 1 --branch "$ref" -- "$repo" "$release/source"
git -C "$release/source" rev-parse HEAD >"$release/revision"
"$python" -I -m venv "$release/venv"
"$release/venv/bin/python" -I -m pip --isolated --disable-pip-version-check install \
    --no-cache-dir "${pip_options[@]}" --editable "$release/source[gui,self]"

# Editable only within this private snapshot: the manager locates profiles next
# to its source. Neither the installed packages nor profiles point at a dev tree.
QT_QPA_PLATFORM=offscreen SDL_AUDIODRIVER=dummy ANYPS3_AUDIO_SINK=null \
    "$release/venv/bin/python" -I - "$release/source" <<'PY'
import json
from pathlib import Path
import sys
import cryptography
from PySide6.QtWidgets import QApplication
import anyps3_gui.app
from anyps3_manager.storage import Library
source = Path(sys.argv[1]).resolve()
assert Library().source == source, 'Installed manager must use its private source snapshot'
profiles = list((source / 'profiles').glob('*.json'))
assert profiles, 'No game profiles in the installation'
for profile in profiles:
    json.loads(profile.read_text())
app = QApplication([])
print('Python, Qt and game profiles verified.')
PY

# Launch from a fixed snapshot even if an update changes current during startup.
# Isolate imports, Qt plugins, settings, library and tool lookup from development.
"$release/venv/bin/python" -I - "$release" "$library_dir" "$config_dir" <<'PY'
from pathlib import Path
import shlex
import sys
release, library, config = map(Path, sys.argv[1:])
launchers = release / 'launchers'
launchers.mkdir()
for name, module in [('anyps3', 'anyps3'), ('anyps3-manager', 'anyps3_manager'), ('anyps3-gui', 'anyps3_gui')]:
    args = ['--library', str(library)] if module != 'anyps3' else []
    command = shlex.join([str(release / 'venv/bin/python'), '-I', '-m', module, *args])
    script = ('#!/bin/bash\nset -euo pipefail\n'
              'unset PYTHONPATH PYTHONHOME VIRTUAL_ENV LD_PRELOAD LD_LIBRARY_PATH\n'
              'unset QT_PLUGIN_PATH QT_QPA_PLATFORM_PLUGIN_PATH QML2_IMPORT_PATH\n'
              f'export PATH={shlex.quote(str(release / "venv/bin") + ":/usr/local/bin:/usr/bin:/bin")}\n'
              f'export XDG_CONFIG_HOME={shlex.quote(str(config))}\n'
              f'cd -- {shlex.quote(str(release))}\n'
              f'exec {command} "$@"\n')
    path = launchers / name
    path.write_text(script)
    path.chmod(0o755)
# Desktop Exec quoting has two escaping layers, plus literal percent escaping.
# https://specifications.freedesktop.org/desktop-entry/latest/exec-variables.html
executable = str(release.parent.parent / 'current/launchers/anyps3-gui')
quoted = '"' + ''.join('\\' + c if c in '\\"`$' else c for c in executable) + '"'
quoted = quoted.replace('\\', '\\\\').replace('%', '%%')
(release / 'anyps3.desktop').write_text(
    '[Desktop Entry]\nType=Application\nName=AnyPS3\n'
    'Comment=PS3 game library and native build manager\n'
    f'Exec=/bin/bash {quoted}\nIcon=applications-games\nTerminal=false\n'
    'Categories=Game;\nStartupNotify=false\n')
PY
for name in anyps3 anyps3-manager anyps3-gui; do
    if [[ ! -L "$bin_dir/$name" ]]; then
        ln -s -- "$app_dir/current/launchers/$name" "$bin_dir/$name"
    fi
done
if [[ ! -L "$desktop_dir/anyps3.desktop" ]]; then
    ln -s -- "$app_dir/current/anyps3.desktop" "$desktop_dir/anyps3.desktop"
fi
ln -s -- "$release" "$app_dir/.current-$$"
mv -Tf -- "$app_dir/.current-$$" "$app_dir/current"
if command -v update-desktop-database >/dev/null; then
    update-desktop-database "$desktop_dir" || true
fi
printf '\nAnyPS3 installed (%s).\nLaunch AnyPS3 from your application menu, or run:\n  %q\n' \
    "$(cat "$release/revision")" "$bin_dir/anyps3-gui"
printf 'Library: %s\nRerun the same installer command to update, then reopen the GUI.\n' "$library_dir"
printf 'Previous app versions are retained so running jobs keep their source and environment.\n'
}
main "$@"
