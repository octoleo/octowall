#!/usr/bin/env bash
set -euo pipefail
umask 022

if (( $# != 3 )); then
    echo "Usage: $0 VERSION 24.04|26.04 OUTPUT_DIR" >&2
    exit 2
fi
version=$1
ubuntu=$2
output=$(realpath -m -- "$3")
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
case $ubuntu in
    24.04|26.04) ;;
    *) echo "Unsupported Ubuntu release: $ubuntu" >&2; exit 2 ;;
esac
# Only CI's local APT upgrade rehearsal may use a version below the first release.
if [[ $version != '0~vdm-baseline' ]]; then
    [[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ &&
       $version == "$(sed -nE 's/^VERSION = "([0-9]+\.[0-9]+\.[0-9]+)"$/\1/p' src/octowall.py)" ]] || {
        echo 'Expected the semantic version declared in src/octowall.py.' >&2
        exit 2
    }
fi

if [[ -z ${SOURCE_DATE_EPOCH:-} ]]; then
    SOURCE_DATE_EPOCH=$(git log -1 --format=%ct 2>/dev/null || stat -c %Y src/octowall.py)
fi
export SOURCE_DATE_EPOCH
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
chmod 0755 "$stage"
make -s install PREFIX=/usr DESTDIR="$stage"
# Use the interpreter supplied by APT, even in a user shell with an active venv.
sed -i '1c\#!/usr/bin/python3' "$stage/usr/bin/octowall"
install -d "$stage/DEBIAN"
sed "s/@VERSION@/$version/g" packaging/debian/control.in > "$stage/DEBIAN/control"
for script in postinst prerm postrm; do
    install -m 0755 "packaging/debian/$script" "$stage/DEBIAN/$script"
done
(
    cd -- "$stage"
    find usr -type f -print0 | LC_ALL=C sort -z | xargs -0 md5sum > DEBIAN/md5sums
)
# Clamp file mtimes for reproducible packages even when rebuilt from a fresh checkout.
find "$stage" -print0 | xargs -0 touch -h -d "@$SOURCE_DATE_EPOCH"
mkdir -p -- "$output"
name="octowall_${version}_ubuntu${ubuntu}_amd64.deb"
dpkg-deb --root-owner-group -Zgzip --build "$stage" "$output/$name"
(cd -- "$output" && sha256sum -- "$name" > "SHA256SUMS-ubuntu$ubuntu")
