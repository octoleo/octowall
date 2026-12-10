#!/usr/bin/env bash
# Exercise the installed package in a disposable desktop settings/session bus.
set -euo pipefail

box=$(mktemp -d)
trap 'rm -rf -- "$box"' EXIT
export HOME="$box/home" XDG_RUNTIME_DIR="$box/run"
export XDG_CONFIG_HOME="$HOME/.config" XDG_CACHE_HOME="$HOME/.cache" XDG_DATA_HOME="$HOME/.local/share"
export GSETTINGS_BACKEND=dconf
unset DBUS_SESSION_BUS_ADDRESS DCONF_PROFILE OCTOWALL_CONFIG_FILE OCTOWALL_CACHE_FILE
install -d -m700 "$HOME" "$XDG_RUNTIME_DIR"
PATH="/usr/bin:/bin"
export PATH
[[ $(command -v octowall) == /usr/bin/octowall ]]
[[ $(octowall --version) == "octowall $(dpkg-query -W -f='${Version}' octowall)" ]]
# Ubuntu's minimal container image can exclude man pages via dpkg.cfg.d/excludes.
# The CI suite installs the release with the documentation enabled.
man -w octowall >/dev/null
MANWIDTH=80 man -P cat octowall > "$box/manual"
grep -qi octowall "$box/manual"

# Exercise the installed completion in the same way Bash dispatches a completion request.
bash --noprofile --norc -ec '
    source /usr/share/bash-completion/completions/octowall
    complete -p octowall >/dev/null
    COMP_WORDS=(octowall queue rev)
    COMP_CWORD=2
    _octowall
    [[ "${COMPREPLY[*]}" == review ]]
'

dbus-run-session -- bash -euo pipefail <<'SESSION'
wallpapers="$HOME/My wallpapers"
cfg="$HOME/Configs/session profile.json"
octowall --config "$cfg" configure --folder "$wallpapers" --minutes 1
# Use an actual PNG. Its contents should never be modified.
printf '%s' 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC' |
    base64 --decode > "$wallpapers/first.png"
octowall --config "$cfg" once
applied_uri() { gsettings get org.gnome.desktop.background "$1"; }
expected_uri() { python3 -c 'import pathlib,sys; print(repr(pathlib.Path(sys.argv[1]).as_uri()))' "$1"; }
[[ $(applied_uri picture-uri) == "$(expected_uri "$wallpapers/first.png")" ]]
[[ $(applied_uri picture-uri-dark) == "$(expected_uri "$wallpapers/first.png")" ]]
cp "$wallpapers/first.png" "$wallpapers/new arrival.png"
octowall once --config "$cfg"
[[ $(applied_uri picture-uri) == "$(expected_uri "$wallpapers/new arrival.png")" ]]
[[ $(applied_uri picture-uri-dark) == "$(expected_uri "$wallpapers/new arrival.png")" ]]
cmp "$wallpapers/first.png" "$wallpapers/new arrival.png"
SESSION
