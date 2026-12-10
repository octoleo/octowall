#!/usr/bin/env bash
# Exercise the installed unit on a systemd-booted test VM using its own UID,
# D-Bus and dconf database. Never touch the runner's desktop or profile.
set -euo pipefail
(( EUID == 0 )) || { echo 'Run this integration test as root on a disposable VM.' >&2; exit 1; }
user="octowall-test-${BASHPID}"
useradd --create-home --shell /bin/bash "$user"
uid=$(id -u "$user")
home=$(getent passwd "$user" | cut -d: -f6)
runtime=/run/user/$uid
user_run() {
    (cd "$home" && runuser -u "$user" -- env -i HOME="$home" USER="$user" LOGNAME="$user" \
        PATH=/usr/bin:/bin LANG=C.UTF-8 XDG_RUNTIME_DIR="$runtime" \
        XDG_CONFIG_HOME="$home/.config" XDG_CACHE_HOME="$home/.cache" XDG_DATA_HOME="$home/.local/share" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=$runtime/bus" "$@")
}
cleanup() {
    rc=$?
    if (( rc != 0 )); then
        journalctl "_UID=$uid" --no-pager -n 60 >&2 || true
    fi
    loginctl disable-linger "$user" || true
    loginctl terminate-user "$user" || true
    systemctl stop "user@$uid.service" || true
    userdel --remove "$user" || true
    exit "$rc"
}
trap cleanup EXIT
loginctl enable-linger "$user"
systemctl start "user@$uid.service"
user_run systemctl --user start dbus.socket
# Hosted runners export the runner account's XDG paths through /etc/environment.
# Sync this test user's login environment to both D-Bus and systemd activation.
user_run dbus-update-activation-environment --systemd HOME PATH XDG_RUNTIME_DIR XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME DBUS_SESSION_BUS_ADDRESS
unit=octowall.service
schema=org.gnome.desktop.background

check_wallpaper() {
    local expected="'file://$1'" light dark
    for ((i=0; i<40; i++)); do
        light=$(user_run gsettings get "$schema" picture-uri)
        dark=$(user_run gsettings get "$schema" picture-uri-dark)
        [[ $light == "$expected" && $dark == "$expected" ]] && return 0
        sleep .25
    done
    printf 'Expected %s in both GNOME settings. Got %s and %s.\n' "$expected" "$light" "$dark" >&2
    return 1
}
[[ $(user_run systemctl --user show "$unit" -p FragmentPath --value) == */systemd/user/octowall.service ]]
if user_run systemctl --user is-enabled --quiet "$unit"; then echo "Unexpected global enablement" >&2; exit 1; fi
for profile in one two; do
    dir=$home/$profile
    file=$home/"$profile profile.json"
    image=$dir/$profile.png
    user_run octowall configure --config "$file" --folder "$dir" --minutes 15
    # Valid 1x1 PNG.
    printf '%s' iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC | base64 -d > "$image"
    chown "$user":"$(id -gn "$user")" "$image"
    if [[ $profile == one ]]; then
        user_run octowall --config "$file" start
    else
        user_run octowall --config "$file" restart
    fi
    user_run systemctl --user is-enabled --quiet "$unit"
    user_run systemctl --user is-active --quiet "$unit"
    check_wallpaper "$image"
    [[ $(user_run octowall config | jq -r '.folder') == "$dir" ]]

    # Starting an already active profile must leave the process and its queue alone.
    pid=$(user_run systemctl --user show "$unit" -p MainPID --value)
    (( pid > 0 ))
    digest=$(printf %s "$file" | sha256sum | cut -d' ' -f1)
    cache="$home/.cache/octowall/profiles/$digest.json"
    for ((i=0; i<40; i++)); do
        [[ -f $cache ]] && jq -e --arg f "$image" '.last_image == $f' "$cache" >/dev/null && break
        sleep .25
    done
    jq -e --arg f "$image" '.last_image == $f' "$cache" >/dev/null
    before=$(sha256sum "$cache")
    user_run octowall --config "$file" start
    [[ $(user_run systemctl --user show "$unit" -p MainPID --value) == "$pid" ]]
    [[ $(sha256sum "$cache") == "$before" ]]
done

# Explicitly selecting a different active profile still switches the running service.
user_run octowall --config "$home/one profile.json" start
check_wallpaper "$home/one/one.png"
user_run octowall stop
if user_run systemctl --user is-active --quiet "$unit"; then
    echo "Service remained active after stop" >&2
    exit 1
fi
user_run systemctl --user is-enabled --quiet "$unit"
