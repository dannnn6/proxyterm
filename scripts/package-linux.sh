#!/usr/bin/env bash
# Package the headless client only. Do not copy a developer's working tree.
set -euo pipefail
cd "$(dirname "$0")/.."
version=$(cat VERSION)
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
[[ $(python3 -I proxyterm.py --version) == "$version" ]]
for script in install.sh upgrade.sh; do
    bash -n "$script"
    grep -Fq "$version" "$script"
done
name="ProxyTerm-$version-linux-x86_64"
mkdir -p dist
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
base=$tmp/$name
install -d "$base/systemd"
install -m 755 proxyterm.py install.sh upgrade.sh "$base/"
install -m 644 LICENSE VERSION SECURITY.md "$base/"
install -m 644 docs/linux.md "$base/README.md"
install -m 644 systemd/proxyterm{,-update,-settings-rollback}.service \
    systemd/proxyterm-{update,settings-rollback}.timer "$base/systemd/"
epoch=${SOURCE_DATE_EPOCH:-0}
tar -C "$tmp" --sort=name --mtime="@$epoch" --owner=0 --group=0 --numeric-owner \
    -cf - "$name" | gzip -n -9 > "dist/$name.tar.gz"
tar -tzf "dist/$name.tar.gz"
