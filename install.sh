#!/usr/bin/env bash
# Interactive first install; optional local artifacts and explicit unattended flags.
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
source_dir=$PWD
archive=""
seed=""
url_file=""
bootstrap_proxy=""
socks_port=18082
http_port=18083
autostart=yes
auto_update=yes
send_hwid=no
open_tui=yes
interactive=no
[[ -t 0 && -t 1 ]] && interactive=yes
no_options=no
(($# == 0)) && no_options=yes
mihomo_url='https://github.com/MetaCubeX/mihomo/releases/download/v1.19.36/mihomo-linux-amd64-v1-v1.19.36.gz'
mihomo_sha='5777e4707c64d3b49767509e052783345353d676df04652c50ac4795526f2f0d'
usage() {
    cat <<'EOF'
ProxyTerm 0.7.1 · Linux x86_64
Usage: sudo bash install.sh
Optional: --archive /absolute/path/mihomo.gz --seed /absolute/path/subscription.txt
          --url-file /absolute/path/subscription.url
          --bootstrap-proxy socks5h://127.0.0.1:1082
          --socks-port PORT --http-port PORT (default 18082 and 18083)
          --no-autostart --no-auto-update --no-tui
          --send-hwid (opt in to sending a new random installation ID, no redirects)
Without --archive, downloads the pinned official Mihomo v1.19.36 (SHA-256 verified).
Without --seed, fetches the HTTPS subscription URL directly or via bootstrap proxy.
Without --url-file, asks for the HTTPS URL privately in an interactive terminal.
This installs a system service, not a desktop application. Happ is not modified.
EOF
}
while (($#)); do
    case "$1" in
        --help|-h) usage; exit 0 ;;
        --no-autostart) autostart=no; shift ;;
        --no-auto-update) auto_update=no; shift ;;
        --no-tui) open_tui=no; shift ;;
        --send-hwid) send_hwid=yes; shift ;;
        --archive|--seed|--url-file|--socks-port|--http-port|--bootstrap-proxy)
            if (($# < 2)); then usage >&2; exit 2; fi
            case "$1" in
                --archive) archive=$2 ;;
                --seed) seed=$2 ;;
                --url-file) url_file=$2 ;;
                --socks-port) socks_port=$2 ;;
                --http-port) http_port=$2 ;;
                --bootstrap-proxy) bootstrap_proxy=$2 ;;
            esac
            shift 2 ;;
        *) usage >&2; exit 2 ;;
    esac
done
[[ $EUID -eq 0 ]] || { echo "Run the installer using sudo." >&2; exit 1; }
[[ $(uname -m) == x86_64 ]] || { echo "This release supports x86_64 only." >&2; exit 1; }
[[ -d /run/systemd/system ]] || { echo "A running systemd system is required." >&2; exit 1; }
# One entry point for both a supported existing installation and a fresh install.
if [[ $no_options == yes && -f /usr/local/bin/proxyterm ]]; then
    bash "$source_dir/upgrade.sh"
    if [[ $interactive == yes ]]; then
        exec /usr/local/bin/proxyterm tui
    fi
    exit 0
