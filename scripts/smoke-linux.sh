#!/usr/bin/env bash
# For an isolated, disposable GitHub runner only. No live subscription is involved.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted ]] || {
    echo 'Only run on a disposable GitHub-hosted runner.' >&2
    exit 2
}
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
printf 'https://example.invalid/subscription\n' > "$tmp/url"
printf 'vless://00000000-0000-4000-8000-000000000001@127.0.0.1:29999?encryption=none&security=none&type=tcp#Smoke\n' > "$tmp/nodes"
sudo bash install.sh --seed "$tmp/nodes" --url-file "$tmp/url" \
    --no-auto-update --no-autostart --no-tui
sudo systemctl is-active --quiet proxyterm.service
sudo systemd-analyze verify "$PWD"/systemd/proxyterm*
sudo -u proxyterm /usr/local/bin/proxyterm nodes | grep -F 'Smoke'
[[ $(sudo stat -c '%a:%U:%G' /etc/proxyterm/installation-id) == 640:root:proxyterm ]]
sudo systemctl stop proxyterm.service
