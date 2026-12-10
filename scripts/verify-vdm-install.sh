#!/usr/bin/env bash
# CI smoke test on a disposable, matching Ubuntu runner. Exercise APT using
# its ordinary security checks and the reviewed OctoLeo repository certificate.
set -euo pipefail
version=${1:?Supply the application version}
release=${2:?Supply the Ubuntu release}
assets=$(realpath "${3:?Supply the release artifact directory}")
previous=${4:?Supply the previous release version}
mode=${5:?Choose candidate or published}
semver='^[0-9]+\.[0-9]+\.[0-9]+$'
[[ $version =~ $semver && $previous =~ $semver && ( $mode == candidate || $mode == published ) ]]
dpkg --compare-versions "$previous" lt "$version"
. /etc/os-release
case "$ID/$VERSION_ID/$VERSION_CODENAME/$release" in
    ubuntu/24.04/noble/24.04|ubuntu/26.04/resolute/26.04) ;;
    *) echo "Unexpected OS for Ubuntu $release." >&2; exit 1 ;;
esac
[[ $(dpkg --print-architecture) == amd64 ]]
origin=${VDM_PACKAGES_URL:-https://get.vastdevelopmentmethod.com}
origin=${origin%/}
[[ $origin =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?$ ]]
feed="$origin/api/packages/octoleo/debian"
# This is the primary fingerprint used by the other OctoLeo signed feeds.
fingerprint=D7AACCAC6EDB97EF1906EB46248D29AAC16BBD7F
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
curl --disable --proto '=https' --proto-redir '=https' -fsSL --retry 2 --max-time 60 "$feed/repository.key" -o "$tmp/key"
actual=$(gpg --batch --homedir "$tmp" --with-colons --show-keys "$tmp/key" | awk -F: '$1=="pub"{p=1} $1=="fpr" && p{print $10;p=0}')
[[ $actual == "$fingerprint" ]] || { echo "Unexpected signing certificate $actual" >&2; exit 1; }
gpg --batch --homedir "$tmp" --output "$tmp/vdm-octoleo.gpg" --dearmor "$tmp/key"
sudo install -Dm644 "$tmp/vdm-octoleo.gpg" /etc/apt/keyrings/vdm-octoleo.gpg
printf 'deb [arch=amd64 signed-by=/etc/apt/keyrings/vdm-octoleo.gpg] %s %s main\n' "$feed" "$VERSION_CODENAME" | sudo tee /etc/apt/sources.list.d/vdm-octoleo.list >/dev/null
sudo apt-get -o Acquire::Retries=3 update --error-on=any
apt-cache policy octowall | grep -F "$feed $VERSION_CODENAME/main amd64 Packages"
package="$assets/octowall_${version}_ubuntu${release}_amd64.deb"
if [[ $mode == published ]]; then
    (cd "$tmp" && apt-get download "octowall=$version")
    cmp "$package" "$tmp/octowall_${version}_amd64.deb"
    package="octowall=$version"
fi

# Start from an actual installed release. Save both user configuration and a
# partially consumed queue to check that a normal package upgrade leaves them intact.
sudo apt-get install -y "octowall=$previous"
[[ $(dpkg-query -W -f='${Version}' octowall) == "$previous" ]]
[[ $(/usr/bin/octowall --version) == "octowall $previous" ]]
home="$tmp/profile"
app() {
    env -u OCTOWALL_CONFIG_FILE -u OCTOWALL_CACHE_FILE HOME="$home" XDG_CONFIG_HOME="$home/.config" \
        XDG_CACHE_HOME="$home/.cache" GSETTINGS_BACKEND=keyfile /usr/bin/octowall "$@"
}
pics="$home/pictures"
app configure --folder "$pics" --minutes 7
printf '%s' 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC' | base64 -d > "$pics/first.png"
cp "$pics/first.png" "$pics/second.png"
app queue bump first.png
app once
cache="$home/.cache/octowall/index.json"
jq -e --arg shown "$pics/first.png" --arg pending "$pics/second.png" \
    '.shown == [$shown] and .remaining == [$pending]' "$cache" >/dev/null
sha256sum "$home/.config/octowall/config.json" "$cache" > "$tmp/before-upgrade"

sudo apt-get install -y --only-upgrade "$package"
[[ $(dpkg-query -W -f='${Version}' octowall) == "$version" ]]
[[ $(/usr/bin/octowall --version) == "octowall $version" ]]
sha256sum -c "$tmp/before-upgrade"
app once
jq -e --arg next "$pics/second.png" '.last_image == $next and .remaining == []' "$cache" >/dev/null

# Also exercise a separate first install of the same candidate or signed release.
sudo apt-get remove -y octowall
[[ ! -e /usr/bin/octowall ]]
sudo apt-get install -y "$package"
[[ $(dpkg-query -W -f='${Version}' octowall) == "$version" ]]
