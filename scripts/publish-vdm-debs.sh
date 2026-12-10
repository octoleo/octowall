#!/usr/bin/env bash
# Upload each tested package once. Re-running a partial release checks the
# public pool and accepts an existing version only if its bytes match.
set +x
set -euo pipefail
umask 077
version=${1:?Usage: publish-vdm-debs.sh VERSION ASSET_DIRECTORY}
assets=${2:?Supply the directory containing both Ubuntu packages}
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
origin=${VDM_PACKAGES_URL:-https://get.vastdevelopmentmethod.com}
origin=${origin%/}
[[ $origin =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?$ ]] || { echo 'Invalid VDM HTTPS origin.' >&2; exit 1; }
: "${VDM_PACKAGES_USER:?Missing VDM package user}" "${VDM_PACKAGES_TOKEN:?Missing VDM package token}"
# Gitea username and access tokens cannot contain spaces or netrc syntax.
[[ $VDM_PACKAGES_USER =~ ^[a-zA-Z0-9_.-]+$ && $VDM_PACKAGES_TOKEN =~ ^[a-zA-Z0-9_-]+$ ]]
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
host=${origin#https://}
printf 'machine %s login %s password %s\n' "${host%%:*}" "$VDM_PACKAGES_USER" "$VDM_PACKAGES_TOKEN" > "$tmp/netrc"
unset VDM_PACKAGES_USER VDM_PACKAGES_TOKEN
declare -A suite=([24.04]=noble [26.04]=resolute)
base="$origin/api/packages/octoleo/debian"
curl_opts=(--silent --show-error --proto '=https' --connect-timeout 15 --max-time 120)
get_public() {
    curl --disable "${curl_opts[@]}" --location --proto-redir '=https' --output "$tmp/public.deb" --write-out '%{http_code}' "$1"
}
# Check both sets before the first write to the registry.
for release in 24.04 26.04; do
    name="octowall_${version}_ubuntu${release}_amd64.deb"
    deb="$assets/$name"
    [[ -f $deb && ! -L $deb ]]
    [[ $(dpkg-deb -f "$deb" Package) == octowall && $(dpkg-deb -f "$deb" Version) == "$version" && $(dpkg-deb -f "$deb" Architecture) == amd64 ]]
    (cd "$assets" && sha256sum "$name") | cmp - "$assets/SHA256SUMS-ubuntu$release"
done
for release in 24.04 26.04; do
    pool="$base/pool/${suite[$release]}/main"
    url="$pool/octowall_${version}_amd64.deb"
    deb="$assets/octowall_${version}_ubuntu${release}_amd64.deb"
    status=$(get_public "$url")
    if [[ $status == 404 ]]; then
        # Do not follow redirects with the publisher credential.
        result=$(curl --disable "${curl_opts[@]}" --netrc-file "$tmp/netrc" --upload-file "$deb" --output /dev/null --write-out '%{http_code}' "$pool/upload") || result=000
        case $result in
            201|409|000|5??) ;;
            *) echo "Gitea rejected the ${suite[$release]} publication (HTTP $result)." >&2; exit 1 ;;
        esac
        for wait in 0 2 4 8; do
            sleep "$wait"
            status=$(get_public "$url") || status=000
            [[ $status != 200 ]] || break
        done
    fi
    [[ $status == 200 ]] || { echo "Public package unavailable at $url (HTTP $status)." >&2; exit 1; }
    cmp "$deb" "$tmp/public.deb" || { echo "Existing package has different bytes in ${suite[$release]}; it was left untouched." >&2; exit 1; }
    printf 'Verified %s\n' "$url"
done
