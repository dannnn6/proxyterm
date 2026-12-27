#!/usr/bin/env bash
# Download as the invoking user. Only a verified package enters the install step.
set -euo pipefail

main() {
    local version=0.7.7 target=${1:-server} asset expected base
    [[ $# -le 1 && $(uname -sm) == 'Linux x86_64' ]] || {
        echo 'Usage on Linux x86_64: bash get.sh [server|desktop]' >&2
        return 2
    }
    case "$target" in
        server) asset="ProxyTerm-$version-linux-x86_64.tar.gz" ;;
        desktop) asset="proxyterm-desktop_${version}_amd64.deb" ;;
        *) echo "Choose server or desktop." >&2; return 2 ;;
    esac
    base="https://github.com/dannnn6/proxyterm/releases/download/v$version"
    umask 077
    dir=$(mktemp -d)
    trap 'rm -rf -- "$dir"' EXIT
    cd "$dir"
    local curl_args=(--disable --proto '=https' --proto-redir '=https' --connect-timeout 15
                     --max-time 180 --retry 2 -fsSL)
    curl "${curl_args[@]}" -o SHA256SUMS "$base/SHA256SUMS"
    expected=$(awk -v file="$asset" '$2 == file { print $1 }' SHA256SUMS)
    [[ $expected =~ ^[0-9a-f]{64}$ ]] || { echo "Invalid release checksum" >&2; return 1; }
    curl "${curl_args[@]}" -o "$asset" "$base/$asset"
    printf '%s  %s\n' "$expected" "$asset" | sha256sum --check -
    if [[ $target == server ]]; then
        tar --no-same-owner -xzf "$asset"
        sudo bash "$dir/${asset%.tar.gz}/install.sh" </dev/tty
    else
        chmod 0711 "$dir"
        chmod 0644 "$asset"
        sudo apt install "$dir/$asset" </dev/tty
    fi
}

main "$@"
