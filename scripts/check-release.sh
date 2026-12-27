#!/usr/bin/env bash
# This step runs on a clean runner, apart from downloaded release assets.
set -euo pipefail
cd "$(dirname "$0")/.."
version=$(cat VERSION)
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
cd artifacts
linux="ProxyTerm-$version-linux-x86_64"
deb="proxyterm-desktop_${version}_amd64.deb"
win="ProxyTerm-$version-windows-x64.zip"
apk="ProxyTerm-$version-android-arm64.apk"
src="mihomo-1.19.34-source.tar.gz"
files=("$linux.tar.gz" "$deb" "$win" "$apk" "$src")
[[ $(find . -mindepth 1 | wc -l) == ${#files[@]} ]]
for asset in "${files[@]}"; do
    [[ -f $asset && -s $asset && ! -L $asset ]]
done
[[ $(tar xOf "$linux.tar.gz" "$linux/VERSION") == "$version" ]]
[[ $(dpkg-deb -f "$deb" Version) == "$version" ]]
[[ $(dpkg-deb -f "$deb" Architecture) == amd64 ]]
dpkg-deb --fsys-tarfile "$deb" | tar -xOf - ./usr/share/icons/hicolor/scalable/apps/proxyterm-desktop.svg | cmp - ../desktop/proxyterm-desktop.svg
dpkg-deb --fsys-tarfile "$deb" | tar -xOf - ./usr/share/proxyterm-desktop/proxyterm-desktop.png | cmp - ../desktop/proxyterm-desktop.png
unzip -tq "$win"
unzip -Z1 "$win" | grep -Fx 'ProxyTerm/ProxyTerm.exe'
unzip -p "$win" 'ProxyTerm/_internal/proxyterm-desktop.png' | cmp - ../desktop/proxyterm-desktop.png
unzip -tq "$apk"
unzip -Z1 "$apk" | grep -Ex 'res/drawable(-v[0-9]+)?/mark[.]xml'
unzip -Z1 "$apk" | grep -Ex 'res/drawable(-v[0-9]+)?/mark_mono[.]xml'
unzip -Z1 "$apk" | grep -Ex 'res/mipmap(-anydpi)?(-v[0-9]+)?/launcher[.]xml'
unzip -Z1 "$apk" | grep -Fx 'lib/arm64-v8a/libmihomo.so'
unzip -Z1 "$apk" | grep -Fx 'lib/arm64-v8a/liblaunch.so'
unzip -Z1 "$apk" | grep -Fx 'classes.dex'
tar tzf "$src" | grep -Fx 'mihomo-1.19.34/LICENSE'
tar tzf "$src" | grep -Fx 'mihomo-1.19.34/hub/route/proxyterm.go'
tar tzf "$src" | grep -Fx 'mihomo-1.19.34/hub/executor/proxyterm_dns.go'
sha256sum "${files[@]}" > SHA256SUMS
sha256sum -c SHA256SUMS