fi
# Ubuntu normally ships these tools; offer missing packages only with explicit consent.
missing=()
for pair in systemctl:systemd journalctl:systemd useradd:passwd getent:libc-bin install:coreutils \
    sha256sum:coreutils gzip:gzip python3:python3 curl:curl ss:iproute2 runuser:util-linux ip:iproute2; do
    tool=${pair%%:*}; package=${pair#*:}
    if ! command -v "$tool" >/dev/null; then
        [[ " ${missing[*]} " == *" $package "* ]] || missing+=("$package")
    fi
done
if ((${#missing[@]})); then
    echo "Не установлены зависимости: ${missing[*]}"
    [[ $interactive == yes ]] && command -v apt-get >/dev/null || {
        echo "Для неинтерактивной установки подготовьте зависимости заранее." >&2; exit 1; }
    read -r -p "Установить только необходимые пакеты через APT? [y/N]: " answer
    case "$answer" in y|Y|yes|YES|д|Д|да|ДА) ;; *) exit 1 ;; esac
    apt-get update
    apt-get install -y --no-install-recommends "${missing[@]}"
fi
python3 -I -c 'import curses, sys; sys.exit(sys.version_info < (3, 10))' || {
    echo "Python 3.10+ with curses is required." >&2; exit 1; }
[[ $(python3 -I "$source_dir/proxyterm.py" --version) == 0.7.1 ]] || {
    echo "Несовместимая версия proxyterm.py" >&2; exit 1; }
for item in "$archive" "$seed" "$url_file"; do
    [[ -z $item || ( $item == /* && -f $item ) ]] || { usage >&2; exit 2; }
done
for path in /opt/proxyterm /etc/proxyterm /var/lib/proxyterm /usr/local/bin/proxyterm \
    /etc/systemd/system/proxyterm.service /etc/systemd/system/proxyterm-update.service \
    /etc/systemd/system/proxyterm-update.timer /etc/systemd/system/proxyterm-settings-rollback.service \
    /etc/systemd/system/proxyterm-settings-rollback.timer; do
    [[ ! -e $path && ! -L $path ]] || { echo "Existing installation path: $path. Stop; no overwrite." >&2; exit 1; }
done
if getent passwd proxyterm >/dev/null || getent group proxyterm >/dev/null; then
    echo "The proxyterm user/group already exists; refusing to reuse it." >&2
    exit 1
fi
if [[ $interactive == yes && $no_options == yes ]]; then
    echo "Установка ProxyTerm: SOCKS5 + HTTP, по умолчанию только localhost."
    read -r -p "Порт SOCKS5 [18082]: " answer; socks_port=${answer:-18082}
    read -r -p "Порт HTTP [18083]: " answer; http_port=${answer:-18083}
    read -r -p "Прокси для загрузки (socks5h://127.0.0.1:1082 или Enter напрямую): " bootstrap_proxy
    read -r -p "Путь к локальному gzip Mihomo (Enter — скачать): " archive
    read -r -p "Путь к готовому файлу подписки (Enter — скачать): " seed
    read -r -p "Передавать новый ID установки провайдеру в X-HWID? Возможна регистрация нового устройства [y/N]: " answer
    case "$answer" in y|Y|yes|YES|д|Д|да|ДА) send_hwid=yes ;; esac
fi
for item in "$archive" "$seed"; do
    [[ -z $item || ( $item == /* && -f $item ) ]] || { echo "Укажите существующий абсолютный путь." >&2; exit 2; }
done
[[ $socks_port =~ ^[1-9][0-9]{3,4}$ && $http_port =~ ^[1-9][0-9]{3,4}$ ]] || { echo "Invalid ports." >&2; exit 2; }
python3 -I - "$socks_port" "$http_port" <<'PYPORT'
import socket
import sys
ports = [int(x) for x in sys.argv[1:]]
if len(set(ports)) != 2 or not all(1024 <= p <= 65535 for p in ports):
    sys.exit("Invalid or duplicate proxy ports")
for port in ports:
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    except OSError:
        sys.exit(f"Port {port} is occupied. Choose different ports; Happ is not touched.")
PYPORT
# Explicit network path, never inherit an unexpected root proxy or .curlrc.
network=(--noproxy '*')
if [[ -n $bootstrap_proxy ]]; then
    [[ $bootstrap_proxy =~ ^(socks5h|http)://127\.0\.0\.1:([1-9][0-9]{0,4})$ ]] || {
        echo "Bootstrap proxy must be a local SOCKS5h or HTTP address." >&2; exit 2; }
    (( BASH_REMATCH[2] <= 65535 )) || { echo "Invalid bootstrap proxy port." >&2; exit 2; }
    network=(--noproxy '' --proxy "$bootstrap_proxy")
fi
# Snapshot inputs before verification. All secrets/downloads stay in a private temp directory.
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
# Validate before invoking curl. Only prompt again for an interactively entered URL.
prepare_url() {
    python3 -I - "$source_dir/proxyterm.py" "$tmp/subscription.url" "$tmp/subscription.curl" <<'PYURL'
import runpy
import sys
from pathlib import Path
app = runpy.run_path(sys.argv[1])
try:
    url = app["subscription_url"](Path(sys.argv[2]))
except app["ProxyError"] as error:
    print(error, file=sys.stderr)
    sys.exit(2)
except (OSError, ValueError):
    sys.exit("Не удалось прочитать файл с HTTPS-ссылкой. Проверьте кодировку UTF-8.")
Path(sys.argv[3]).write_text(f'url = "{url}"\n', encoding="utf-8")
PYURL
}
if [[ -n $url_file ]]; then
    install -m 600 -- "$url_file" "$tmp/subscription.url"
    prepare_url
else
    [[ $interactive == yes ]] || { echo "Use --url-file in noninteractive mode." >&2; exit 2; }
    while true; do
        read -r -s -p "HTTPS-ссылка на подписку (ввод скрыт, Enter без ссылки — отмена): " subscription_url
        printf '\n'
        [[ -n $subscription_url ]] || { echo "Установка отменена." >&2; exit 2; }
        printf '%s\n' "$subscription_url" > "$tmp/subscription.url"
        unset subscription_url
        if prepare_url; then
            break
        else
            [[ $? == 2 ]] || exit 1
        fi
    done
fi
# Reuse the existing safe URI/Base64 validator and persist only normalized entries.
validate_seed() {
    python3 -I - "$source_dir/proxyterm.py" "$tmp/subscription.txt" <<'PYSEED'
import runpy
import sys
from pathlib import Path
app = runpy.run_path(sys.argv[1])
path = Path(sys.argv[2])
try:
    if path.stat().st_size > app["MAX_BYTES"]:
        raise app["ProxyError"]("Subscription too large")
    data = app["normalized_subscription"](path.read_bytes())
except app["ProxyError"] as error:
    sys.exit(str(error))
except (OSError, ValueError):
    sys.exit("Не удалось прочитать файл подписки. Проверьте формат URI или Base64.")
path.write_bytes(data)
print(f"Validated {len(data.splitlines())} share URIs")
PYSEED
}
if [[ -n $seed ]]; then
    install -m 600 -- "$seed" "$tmp/subscription.txt"
    validate_seed
fi
python3 -I -c 'import uuid; print(uuid.uuid4())' > "$tmp/installation-id"
redirs=5
if [[ $send_hwid == yes ]]; then
    redirs=0
    printf 'header = "X-HWID: %s"\n' "$(< "$tmp/installation-id")" >> "$tmp/subscription.curl"
fi
if [[ -n $archive ]]; then
    install -m 600 -- "$archive" "$tmp/mihomo.gz"
else
    echo "Скачивание официального Mihomo v1.19.36…"
    curl --disable -fsSL --max-redirs 5 --proto '=https' --proto-redir '=https' \
        "${network[@]}" --connect-timeout 12 --max-time 180 --max-filesize 100000000 \
        --output "$tmp/mihomo.gz" "$mihomo_url" || {
        echo "Не удалось скачать ядро. Используйте --archive или доступный bootstrap proxy." >&2; exit 1; }
fi
printf '%s  %s\n' "$mihomo_sha" "$tmp/mihomo.gz" | sha256sum -c -
gzip -dc -- "$tmp/mihomo.gz" > "$tmp/mihomo"
# Process response headers in memory. Persist only an allow-listed flag.
read_provider_status() {
    python3 -I -c '
import runpy, sys
app = runpy.run_path(sys.argv[1])
flag = app["provider_hwid"](sys.stdin.buffer.read())
if flag in ("x-hwid-not-supported", "x-hwid-max-devices-reached", "x-hwid-limit"):
    sys.exit("HWID: " + app["HWID_FLAGS"][flag])
sys.stdout.write(flag or "")
' "$source_dir/proxyterm.py"
}
if [[ -z $seed ]]; then
    echo "Получение подписки…"
    if ! curl --disable --globoff -fsL --max-redirs "$redirs" --proto '=https' --proto-redir '=https' \
        "${network[@]}" --connect-timeout 12 --max-time 65 --max-filesize 2097152 \
        --dump-header - --output "$tmp/subscription.txt" --config "$tmp/subscription.curl" |
        read_provider_status > "$tmp/provider-hwid"; then
        echo "Не удалось получить подписку. Используйте --seed или доступный bootstrap proxy." >&2
        exit 1
    fi
    validate_seed
fi
# From this point the new project paths are created. On failure retain them for diagnosis.
useradd --system --user-group --home-dir /var/lib/proxyterm --no-create-home --shell /usr/sbin/nologin proxyterm
install -d -o root -g root -m 0755 /opt/proxyterm
install -d -o root -g proxyterm -m 0750 /etc/proxyterm
install -d -o proxyterm -g proxyterm -m 0700 /var/lib/proxyterm
install -o root -g root -m 0755 "$tmp/mihomo" /opt/proxyterm/mihomo
install -o root -g root -m 0755 "$source_dir/proxyterm.py" /usr/local/bin/proxyterm
install -o root -g proxyterm -m 0640 "$tmp/subscription.url" /etc/proxyterm/subscription.url
install -o proxyterm -g proxyterm -m 0600 "$tmp/subscription.txt" /var/lib/proxyterm/subscription.txt
if [[ -s $tmp/provider-hwid ]]; then
    install -o proxyterm -g proxyterm -m 0600 "$tmp/provider-hwid" /var/lib/proxyterm/provider-hwid
fi
install -o root -g proxyterm -m 0640 "$tmp/installation-id" /etc/proxyterm/installation-id
python3 -I - "$socks_port" "$http_port" "$tmp/settings.json" "$send_hwid" <<'PY'
import json
import sys
with open(sys.argv[3], "w", encoding="utf-8") as f:
    json.dump({"socks_port": int(sys.argv[1]), "http_port": int(sys.argv[2]),
               "send_hwid": sys.argv[4] == "yes"}, f)
    f.write("\n")
PY
cat > "$tmp/config.yaml" <<EOF
port: $http_port
socks-port: $socks_port
allow-lan: false
mode: rule
log-level: warning
external-controller-unix: /run/proxyterm/mihomo.sock
tun:
  enable: false
profile:
  store-selected: true
proxy-providers:
  subscription:
    type: file
    path: ./subscription.txt
    health-check:
      enable: true
      url: https://www.google.com/generate_204
      interval: 300
      lazy: false
proxy-groups:
  - name: __proxyterm_auto__
    type: url-test
    empty-fallback: REJECT
    use:
      - subscription
    url: https://www.google.com/generate_204
    interval: 300
    lazy: false
  - name: __proxyterm_select__
    type: select
    empty-fallback: REJECT
    proxies:
      - __proxyterm_auto__
      - REJECT
    use:
      - subscription
rules:
  - MATCH,__proxyterm_select__
EOF
install -o root -g proxyterm -m 0640 "$tmp/settings.json" /etc/proxyterm/settings.json
install -o root -g proxyterm -m 0640 "$tmp/config.yaml" /etc/proxyterm/config.yaml
for unit in proxyterm.service proxyterm-update.service proxyterm-update.timer proxyterm-settings-rollback.service proxyterm-settings-rollback.timer; do
    install -o root -g root -m 0644 "$source_dir/systemd/$unit" "/etc/systemd/system/$unit"
done
systemctl daemon-reload
# Start only the new service; verify the API and actual listeners before enabling boot startup.
if ! systemctl start proxyterm.service; then
    echo "Служба не запустилась. Файлы сохранены для диагностики: sudo proxyterm tui" >&2
    exit 1
fi
if ! python3 -I - <<'PYCHECK'
import runpy
import sys
app = runpy.run_path("/usr/local/bin/proxyterm")
try:
    app["verify_core"](app["settings"]())
except (app["ProxyError"], OSError, ValueError, app["subprocess"].SubprocessError):
    print("Не удалось подтвердить API и порты Mihomo", file=sys.stderr)
    sys.exit(1)
PYCHECK
then
    echo "Установка сохранена; проверьте журнал службы через sudo proxyterm tui." >&2
    exit 1
fi
if [[ $autostart == yes ]]; then
    systemctl enable proxyterm.service
fi
if [[ $auto_update == yes ]]; then
    systemctl enable --now proxyterm-update.timer
fi
# Remove private temporary files before starting the interactive interface.
rm -rf -- "$tmp"
trap - EXIT
echo "ProxyTerm установлен и запущен. Для управления: sudo proxyterm tui"
if [[ $interactive == yes && $open_tui == yes ]]; then
    exec /usr/local/bin/proxyterm tui
fi
