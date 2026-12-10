#!/usr/bin/env bash
# CI smoke test on a disposable, matching Ubuntu runner. Exercise APT using
# its ordinary security checks and the reviewed OctoLeo repository certificate.
set -euo pipefail
version=${1:?Supply the application version}
release=${2:?Supply the Ubuntu release}
assets=$(realpath "${3:?Supply the release artifact directory}")
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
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
gpg --batch --homedir "$tmp" --import "$tmp/key"
actual=$(gpg --batch --homedir "$tmp" --with-colons --list-keys | awk -F: '$1=="pub"{p=1} $1=="fpr" && p{print $10;p=0}')
[[ $actual == "$fingerprint" ]] || { echo "Unexpected signing certificate $actual" >&2; exit 1; }
gpg --batch --homedir "$tmp" --export "$fingerprint" > "$tmp/vdm-octoleo.gpg"
sudo install -Dm644 "$tmp/vdm-octoleo.gpg" /etc/apt/keyrings/vdm-octoleo.gpg
printf 'deb [arch=amd64 signed-by=/etc/apt/keyrings/vdm-octoleo.gpg] %s %s main\n' "$feed" "$VERSION_CODENAME" | sudo tee /etc/apt/sources.list.d/vdm-octoleo.list >/dev/null
sudo apt-get -o Acquire::Retries=3 update --error-on=any
apt-cache policy octowall | grep -F "$feed $VERSION_CODENAME/main amd64 Packages"
(cd "$tmp" && apt-get download "octowall=$version")
cmp "$assets/octowall_${version}_ubuntu${release}_amd64.deb" "$tmp/octowall_${version}_amd64.deb"
bash scripts/build-vdm-deb.sh 0~vdm-baseline "$release" baseline
sudo apt-get install -y "$PWD"/baseline/*.deb
[[ $(dpkg-query -W -f='${Version}' octowall) == 0~vdm-baseline ]]
sudo apt-get install -y --only-upgrade "octowall=$version"
[[ $(dpkg-query -W -f='${Version}' octowall) == "$version" ]]
/usr/bin/octowall --version | grep -Fx "octowall $version"
sudo apt-get remove -y octowall
[[ ! -e /usr/bin/octowall ]]
# Also check a first install by package name with the same verified source.
sudo apt-get install -y "octowall=$version"
[[ $(dpkg-query -W -f='${Version}' octowall) == "$version" ]]
