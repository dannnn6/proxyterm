#!/usr/bin/env bash
# Upgrade the operator and create an installation ID. Keep profiles and units.
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
[[ $EUID -eq 0 ]] || { echo "Run with sudo." >&2; exit 1; }
target=/usr/local/bin/proxyterm
[[ -f $target && ! -L $target && $(stat -c %u "$target") == 0 ]] || {
    echo "Expected existing root-owned ProxyTerm executable." >&2; exit 1; }
version=$("$target" --version)
if [[ $version == 0.7.7 ]]; then
    echo "ProxyTerm 0.7.7 already installed."; exit 0
fi
[[ $version == 0.5.0 || $version == 0.5.1 || $version == 0.6.0 || $version == 0.7.0 || $version == 0.7.1 || $version == 0.7.2 || $version == 0.7.3 || $version == 0.7.4 || $version == 0.7.5 || $version == 0.7.6 ]] || { echo "Unsupported old version: $version" >&2; exit 1; }
backup=/usr/local/bin/proxyterm-v${version}.bak
[[ ! -e $backup && ! -L $backup ]] || { echo "Backup exists; refusing to overwrite." >&2; exit 1; }
python3 -I -c 'import sys; compile(open(sys.argv[1], encoding="utf-8").read(), sys.argv[1], "exec")' proxyterm.py
[[ $(python3 -I proxyterm.py --version) == 0.7.7 ]] || { echo "Invalid upgrade package." >&2; exit 1; }
[[ -d /etc/proxyterm && ! -L /etc/proxyterm && $(stat -c %u /etc/proxyterm) == 0 ]] || {
    echo "Expected existing root-owned configuration directory." >&2; exit 1; }
identifier=/etc/proxyterm/installation-id
if [[ ! -e $identifier && ! -L $identifier ]]; then
    id_tmp=$(mktemp /etc/proxyterm/.installation-id.XXXXXX)
    trap 'rm -f -- "$id_tmp"' EXIT
    python3 -I -c 'import uuid; print(uuid.uuid4())' > "$id_tmp"
    chown root:proxyterm "$id_tmp"
    chmod 0640 "$id_tmp"
    ln -- "$id_tmp" "$identifier"
    rm -f -- "$id_tmp"
fi
temporary=$(mktemp /usr/local/bin/.proxyterm-upgrade.XXXXXX)
trap 'rm -f -- "$temporary"' EXIT
install -o root -g root -m 0755 proxyterm.py "$temporary"
install -o root -g root -m 0755 "$target" "$backup"
mv -T -- "$temporary" "$target"
echo "ProxyTerm 0.7.7 installed (no service restart)."
echo "Open: sudo proxyterm tui"
