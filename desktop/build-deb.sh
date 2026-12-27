#!/usr/bin/env bash
# Build a Linux desktop package without root. Mihomo is fetched on demand.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
version=$(python3 -c 'from engine import VERSION; print(VERSION)')
mkdir -p dist
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
chmod 0755 "$stage"
install -d -m 0755 "$stage/DEBIAN" "$stage/usr/bin" \
    "$stage/usr/share/proxyterm-desktop" "$stage/usr/share/applications" \
    "$stage/usr/share/doc/proxyterm-desktop" "$stage/usr/share/icons/hicolor/scalable/apps"
cat > "$stage/DEBIAN/control" <<EOF
Package: proxyterm-desktop
Version: $version
Section: net
Priority: optional
Architecture: amd64
Maintainer: ProxyTerm contributors <dannnn6@users.noreply.github.com>
Homepage: https://github.com/dannnn6/proxyterm
Depends: python3 (>= 3.10), python3-tk, curl, ca-certificates
Description: Desktop manager for a private Mihomo HTTP and SOCKS5 proxy
 Imports HTTPS subscriptions and local share URI lists, starts a local
 proxy and verifies both ports. Downloads upstream Mihomo on first use.
EOF
install -m 0644 proxyterm_desktop.py engine.py system_proxy.py proxyterm-desktop.png "$stage/usr/share/proxyterm-desktop/"
install -m 0644 README.md "$stage/usr/share/doc/proxyterm-desktop/"
install -m 0644 ../LICENSE "$stage/usr/share/doc/proxyterm-desktop/copyright"
install -m 0644 proxyterm-desktop.svg "$stage/usr/share/icons/hicolor/scalable/apps/"
cat > "$stage/usr/bin/proxyterm-desktop" <<'EOF'
#!/bin/sh
exec /usr/bin/python3 -EsB /usr/share/proxyterm-desktop/proxyterm_desktop.py "$@"
EOF
chmod 0755 "$stage/usr/bin/proxyterm-desktop"
cat > "$stage/usr/share/applications/proxyterm-desktop.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=ProxyTerm Desktop
Comment=Run a local HTTP and SOCKS5 proxy
Comment[ru]=Локальный прокси HTTP и SOCKS5
Exec=/usr/bin/proxyterm-desktop
Icon=proxyterm-desktop
StartupWMClass=Proxyterm-desktop
Terminal=false
Categories=Network;Utility;
StartupNotify=false
EOF
chmod 0644 "$stage/DEBIAN/control" "$stage/usr/share/applications/proxyterm-desktop.desktop"
dpkg-deb --root-owner-group --build "$stage" "dist/proxyterm-desktop_${version}_amd64.deb"
