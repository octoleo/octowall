#!/usr/bin/env bash
# Retire the two files installed by the original, per-user installer.
set -euo pipefail

if [[ ${1-} != uninstall || $# != 1 ]]; then
    cat <<'HELP'
OctoWall is now distributed through the OctoLeo APT repository.
Install with 'sudo apt install octowall', then run 'octowall --help'.
Remove the packaged application with 'sudo apt remove octowall'.
To retire an earlier personal installation, run './octowall.sh uninstall'
as its owner. Your configuration, queue and wallpapers are kept.
HELP
    [[ $# == 0 || ${1-} == --help || ${1-} == -h ]]
    exit
fi

if (( EUID == 0 )); then
    echo "Run this as the desktop user who installed OctoWall, without sudo." >&2
    exit 1
fi

binary=$HOME/.local/bin/octowall
unit=$HOME/.config/systemd/user/octowall.service

# Fingerprints of the files created by the original octowall.sh install.
# Check both before changing anything. Leave locally edited files for review.
check_original() {
    local path=$1 expected=$2 actual
    [[ -e $path || -L $path ]] || return 0
    if [[ -f $path && ! -L $path ]]; then
        actual=$(sha256sum < "$path")
        [[ ${actual%% *} == "$expected" ]] && return 0
    fi
    printf 'Leaving %s unchanged. Inspect and move this custom file before migrating.\n' "$path" >&2
    return 1
}
check_original "$binary" e762f683ca3a48dcba0412c3fbce184bf3b662684b886a9edcba3c0a085f21ca
check_original "$unit" 245d179f7a80f751b95ddc69c80fcb466a005a8318547bf2eb333e983e4fd9a7

if [[ -f $unit ]]; then
    systemctl --user disable --now octowall.service
    rm -- "$unit"
    systemctl --user daemon-reload
fi
rm -f -- "$binary"
printf '%s\n' 'Legacy installation retired. Settings, queue and images were kept.' \
    "Run 'hash -r' in your shell, then 'octowall start' to enable the packaged service."
