#!/usr/bin/python3 -I
"""Local operator interface and subscription updater for Mihomo."""
from __future__ import annotations

import argparse
import base64
import binascii
import concurrent.futures
import contextlib
from collections import deque
import curses
import datetime as dt
import fcntl
import http.client
import json
import ipaddress
import os
import pwd
import stat
import re
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import uuid
from urllib.parse import quote, urlsplit

VERSION = "0.7.7"
STATE = Path("/var/lib/proxyterm")
CONFIG = Path("/etc/proxyterm")
SOCKET = Path("/run/proxyterm/mihomo.sock")
PROVIDER = "subscription"
SELECT = "__proxyterm_select__"
AUTO = "__proxyterm_auto__"
PAUSED = "REJECT"
TEST_URL = "https://www.google.com/generate_204"
MAX_BYTES = 2 * 1024 * 1024
MAX_NODES = 256
SCHEMES = {"vless", "vmess", "ss", "trojan", "hysteria2", "hy2", "tuic"}


class ProxyError(Exception):
    """An error whose message is safe for the operator and journal."""


class UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path: Path, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(self.timeout)
            sock.connect(str(self.path))
        except BaseException:
            sock.close()
            raise
        self.sock = sock


def request(method: str, path: str, body=None, timeout: float = 6):
    conn = UnixHTTP(SOCKET, timeout)
    try:
        payload = None if body is None else json.dumps(body).encode()
        headers = {} if payload is None else {"Content-Type": "application/json"}
        conn.request(method, path, body=payload, headers=headers)
        response = conn.getresponse()
        data = response.read(MAX_BYTES + 1)
        if not 200 <= response.status < 300:
            raise ProxyError(f"Core API: HTTP {response.status}")
        if len(data) > MAX_BYTES:
            raise ProxyError("Core API: response too large")
        return json.loads(data) if data else None
    except (OSError, http.client.HTTPException, ValueError) as err:
        raise ProxyError("Core API unavailable or invalid response") from err
    finally:
        conn.close()


def segment(value: str) -> str:
    return quote(value, safe="")


def provider_nodes():
    data = request("GET", f"/providers/proxies/{PROVIDER}")
    if not isinstance(data, dict) or not isinstance(data.get("proxies"), list):
        raise ProxyError("Core API: invalid provider response")
    return [p for p in data["proxies"]
            if isinstance(p, dict) and isinstance(p.get("name"), str)]


def group(name):
    data = request("GET", f"/proxies/{segment(name)}")
    if not isinstance(data, dict):
        raise ProxyError("Core API: invalid group response")
    return data


def select(name):
    if name != AUTO and name not in {p["name"] for p in provider_nodes()}:
        raise ProxyError("Unknown node")
    request("PUT", f"/proxies/{segment(SELECT)}", {"name": name})


def pause_proxy():
    """Reject new proxied requests and close existing core connections."""
    current = group(SELECT)
    choices = current.get("all", [])
    if not isinstance(choices, list) or PAUSED not in choices:
        raise ProxyError("REJECT отсутствует в группе; примените новую конфигурацию и перезапустите ProxyTerm")
    previous = current.get("now")
    if isinstance(previous, str) and previous and previous != PAUSED:
        atomic_write(STATE / "resume-selection.json",
                     (json.dumps({"name": previous}) + "\n").encode())
    request("PUT", f"/proxies/{segment(SELECT)}", {"name": PAUSED})
    try:
        request("DELETE", "/connections")
    except ProxyError:
        raise ProxyError("Новые запросы заблокированы; закрыть старые соединения не удалось") from None
    return "Прокси отключён; открытые соединения закрыты"


def resume_proxy():
    current = group(SELECT)
    if current.get("now") != PAUSED:
        return "Прокси уже включён"
    try:
        saved = json.loads((STATE / "resume-selection.json").read_text())
        previous = saved.get("name") if isinstance(saved, dict) else None
    except (OSError, ValueError):
        previous = None
    available = {node["name"] for node in provider_nodes()}
    target = previous if isinstance(previous, str) and previous in available and previous != PAUSED else AUTO
    select(target)
    return "Прокси включён; проверяем соединение"


def toggle_proxy():
    if group(SELECT).get("now") == PAUSED:
        return resume_proxy()
    return pause_proxy()


def test_node(name):
    path = (f"/providers/proxies/{PROVIDER}/{segment(name)}/healthcheck"
            f"?url={quote(TEST_URL, safe='')}&timeout=5000")
    data = request("GET", path, timeout=9)
    delay = data.get("delay") if isinstance(data, dict) else None
    if not isinstance(delay, int) or delay <= 0:
        raise ProxyError("Node did not pass health check")
    return delay


def reject_crypt5(value: str):
    """Report unsupported wrappers without inspecting or printing their payload."""
    if value.lower().startswith(("crypt5://", "happ://crypt5/")):
        raise ProxyError("Crypt5 не поддерживается. Запросите у провайдера HTTPS-ссылку на список узлов URI или Base64.")


def normalized_subscription(raw: bytes) -> bytes:
    """Accept only share URIs (plain or base64), not provider YAML/routing."""
    if not raw or len(raw) > MAX_BYTES:
        raise ProxyError("Subscription is empty or too large")
    try:
        text = raw.decode("utf-8-sig")
        if "://" not in text:
            compact = b"".join(raw.split())
            compact += b"=" * (-len(compact) % 4)
            text = base64.b64decode(compact, altchars=b"-_", validate=True).decode("utf-8-sig")
    except (UnicodeError, ValueError, binascii.Error) as err:
        raise ProxyError("Invalid subscription encoding") from err
    links = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("happ://routing/"):
            continue
        reject_crypt5(line)
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in line):
            raise ProxyError("Invalid control character in subscription")
        scheme, separator, payload = line.partition("://")
        if not separator or scheme.lower() not in SCHEMES or not payload:
            raise ProxyError("Unsupported subscription entry; cached nodes preserved")
        links.append(line)
    if not links or len(links) > MAX_NODES:
        raise ProxyError("Invalid number of nodes")
    return ("\n".join(links) + "\n").encode()


def subscription_url(path: Path) -> str:
    value = path.read_text(encoding="utf-8-sig").strip()
    reject_crypt5(value)
    if any(ord(ch) <= 32 or ord(ch) == 127 or ch in '\\"' for ch in value):
        raise ProxyError("Некорректная ссылка. Введите HTTPS-ссылку без пробелов и кавычек.")
    try:
        parsed = urlsplit(value)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError
        _ = parsed.port
    except ValueError as err:
        raise ProxyError("Введите обычную HTTPS-ссылку на подписку без логина и пароля.") from err
    return value


def sync_dir(path: Path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write(path: Path, data: bytes):
    fd, filename = tempfile.mkstemp(prefix=".proxyterm-", dir=path.parent)
    temp = Path(filename)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        sync_dir(path.parent)
    finally:
        temp.unlink(missing_ok=True)


@contextlib.contextmanager
def update_lock(blocking=False):
    with (STATE / "update.lock").open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError as err:
            raise ProxyError("Another subscription operation is running") from err
        yield


SETTINGS_DEFAULTS = {
    "network_mode": "proxy", "socks_port": 18082, "http_port": 18083,
    "allow_lan": False, "lan_cidrs": [], "log_level": "warning",
    "update_minutes": 360, "tun_exclude": [], "send_hwid": False,
}
LAN_NETWORKS = tuple(ipaddress.ip_network(x) for x in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7"))
TUN_EXCLUSIONS = ("0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
                  "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16", "224.0.0.0/4",
                  "240.0.0.0/4", "::1/128", "fc00::/7", "fe80::/10", "ff00::/8")
DRAFT_NAME = "settings-draft.json"
ROLLBACK_NAME = "settings-rollback.json"
CORE_DROPIN = Path("/etc/systemd/system/proxyterm.service.d/50-proxyterm-settings.conf")
TIMER_DROPIN = Path("/etc/systemd/system/proxyterm-update.timer.d/50-proxyterm-settings.conf")
ROLLBACK_TIMER = "proxyterm-settings-rollback.timer"
CORE_UNIT = "proxyterm.service"
UPDATE_TIMER = "proxyterm-update.timer"
UPDATE_UNIT = "proxyterm-update.service"



def validate_settings(data, *, complete=True):
    if not isinstance(data, dict) or set(data) - SETTINGS_DEFAULTS.keys():
        raise ProxyError("Неизвестные параметры настроек")
    data = {**SETTINGS_DEFAULTS, **data}
    for key in ("socks_port", "http_port"):
        if type(data[key]) is not int or not 1024 <= data[key] <= 65535:
            raise ProxyError("Порт должен быть от 1024 до 65535")
    if data["socks_port"] == data["http_port"]:
        raise ProxyError("Порты SOCKS5 и HTTP должны различаться")
    if data["network_mode"] not in ("proxy", "tun") or type(data["allow_lan"]) is not bool:
        raise ProxyError("Некорректный сетевой режим")
    if type(data["send_hwid"]) is not bool:
        raise ProxyError("Некорректная настройка X-HWID")
    if data["log_level"] not in ("error", "warning", "info", "debug", "silent"):
        raise ProxyError("Некорректный уровень системного журнала")
    if type(data["update_minutes"]) is not int or not 15 <= data["update_minutes"] <= 10080:
        raise ProxyError("Интервал обновления: 15–10080 минут")
    for key in ("lan_cidrs", "tun_exclude"):
        value = data[key]
        if not isinstance(value, list) or len(value) > 32:
            raise ProxyError("Список адресов: не более 32 CIDR")
        networks = []
        for item in value:
            try:
                if not isinstance(item, str) or len(item) > 64:
                    raise ValueError
                net = ipaddress.ip_network(item, strict=True)
            except ValueError:
                raise ProxyError("Введите корректные адреса CIDR (например 192.168.1.0/24)") from None
            if key == "lan_cidrs" and not any(net.version == p.version and net.subnet_of(p) for p in LAN_NETWORKS):
                raise ProxyError("Для доступа по LAN разрешены только частные подсети")
            if key == "tun_exclude" and net.prefixlen == 0:
                raise ProxyError("Нельзя исключать весь интернет из TUN")
            networks.append(str(net))
        data[key] = list(dict.fromkeys(networks))
    if complete and data["allow_lan"] and not data["lan_cidrs"]:
        raise ProxyError("Сначала укажите разрешённые подсети LAN")
    return data


def settings():
    return validate_settings(json.loads((CONFIG / "settings.json").read_text()))


def draft_settings(active):
    try:
        pending = json.loads((STATE / DRAFT_NAME).read_text())
        if validate_settings(pending["base"]) == active:
            return validate_settings(pending["settings"], complete=False)
    except (OSError, ValueError, KeyError, TypeError, ProxyError):
        pass
    return active.copy()


def save_draft(active, draft):
    # Persist intermediate edits (LAN can be enabled before the CIDR is entered).
    # Applying still requires complete validation.
    draft = validate_settings(draft, complete=False)
    atomic_write(STATE / DRAFT_NAME, (json.dumps({"base": active, "settings": draft}) + "\n").encode())


def core_config(data, uid):
    data = validate_settings(data)
    tun = data["network_mode"] == "tun"
    conf = {
        "port": data["http_port"], "socks-port": data["socks_port"],
        "allow-lan": data["allow_lan"], "mode": "rule", "log-level": data["log_level"],
        "external-controller-unix": str(SOCKET), "tun": {"enable": False},
        "profile": {"store-selected": True},
        "proxy-providers": {PROVIDER: {"type": "file", "path": "./subscription.txt",
            "health-check": {"enable": True, "url": TEST_URL, "interval": 300, "lazy": False}}},
        "proxy-groups": [
            {"name": AUTO, "type": "url-test", "empty-fallback": PAUSED,
             "use": [PROVIDER], "url": TEST_URL, "interval": 300, "lazy": False},
            {"name": SELECT, "type": "select", "empty-fallback": PAUSED,
             "proxies": [AUTO, PAUSED], "use": [PROVIDER]},
        ],
        "rules": [f"MATCH,{SELECT}"],
    }
    if data["allow_lan"]:
        conf["bind-address"] = "*"
        conf["lan-allowed-ips"] = ["127.0.0.0/8", "::1/128", *data["lan_cidrs"]]
    if tun:
        conf["ipv6"] = True
        conf["tun"] = {"enable": True, "device": "ProxyTermTUN", "stack": "mixed",
                       "auto-route": True, "auto-detect-interface": True,
                       "auto-redirect": False, "strict-route": False,
                       "exclude-uid": [uid],
                       "route-exclude-address": list(dict.fromkeys((*TUN_EXCLUSIONS, *data["tun_exclude"])))}
    return (json.dumps(conf, indent=2) + "\n").encode()


def legacy_config(data):
    return f'''port: {data["http_port"]}
socks-port: {data["socks_port"]}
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
'''.encode()


def core_dropin(data):
    if data["network_mode"] != "tun":
        return None
    return ("[Service]\nCapabilityBoundingSet=CAP_NET_ADMIN\n"
            "AmbientCapabilities=CAP_NET_ADMIN\nPrivateDevices=no\n"
            "DevicePolicy=closed\nDeviceAllow=/dev/net/tun rw\n").encode()


def timer_dropin(data):
    return ("[Timer]\nOnUnitInactiveSec=\nOnBootSec=2min\n"
            f"OnUnitInactiveSec={data['update_minutes']}min\n").encode()


def root_write(path, data, gid=0, mode=0o600):
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    if data is None:
        path.unlink(missing_ok=True)
        return
    fd, filename = tempfile.mkstemp(prefix=".proxyterm-", dir=path.parent)
    temp = Path(filename)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchown(stream.fileno(), 0, gid)
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        sync_dir(path.parent)
    finally:
        temp.unlink(missing_ok=True)


def root_draft(uid):
    try:
        fd = os.open(STATE / DRAFT_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        raise ProxyError("Нет сохранённых изменений. Измените параметр в разделе «Настройки».") from None
    except OSError:
        raise ProxyError("Не удалось открыть файл сохранённых настроек") from None
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != uid or st.st_size > 16384:
            raise ProxyError("Некорректный файл черновика")
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ProxyError("Слишком большой черновик")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError):
        raise ProxyError("Сохранённые настройки повреждены; заново измените параметр в TUI") from None
    if not isinstance(data, dict) or set(data) != {"base", "settings"}:
        raise ProxyError("Некорректный черновик")
    return validate_settings(data["base"]), validate_settings(data["settings"])


def systemctl(*args, check=True):
    return subprocess.run(["/usr/bin/systemctl", *args], check=check, timeout=100,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode



def unit_state(unit):
    try:
        result = subprocess.run(["/usr/bin/systemctl", "show", unit,
                                 "-p", "UnitFileState", "-p", "ActiveState"],
                                capture_output=True, text=True, timeout=4, check=True)
        values = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        return {"enabled": values.get("UnitFileState", "unknown"),
                "active": values.get("ActiveState", "unknown")}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"enabled": "unknown", "active": "unknown"}


def service_snapshot():
    return {"core": unit_state(CORE_UNIT), "timer": unit_state(UPDATE_TIMER)}


def activation_label(state):
    return {"enabled": "Вкл", "disabled": "Выкл", "enabled-runtime": "До перезагрузки"}.get(state, "Недоступно")


def service_label(state):
    return {"active": "Работает", "inactive": "Остановлена", "failed": "Ошибка",
            "activating": "Запускается", "deactivating": "Останавливается"}.get(state, "Неизвестно")


def service_change_allowed():
    if (CONFIG / ROLLBACK_NAME).exists():
        raise ProxyError("Сначала подтвердите или откатите пробный TUN")


def change_autostart(unit, expected, enabled):
    # Only these two fixed units may be changed by the privileged menu.
    if unit not in (CORE_UNIT, UPDATE_TIMER):
        raise ProxyError("Неизвестная служба")
    with root_settings_lock():
        service_change_allowed()
        actual = unit_state(unit)
        if actual != expected:
            raise ProxyError("Состояние службы изменилось. Повторите действие.")
        if actual["enabled"] not in ("enabled", "disabled", "enabled-runtime"):
            raise ProxyError("Состояние автозапуска не поддерживается (возможно, служба замаскирована)")
        if unit == CORE_UNIT:
            # Enablement alone must not start, stop, or restart the running proxy.
            systemctl("enable" if enabled else "disable", unit)
        else:
            # Leave any already-running subscription operation to finish safely.
            was_active = actual["active"] == "active"
            try:
                if enabled:
                    core_active = unit_state(CORE_UNIT)["active"]
                    if core_active == "unknown":
                        raise ProxyError("Неизвестно, запущена ли служба ProxyTerm")
                    systemctl("enable", unit)
                    if core_active == "active":
                        systemctl("start", unit)
                else:
                    systemctl("disable", "--now", unit)
            except (OSError, subprocess.SubprocessError):
                previous = actual["enabled"]
                if previous == "enabled-runtime":
                    systemctl("disable", unit, check=False)
                    systemctl("enable", "--runtime", unit, check=False)
                else:
                    systemctl("enable" if previous == "enabled" else "disable", unit, check=False)
                systemctl("start" if was_active else "stop", unit, check=False)
                raise ProxyError("Не удалось изменить автообновление; проверьте состояние таймера") from None
        if unit_state(unit)["enabled"] != ("enabled" if enabled else "disabled"):
            raise ProxyError("Состояние автозапуска не изменилось")
        return "Включено" if enabled else "Выключено"


def require_tun_management(data, ssh_peer, local_console):
    if data["network_mode"] != "tun" or local_console:
        return
    try:
        peer = ipaddress.ip_address(ssh_peer or "")
    except ValueError:
        raise ProxyError('Для запуска TUN используйте локальную консоль или sudo proxyterm tui --ssh-peer "${SSH_CONNECTION%% *}"') from None
    if not any(peer in ipaddress.ip_network(net) for net in (*TUN_EXCLUSIONS, *data["tun_exclude"])):
        raise ProxyError("IP SSH-клиента не исключён из TUN. Используйте независимую консоль.")


def control_service(action, ssh_peer=None, local_console=False):
    if action not in ("start", "stop", "restart"):
        raise ProxyError("Неизвестное действие службы")
    with root_settings_lock():
        service_change_allowed()
        data = settings()
        if action != "stop":
            require_tun_management(data, ssh_peer, local_console)
        timer = unit_state(UPDATE_TIMER)
        if timer["active"] == "unknown":
            raise ProxyError("Не удалось прочитать состояние таймера обновления")
        if updater_busy():
            raise ProxyError("Дождитесь окончания обновления подписки")
        timer_active = timer["active"] == "active"
        if timer_active:
            systemctl("stop", UPDATE_TIMER)
        try:
            if updater_busy():
                raise ProxyError("Началось обновление подписки; повторите позже")
            systemctl(action, CORE_UNIT)
            if action != "stop":
                verify_core(data)
                if timer["enabled"] in ("enabled", "enabled-runtime") or timer_active:
                    systemctl("start", UPDATE_TIMER)
            return {"start": "Служба запущена", "stop": "Служба остановлена", "restart": "Служба перезапущена"}[action]
        except (OSError, ProxyError, ValueError, subprocess.SubprocessError):
            if timer_active and unit_state(CORE_UNIT)["active"] == "active":
                systemctl("start", UPDATE_TIMER, check=False)
            raise


@contextlib.contextmanager
def root_settings_lock():
    with (CONFIG / ".settings.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def backup_paths():
    return (CONFIG / "config.yaml", CONFIG / "settings.json", CORE_DROPIN, TIMER_DROPIN)


def save_settings_backup(core_changed, timer_active, core_active=True):
    files = [base64.b64encode(p.read_bytes()).decode() if p.exists() else None for p in backup_paths()]
    data = {"files": files, "core_changed": core_changed, "timer_active": timer_active,
            "core_active": core_active}
    root_write(CONFIG / ROLLBACK_NAME, json.dumps(data).encode())


def finish_settings():
    # Disable the persistent rollback timer only after the transaction is complete.
    (CONFIG / ROLLBACK_NAME).unlink(missing_ok=True)
    sync_dir(CONFIG)
    try:
        failed = systemctl("disable", "--now", ROLLBACK_TIMER, check=False)
    except (OSError, subprocess.SubprocessError):
        failed = True
    if failed:
        print("Не удалось выключить пустой таймер отката; проверьте systemd", file=sys.stderr)


def restore_settings():
    path = CONFIG / ROLLBACK_NAME
    if not path.exists():
        return False
    backup = json.loads(path.read_text())
    gid = pwd.getpwnam("proxyterm").pw_gid
    for i, (target, encoded) in enumerate(zip(backup_paths(), backup["files"], strict=True)):
        root_write(target, base64.b64decode(encoded) if encoded is not None else None,
                   gid if i < 2 else 0, 0o640 if i < 2 else 0o644)
    systemctl("daemon-reload")
    if backup["core_changed"] and backup.get("core_active", True):
        systemctl("restart", "proxyterm.service")
        verify_core(settings())
    if backup["timer_active"]:
        systemctl("restart", "proxyterm-update.timer")
    finish_settings()
    return True


def updater_busy():
    result = subprocess.run(["/usr/bin/systemctl", "show", "proxyterm-update.service", "-p", "ActiveState", "--value"],
                            capture_output=True, check=True, timeout=5)
    return result.stdout.strip() not in (b"inactive", b"failed")


def check_free_ports(old, new):
    for port in {new["socks_port"], new["http_port"]} - {old["socks_port"], old["http_port"]}:
        result = subprocess.run(["/usr/bin/ss", "-H", "-lntup", f"sport = :{port}"],
                                capture_output=True, check=True, timeout=5)
        if result.stdout.strip():
            raise ProxyError(f"Порт {port} занят другим процессом")


def verify_core(data):
    # systemd Type=simple can report active before the API is ready.
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            result = subprocess.run(["/usr/sbin/runuser", "-u", "proxyterm", "--",
                                     "/usr/local/bin/proxyterm", "status"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4)
            if result.returncode == 0:
                break
        except subprocess.TimeoutExpired:
            pass
        time.sleep(0.5)
    else:
        raise ProxyError("Ядро не отвечает после изменения настроек")
    # Verify both listener ports actually belong to Mihomo, not an old proxy.
    pid = subprocess.run(["/usr/bin/systemctl", "show", "proxyterm.service", "-p", "MainPID", "--value"],
                         capture_output=True, check=True, timeout=5).stdout.decode().strip()
    if not pid.isdecimal() or int(pid) <= 0:
        raise ProxyError("Не найден PID ядра")
    for port in (data["socks_port"], data["http_port"]):
        result = subprocess.run(["/usr/bin/ss", "-H", "-ltnp", f"sport = :{port}"],
                                capture_output=True, check=True, timeout=5)
        if not re.search(rb"\bpid=" + pid.encode() + rb",", result.stdout):
            raise ProxyError(f"Mihomo не слушает порт {port}")
    if data["network_mode"] == "tun":
        # Do not claim a working tunnel merely because a config file loaded.
        routes = subprocess.run(["/usr/sbin/ip", "-j", "route", "get", "1.1.1.1"],
                                capture_output=True, check=True, timeout=5)
        if not any(r.get("dev") == "ProxyTermTUN" for r in json.loads(routes.stdout)):
            raise ProxyError("Маршрут через TUN не появился")


def apply_settings(ssh_peer=None, local_console=False, *, expected_draft=None):
    account = pwd.getpwnam("proxyterm")
    with root_settings_lock():
        if (CONFIG / ROLLBACK_NAME).exists():
            raise ProxyError("Сначала подтвердите или откатите предыдущие настройки")
        old = settings()
        base, new = root_draft(account.pw_uid)
        if expected_draft is not None and (base, new) != expected_draft:
            raise ProxyError("Настройки изменились после подтверждения. Повторите применение.")
        if base != old:
            raise ProxyError("Черновик устарел — заново откройте настройки и сохраните")
        if new["network_mode"] == "tun":
            if not (ssh_peer or local_console):
                raise ProxyError('Для TUN укажите --ssh-peer "${SSH_CONNECTION%% *}" или --local-console')
            if not Path("/dev/net/tun").exists():
                raise ProxyError("Устройство /dev/net/tun недоступно")
            if ssh_peer:
                try:
                    peer = ipaddress.ip_address(ssh_peer)
                except ValueError:
                    raise ProxyError("Некорректный IP SSH-клиента") from None
                new["tun_exclude"] = list(dict.fromkeys([*new["tun_exclude"], f"{peer}/{peer.max_prefixlen}"]))
                new = validate_settings(new)
        if new == old:
            return "Настройки не изменились"
        config = CONFIG / "config.yaml"
        original = config.read_bytes()
        old_core = core_config(old, account.pw_uid)
        if original not in (old_core, legacy_config(old)):
            raise ProxyError("Конфигурация Mihomo изменена вручную; автоматическая перезапись запрещена")
        for path, expected in ((CORE_DROPIN, core_dropin(old)), (TIMER_DROPIN, timer_dropin(old))):
            if path.exists() and path.read_bytes() != expected:
                raise ProxyError(f"Настройки systemd изменены вручную: {path.name}")
        generated = core_config(new, account.pw_uid)
        changed = generated != old_core
        core_active = not systemctl("is-active", "--quiet", "proxyterm.service", check=False)
        if not core_active and new["network_mode"] == "tun":
            raise ProxyError("Для пробного TUN сначала запустите службу в режиме прокси")
        check_free_ports(old if core_active else {"socks_port": 0, "http_port": 0}, new)
        timer_active = not systemctl("is-active", "--quiet", "proxyterm-update.timer", check=False)
        # The updater may have an in-flight download on the old port.
        if updater_busy():
            raise ProxyError("Дождитесь окончания обновления подписки")
        save_settings_backup(changed, timer_active, core_active)
        try:
            systemctl("enable", "--now", ROLLBACK_TIMER)
            if timer_active:
                systemctl("stop", "proxyterm-update.timer")
            if updater_busy():
                raise ProxyError("Обновление подписки выполняется; повторите позже")
            if changed:
                # Validate generated config as the confined service account, not root.
                candidate = CONFIG / ".candidate.yaml"
                try:
                    root_write(candidate, generated, account.pw_gid, 0o640)
                    subprocess.run(["/usr/sbin/runuser", "-u", "proxyterm", "--", "/usr/bin/env",
                                    f"HOME={STATE}", "SAFE_PATHS=/run/proxyterm", "/opt/proxyterm/mihomo",
                                    "-d", str(STATE), "-f", str(candidate), "-t"],
                                   check=True, timeout=45)
                finally:
                    candidate.unlink(missing_ok=True)
                root_write(config, generated, account.pw_gid, 0o640)
                root_write(CORE_DROPIN, core_dropin(new), mode=0o644)
            root_write(CONFIG / "settings.json", (json.dumps(new, indent=2) + "\n").encode(), account.pw_gid, 0o640)
            if new["update_minutes"] != old["update_minutes"]:
                root_write(TIMER_DROPIN, timer_dropin(new), mode=0o644)
            systemctl("daemon-reload")
            if changed and core_active:
                systemctl("restart", "proxyterm.service")
                verify_core(new)
            if timer_active:
                systemctl("start", "proxyterm-update.timer")
            if new["network_mode"] == "tun":
                return "TUN применён на пробу. Проверьте SSH и сеть; до истечения 3 минут с начала применения: sudo proxyterm confirm-settings"
            finish_settings()
            return "Настройки применены"
        except (OSError, ValueError, ProxyError, subprocess.SubprocessError) as error:
            try:
                restore_settings()
            except (OSError, ValueError, ProxyError, subprocess.SubprocessError):
                raise ProxyError("Ошибка применения и отката; таймер повторит откат. Проверьте консоль сервера") from None
            raise ProxyError(f"Настройки отклонены; предыдущая конфигурация восстановлена: {error}") from None

def installation_id():
    """Random per-installation value. Never derive it from a hardware fingerprint."""
    try:
        raw = (CONFIG / "installation-id").read_text(encoding="ascii").strip()
        token = uuid.UUID(raw)
        if token.version == 4 and str(token) == raw:
            return raw
    except (ValueError, OSError):
        pass
    raise ProxyError("ID установки повреждён или недоступен")


HWID_FLAGS = {
    "x-hwid-max-devices-reached": "достигнут лимит устройств",
    "x-hwid-limit": "достигнут лимит устройств",
    "x-hwid-not-supported": "сервер не получил ID",
    "x-hwid-active": "включён контроль устройств",
}


def provider_hwid(headers):
    """Inspect only the final response and retain no raw HTTP metadata."""
    flags = set()
    for line in (headers or b"").splitlines():
        if line.startswith(b"HTTP/"):
            flags.clear()
        key, _, value = line.partition(b":")
        if value.strip().lower() == b"true":
            flags.add(key.lower())
    return next((name for name in HWID_FLAGS if name.encode() in flags), None)


def download():
    url = subscription_url(CONFIG / "subscription.url")
    local = settings()
    port = local["socks_port"]
    config = f'url = "{url}"\n'
    send_hwid = local.get("send_hwid", False)
    if send_hwid:
        config += f'header = "X-HWID: {installation_id()}"\n'
    fd, name = tempfile.mkstemp(prefix=".download-", dir=STATE)
    os.close(fd)
    temp = Path(name)
    try:
        result = subprocess.run(
            ["/usr/bin/curl", "--disable", "--silent", "--show-error", "--fail",
             "--globoff", "--location", "--max-redirs", "0" if send_hwid else "5",
             "--proto", "=https",
             "--proto-redir", "=https", "--noproxy", "",
             "--proxy", f"socks5h://127.0.0.1:{port}",
             "--connect-timeout", "12", "--max-time", "65",
             "--max-filesize", str(MAX_BYTES), "--output", str(temp),
             "--dump-header", "-", "--config", "-"],
            input=config.encode(),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=72, check=False,
        )
        flag = provider_hwid(result.stdout)
        atomic_write(STATE / "provider-hwid", (flag or "").encode())
        if flag in ("x-hwid-max-devices-reached", "x-hwid-limit", "x-hwid-not-supported"):
            raise ProxyError("HWID: " + HWID_FLAGS[flag])
        if send_hwid and result.returncode == 47:
            raise ProxyError("X-HWID: перенаправления запрещены. Укажите конечный HTTPS URL.")
        if result.returncode:
            raise ProxyError(f"Subscription download failed (curl {result.returncode})")
        if temp.stat().st_size > MAX_BYTES:
            raise ProxyError("Subscription download exceeded limit")
        return normalized_subscription(temp.read_bytes())
    except subprocess.TimeoutExpired as err:
        raise ProxyError("Subscription download timed out") from err
    finally:
        temp.unlink(missing_ok=True)


def state_record(ok: bool, message: str):
    value = {"time": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
             "ok": ok, "message": message}
    atomic_write(STATE / "last-update.json", (json.dumps(value) + "\n").encode())


def read_record():
    try:
        record = json.loads((STATE / "last-update.json").read_text())
    except (OSError, ValueError):
        record = {}
    with contextlib.suppress(OSError, ValueError):
        record["hwid"] = HWID_FLAGS.get((STATE / "provider-hwid").read_text())
    return record


def reload_provider():
    request("PUT", f"/providers/proxies/{PROVIDER}", timeout=15)


def restore_pending(reload: bool):
    pending = STATE / "update.pending"
    if not pending.exists():
        return False
    backup = STATE / "subscription.previous.txt"
    data = backup.read_bytes()
    normalized_subscription(data)
    atomic_write(STATE / "subscription.txt", data)
    if reload:
        reload_provider()
    pending.unlink()
    sync_dir(STATE)
    return True


def any_healthy(nodes) -> bool:
    # Bounded parallel checks. One working node is sufficient for acceptance.
    names = [p["name"] for p in nodes][:MAX_NODES]
    if not names:
        return False
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        # Limit the acceptance test to the first 16 entries, which covers this
        # project's intended small personal subscriptions.
        jobs = [pool.submit(test_node, name) for name in names[:16]]
        success = False
        for job in concurrent.futures.as_completed(jobs):
            try:
                job.result()
                success = True
            except ProxyError:
                pass
        return success


def update_subscription():
    with update_lock():
        try:
            restore_pending(reload=True)
            if group(SELECT).get("now") == PAUSED:
                return "Прокси отключён; обновление пропущено"
            active = STATE / "subscription.txt"
            previous = active.read_bytes()
            candidate = download()
            if normalized_subscription(previous) == candidate:
                message = "Subscription unchanged"
                state_record(True, message)
                return message
            atomic_write(STATE / "subscription.previous.txt", previous)
            atomic_write(STATE / "update.pending", b"pending\n")
            try:
                atomic_write(active, candidate)
                reload_provider()
                nodes = provider_nodes()
                if not any_healthy(nodes):
                    raise ProxyError("No tested node in new subscription is reachable")
                (STATE / "update.pending").unlink()
                sync_dir(STATE)
            except Exception:
                try:
                    restore_pending(reload=True)
                except (ProxyError, OSError):
                    raise ProxyError("Update rejected; recovery pending") from None
                raise ProxyError("Update rejected; previous subscription restored") from None
            message = f"Updated: {len(nodes)} accepted nodes"
            state_record(True, message)
            return message
        except (ProxyError, OSError, ValueError) as err:
            message = str(err) if isinstance(err, ProxyError) else "Update failed (local state error)"
            state_record(False, message)
            raise ProxyError(message) from None


def clean(value) -> str:
    return "".join(ch if ch.isprintable() else "?" for ch in str(value))


def display_name(name):
    """Hide provider description payloads without changing actual selection keys."""
    value = clean(name or "")
    lower = value.lower()
    positions = [lower.find(marker) for marker in ("?serverdescription=", "&serverdescription=")]
    positions = [pos for pos in positions if pos >= 0]
    return value[:min(positions)].rstrip() if positions else value


def node_delay(node):
    history = node.get("history")
    if isinstance(history, list) and history and isinstance(history[-1], dict):
        delay = history[-1].get("delay")
        if isinstance(delay, int) and delay > 0:
            return f"{delay} ms"
    return "—"


def snapshot():
    nodes = provider_nodes()
    selected = group(SELECT).get("now", "")
    actual = group(AUTO).get("now", "") if selected == AUTO else selected
    return nodes, selected, actual


def print_status():
    nodes, selected, actual = snapshot()
    print(f"Mode: {'paused' if selected == PAUSED else 'auto' if selected == AUTO else 'manual'}")
    print(f"Active: {display_name(actual) if selected != PAUSED else '—'}")
    print(f"Nodes: {len(nodes)}")
    data = read_record()
    if data:
        print(f"Update: {clean(data.get('time', ''))} | {clean(data.get('message', ''))}")


def probe_one(port, protocol):
    """Check a real HTTPS request via exactly the selected local proxy."""
    proxy = f"{protocol}://127.0.0.1:{port}"
    try:
        proc = subprocess.run(
            ["/usr/bin/curl", "--disable", "--silent", "--show-error",
             "--noproxy", "", "--proxy", proxy, "--proto", "=https",
             "--connect-timeout", "6", "--max-time", "12",
             "--output", "/dev/null", "--write-out", "%{http_code} %{time_total}",
             TEST_URL],
            capture_output=True, text=True, timeout=15, check=False,
        )
        code, elapsed = proc.stdout.strip().split()
        status = int(code)
        milliseconds = round(float(elapsed) * 1000)
        return {"ok": proc.returncode == 0 and status == 204,
                "status": status, "ms": milliseconds, "exit": proc.returncode}
    except (OSError, ValueError, subprocess.TimeoutExpired, OverflowError):
        return {"ok": False, "status": 0, "ms": None, "exit": None}


def probe_both():
    local = settings()
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        socks = pool.submit(probe_one, local["socks_port"], "socks5h")
        http = pool.submit(probe_one, local["http_port"], "http")
        return {"SOCKS5": socks.result(), "HTTP": http.result(),
                "time": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}


def probe_text(result):
    if not result:
        return "Не проверено"
    state = "OK" if result.get("ok") else "ОШИБКА"
    if result.get("status"):
        return f"{state} · HTTP {result['status']} · {result.get('ms', '?')} мс"
    code = result.get("exit")
    return f"{state} · curl {code}" if code is not None else f"{state} · нет ответа"


def route_host(value):
    """Only DNS names. Never accept passwords, ports, paths or query strings."""
    try:
        host = value.strip().encode("idna").decode("ascii").lower()
    except UnicodeError:
        host = ""
    if (len(host) > 253 or "." not in host or not host.rsplit(".", 1)[-1][:1].isalpha()
            or host.endswith((".localhost", ".local", ".internal", ".onion"))
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                       for part in host.split("."))):
        raise ProxyError("Введите домен, например example.org, без https:// и пути")
    return host


def route_probe(host, proxy):
    """HEAD / only, without redirects or fallback to another route."""
    command = ["/usr/bin/curl", "--disable", "--silent", "--head", "--proto", "=https",
               "--connect-timeout", "6", "--max-time", "12", "--output", "/dev/null",
               "--write-out", "%{http_code} %{time_connect} %{time_appconnect} %{time_total}",
               "--noproxy", "" if proxy else "*", "--proxy", proxy, "--config", "-"]
    try:
        result = subprocess.run(command, input=f'url = "https://{host}/"\n', text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=15, check=False)
    except subprocess.TimeoutExpired:
        return 0, "таймаут curl"
    except OSError:
        return 0, "не удалось запустить curl"
    if result.returncode:
        stage = {5: "DNS прокси", 6: "DNS сайта",
                 7: "TCP до локального прокси" if proxy else "TCP до сайта",
                 28: "таймаут", 35: "TLS", 51: "сертификат TLS",
                 52: "нет ответа HTTP", 56: "обрыв / CONNECT", 60: "сертификат TLS",
                 77: "хранилище CA", 97: "согласование SOCKS5"}.get(result.returncode, "ошибка")
        return 0, f"{stage} · curl {result.returncode}"
    try:
        code, tcp, tls, total = result.stdout.split()
        if not (100 <= int(code) <= 599 and float(tls) > 0):
            return 0, "нет ответа HTTPS"
        return int(code), (f"HTTP {code} · {float(total)*1000:.0f} мс"
                           f" (TCP {float(tcp)*1000:.0f}, TLS {float(tls)*1000:.0f})")
    except (ValueError, TypeError, AttributeError):
        return 0, "не удалось разобрать ответ curl"


def route_report(value, compare_direct=False):
    host = route_host(value)
    local = settings()
    paths = [("SOCKS5", f"socks5h://127.0.0.1:{local['socks_port']}"),
             ("HTTP", f"http://127.0.0.1:{local['http_port']}")]
    if compare_direct:
        paths.append(("Без прокси", ""))
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(paths)) as pool:
        results = list(pool.map(lambda p: route_probe(host, p[1]), paths))
    codes = [item[0] for item in results]
    lines = [f"Проверка маршрута · {host} · HEAD /", ""]
    lines += [f"{name:<10} {msg}" for (name, _), (_, msg) in zip(paths, results)]
    if not compare_direct:
        lines.append("Без прокси  пропущено по умолчанию")
    lines += ["", "TCP и TLS — время от старта, TCP до первого узла."]
    if all(codes[:2]):
        lines += ["Оба прокси получили ответ HTTPS."]
        if local["network_mode"] == "proxy":
            lines += ["Укажите порт в клиенте. Другие программы могут",
                      "выходить в сеть без прокси."]
    elif any(codes[:2]):
        lines += ["Отвечает один прокси. Сверьте порт и протокол."]
    elif compare_direct and codes[2]:
        lines += ["Без прокси есть ответ. Проверьте ядро и узел."]
    else:
        lines += ["Нет ответа через прокси. Сверьте журнал и узел."]
    if any(code >= 400 for code in codes):
        lines += ["4xx/5xx — ответ есть, сайт мог отклонить HEAD."]
    if compare_direct:
        lines += ["«Без прокси» использует маршруты ОС, включая VPN/TUN."]
    return lines, all(codes[:2])


def print_check():
    data = probe_both()
    for name in ("SOCKS5", "HTTP"):
        print(f"{name}: {probe_text(data[name])}")
    return 0 if all(data[name]["ok"] for name in ("SOCKS5", "HTTP")) else 1


def connection_stats():
    data = request("GET", "/connections", timeout=4)
    if not isinstance(data, dict):
        raise ProxyError("Некорректный ответ статистики")
    items = data.get("connections")
    # Mihomo serializes an empty connection slice as null.
    count = len(items) if isinstance(items, list) else 0 if "connections" in data and items is None else None
    return {"download": data.get("downloadTotal"),
            "upload": data.get("uploadTotal"),
            "count": count,
            "memory": data.get("memory")}


def poll_core():
    nodes, selected, active = snapshot()
    try:
        stats = connection_stats()
    except ProxyError:
        stats = {}
    return {"nodes": nodes, "selected": selected, "active": active, "stats": stats}



def poll_operator():
    units = service_snapshot()
    try:
        core = poll_core()
    except (OSError, ValueError, ProxyError):
        core = None
    return units, core


def cache_summary():
    path = STATE / "subscription.txt"
    try:
        data = path.read_bytes()
        count = len(normalized_subscription(data).splitlines())
        modified = dt.datetime.fromtimestamp(path.stat().st_mtime, dt.timezone.utc)
        return {"size": len(data), "count": count, "modified": modified.isoformat(timespec="seconds")}
    except (ProxyError, OSError):
        return {}


def human_count(value):
    return str(value) if type(value) is int and value >= 0 else "—"


def human_bytes(value):
    if type(value) is not int or value < 0:
        return "—"
    size = float(value)
    for unit in ("Б", "КиБ", "МиБ", "ГиБ", "ТиБ", "ПиБ"):
        if size < 1024 or unit == "ПиБ":
            return f"{size:.1f} {unit}"
        size /= 1024


def delay_value(node):
    history = node.get("history")
    if isinstance(history, list) and history and isinstance(history[-1], dict):
        value = history[-1].get("delay")
        if type(value) is int and value > 0:
            return value
    return float("inf")


def ordered_nodes(nodes, sort_by_delay):
    if not sort_by_delay:
        return list(nodes)
    return sorted(nodes, key=lambda n: (delay_value(n), n["name"].casefold()))


def test_all_nodes():
    # Mihomo runs the provider's health check; no custom URL is accepted here.
    request("GET", f"/providers/proxies/{PROVIDER}/healthcheck", timeout=45)
    return "Проверка узлов завершена"


# The Mihomo API offers a newline-delimited HTTP log stream on the same Unix
# socket as its control API. No WebSocket dependency or journal group needed.
LOG_CAPACITY = 500
LOG_LINE_LIMIT = 16384
LOG_PATH = "/logs?level=info"

LOG_URI = re.compile(r"\b(?:https?|happ|vless|vmess|ss|trojan|hy2|hysteria2|tuic|socks5h?)://[^\s<>\"']+", re.I)
LOG_UUID = re.compile(r"\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b", re.I)
LOG_DESCRIPTION = re.compile(r"[?&]serverDescription=[^\s\]\)]+", re.I)
LOG_CREDENTIAL = re.compile(r"(?i)\b(password|passwd|authorization|token|secret|uuid|x-hwid)\s*[:=]\s*(?:Bearer\s+)?[^\s,;\]\}\)]+")
LOG_LONG_TOKEN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9_+/=-]{48,}(?![A-Za-z0-9])")


def redact_log(value):
    """Best-effort redaction; destination hostnames/IPs intentionally remain."""
    text = clean(value)
    text = LOG_DESCRIPTION.sub("", text)
    text = LOG_URI.sub("[URL скрыт]", text)
    text = LOG_UUID.sub("[UUID скрыт]", text)
    text = LOG_CREDENTIAL.sub(lambda match: f"{match.group(1)}=[скрыто]", text)
    text = LOG_LONG_TOKEN.sub("[данные скрыты]", text)
    return text[:2000]


class LiveJournal:
    """Bounded, in-memory session journal. Export only on explicit request."""

    def __init__(self, path=None, capacity=LOG_CAPACITY):
        self.path = SOCKET if path is None else Path(path)
        self.entries = deque(maxlen=capacity)
        self.lock = threading.Lock()
        self.stopping = threading.Event()
        self.sock = None
        self.thread = None
        self.sequence = 0
        self.status = "Не запущен"

    def add(self, source, level, message):
        level = str(level).lower()
        if level == "warn":
            level = "warning"
        if level not in ("debug", "info", "warning", "error", "fatal"):
            level = "info"
        with self.lock:
            self.sequence += 1
            self.entries.append({"id": self.sequence, "time": dt.datetime.now().strftime("%H:%M:%S"),
                                 "source": source, "level": level, "text": redact_log(message)})

    def set_status(self, status):
        with self.lock:
            changed = self.status != status
            self.status = status
        if changed:
            self.add("APP", "warning" if status.startswith("Нет потока") else "info",
                     f"Журнал ядра: {status}")

    def snapshot(self):
        with self.lock:
            return list(self.entries), self.status

    def clear(self):
        with self.lock:
            self.entries.clear()
        self.add("APP", "info", "Журнал очищен")

    def consume_line(self, line):
        if not line or len(line) > LOG_LINE_LIMIT:
            return
        try:
            event = json.loads(line)
            if isinstance(event, dict) and isinstance(event.get("payload"), str):
                self.add("CORE", event.get("type", "info"), event["payload"])
        except (ValueError, UnicodeError):
            pass

    def start(self):
        if self.thread is not None:
            return
        self.thread = threading.Thread(target=self._run, name="mihomo-log", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        with self.lock:
            current_socket = self.sock
        if current_socket is not None:
            with contextlib.suppress(OSError):
                current_socket.shutdown(socket.SHUT_RDWR)
        if self.thread is not None:
            self.thread.join(timeout=4)

    def _run(self):
        while not self.stopping.is_set():
            conn = http.client.HTTPConnection("localhost")
            sock = None
            try:
                self.set_status("Ожидание событий")
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(3)
                with self.lock:
                    self.sock = sock
                sock.connect(str(self.path))
                if self.stopping.is_set():
                    break
                # Server may not flush HTTP headers until its first event.
                # The stop() shutdown interrupts both header and body reads.
                sock.settimeout(None)
                conn.sock = sock
                conn.request("GET", LOG_PATH, headers={"Accept": "application/json"})
                with conn.getresponse() as response:
                    if response.status != 200:
                        raise ProxyError(f"Журнал ядра: HTTP {response.status}")
                    self.set_status("Подключён")
                    while not self.stopping.is_set():
                        line = response.readline(LOG_LINE_LIMIT + 1)
                        if not line:
                            break
                        if len(line) > LOG_LINE_LIMIT:
                            raise ProxyError("Слишком длинное событие журнала")
                        self.consume_line(line)
            except (OSError, http.client.HTTPException, ProxyError, ValueError):
                if not self.stopping.is_set():
                    self.set_status("Нет потока, повторное подключение")
            finally:
                conn.close()
                if sock is not None:
                    sock.close()
                with self.lock:
                    self.sock = None
            self.stopping.wait(2)

    def export(self):
        events, _ = self.snapshot()
        out = STATE / "journal-export.log"
        text = "\n".join(format_log(event) for event in events) + "\n"
        atomic_write(out, text.encode("utf-8"))
        return out


def format_log(event):
    return f"{event['time']} {event['source']:4} {event['level'].upper():7} {event['text']}"


def log_rows(events, width, warnings_only=False):
    """Return visual rows with level preserved for color/scrolling."""
    rows = []
    for event in events:
        if warnings_only and event["level"] not in ("warning", "error", "fatal"):
            continue
        chunks = textwrap.wrap(format_log(event), width=max(12, width),
                               break_long_words=True, break_on_hyphens=False) or [""]
        rows.extend((event["level"], chunk) for chunk in chunks)
    return rows


def follow_logs():
    journal = LiveJournal()
    journal.start()
    last_id = 0
    try:
        while True:
            events, _ = journal.snapshot()
            for item in events:
                if item["id"] > last_id:
                    print(format_log(item), flush=True)
                    last_id = item["id"]
            time.sleep(0.2)
    finally:
        journal.stop()


FOX_MARK = ("█▄▄   ▄▄█", "██▀▀█▀▀██", "  ▀▀▄▀▀  ")
TABS = ("Главная", "Серверы", "Подписка", "Диагностика", "Настройки")
SHORT_TABS = ("Главн.", "Узлы", "Подп.", "Диагн.", "Настр.")
HOME_ACTIONS = (("Проверить подключение", "probe"),
                ("Автоматический выбор сервера", "auto"),
                ("Выбрать сервер вручную", "nodes"),
                ("Проверка маршрута →", "route"))
SUB_ACTIONS = (("Обновить подписку сейчас", "update"),
               ("Проверить локальный кеш", "cache"),
               ("Показать / скрыть ID установки", "show_id"))
DIAG_ACTIONS = (("Проверить SOCKS5 и HTTP", "probe"),
                ("Проверить доступность API", "poll"),
                ("Проверить все серверы", "test_all"),
                ("Журнал событий →", "journal"),
                ("Журнал запуска службы", "service_logs"),
                ("Проверка маршрута →", "route"))


class Dashboard:
    """UI state only; no service mutations except existing local API commands."""

    def __init__(self, managed=False, settings_page=False, diagnostics_page=False):
        self.tab = 3 if diagnostics_page else 4 if settings_page else 0
        self.managed = managed
        self.units = {"core": {"enabled": "unknown", "active": "unknown"},
                      "timer": {"enabled": "unknown", "active": "unknown"}}
        self.positions = [0] * len(TABS)
        self.offset = 0
        self.sort_by_delay = False
        self.core = {"nodes": [], "selected": "", "active": "", "stats": {}}
        self.core_ok = None
        self.probes = {}
        self.probe_stale = True
        self.cache = cache_summary()
        self.record = read_record()
        self.message = "Подключение к локальному ядру…"
        self.operation = ""
        self.local = validate_settings(settings())
        self.draft = draft_settings(self.local)
        self.saved_draft = self.draft.copy()
        self.settings_offset = 0
        self.log_open = False
        self.route_lines = []
        self.local_id = ""
        self.palette = {}
        self.last_poll = ""
        self.journal = LiveJournal()
        self.log_frozen = None
        self.log_back = 0
        self.log_warnings = False
        self.log_width = 60
        self.log_height = 10

    def set_core(self, value):
        old_name = (self.core["selected"], self.core["active"])
        new_name = (value["selected"], value["active"])
        if old_name != new_name:
            self.probe_stale = True
        self.core = value
        if value["selected"] == PAUSED:
            self.probes = {}
            self.probe_stale = True
        self.core_ok = True
        self.last_poll = dt.datetime.now().strftime("%H:%M:%S")
        self.positions[1] = min(self.positions[1], max(0, len(value["nodes"]) - 1))

    def ordered(self):
        return ordered_nodes(self.core["nodes"], self.sort_by_delay)

    def journal_events(self):
        events, status = self.journal.snapshot()
        return (events if self.log_frozen is None else self.log_frozen), status

    def scroll_log(self, amount):
        if self.log_frozen is None:
            self.log_frozen, _ = self.journal.snapshot()
        rows = log_rows(self.log_frozen, self.log_width, self.log_warnings)
        limit = max(0, len(rows) - self.log_height)
        self.log_back = min(limit, max(0, self.log_back + amount))
        if self.log_back == 0:
            self.log_frozen = None

    def follow_log(self):
        self.log_frozen = None
        self.log_back = 0

    def in_journal(self):
        return self.tab == 3 and self.log_open

    def setting_actions(self):
        d = self.draft
        if (CONFIG / ROLLBACK_NAME).exists():
            apply_actions = (("Подтвердить пробный TUN", "confirm_settings"),
                             ("Откатить пробный TUN", "rollback_settings"))
        else:
            apply_actions = (("Применить изменения", "apply_settings"),)
        core = self.units["core"]
        timer = self.units["timer"]
        timer_label = activation_label(timer["enabled"])
        if timer["enabled"] != "enabled" and timer["active"] == "active":
            timer_label += " (таймер активен)"
        control_actions = ((f"Автозапуск службы: {activation_label(core['enabled'])}", "toggle_autostart"),
                           (f"Автообновление: {timer_label}", "toggle_auto_update"),
                           ("Запустить службу", "start_service"),
                           ("Остановить службу", "stop_service"),
                           ("Перезапустить службу", "restart_service"))
        return apply_actions + control_actions + (
            (f"Режим: {'Полный (TUN)' if d['network_mode'] == 'tun' else 'Прокси'}", "network_mode"),
            (f"Порт SOCKS5: {d['socks_port']}", "socks_port"),
            (f"Порт HTTP: {d['http_port']}", "http_port"),
            (f"Доступ из LAN: {'Да' if d['allow_lan'] else 'Нет (только localhost)'}", "allow_lan"),
            (f"Разрешённые LAN: {', '.join(d['lan_cidrs']) or 'не заданы'}", "lan_cidrs"),
            (f"Исключения TUN: {', '.join(d['tun_exclude']) or 'только стандартные'}", "tun_exclude"),
            (f"Интервал обновления: {d['update_minutes']} мин", "update_minutes"),
            (f"Уровень системного лога: {d['log_level']}", "log_level"),
            (f"X-HWID при обновлении: {'ID установки' if d['send_hwid'] else 'Выкл'}", "send_hwid"),
            ("Отменить изменения", "reset_settings"),
        )

    def edit_setting(self, field, value=None):
        d = self.draft.copy()
        if field == "network_mode":
            d[field] = "tun" if d[field] == "proxy" else "proxy"
        elif field in ("allow_lan", "send_hwid"):
            d[field] = not d[field]
        elif field == "log_level":
            levels = ("error", "warning", "info", "debug", "silent")
            d[field] = levels[(levels.index(d[field]) + 1) % len(levels)]
        elif field in ("socks_port", "http_port", "update_minutes"):
            try:
                d[field] = int(value)
            except (TypeError, ValueError):
                raise ProxyError("Введите целое число") from None
        elif field in ("lan_cidrs", "tun_exclude"):
            d[field] = [] if value == "-" else [x for x in re.split(r"[,\s]+", value.strip()) if x]
        candidate = validate_settings(d, complete=False)
        save_draft(self.local, candidate)
        self.draft = candidate
        self.saved_draft = candidate.copy()
        self.message = "Изменение сохранено автоматически. Примените настройки."

    def actions(self):
        if self.tab == 0:
            toggle = ("Подключить" if self.core["selected"] == PAUSED else "Отключить", "toggle")
            if self.local["network_mode"] == "tun":
                toggle = ("Разрешить трафик TUN" if self.core["selected"] == PAUSED
                          else "Заблокировать трафик TUN", "toggle")
            return (toggle,) + HOME_ACTIONS
        if self.tab == 2:
            return SUB_ACTIONS
        if self.tab == 3 and not self.log_open and not self.route_lines:
            return DIAG_ACTIONS
        if self.tab == 4:
            return self.setting_actions()
        return ()

    def item_count(self):
        return len(self.ordered()) if self.tab == 1 else len(self.actions())

    def move(self, delta):
        self.positions[self.tab] = max(0, min(self.item_count() - 1,
                                             self.positions[self.tab] + delta))

    def next_tab(self, delta):
        self.tab = (self.tab + delta) % len(TABS)
        self.log_open = False
        self.route_lines = []
        self.local_id = ""

    def node(self):
        nodes = self.ordered()
        return nodes[self.positions[1]] if nodes and self.positions[1] < len(nodes) else None

    def choose(self):
        if self.tab == 1:
            node = self.node()
            return ("select", node["name"]) if node else None
        actions = self.actions()
        if actions:
            position = min(self.positions[self.tab], len(actions) - 1)
            self.positions[self.tab] = position
            return (actions[position][1], None)
        return None

    def traffic_status(self):
        if self.units["core"]["active"] == "inactive":
            return "СЛУЖБА ОСТАНОВЛЕНА", "dim"
        if self.units["core"]["active"] == "failed":
            return "ОШИБКА СЛУЖБЫ", "bad"
        if self.core_ok is False:
            return "API НЕДОСТУПЕН", "bad"
        if self.core_ok is None:
            return "ПОДКЛЮЧЕНИЕ…", "dim"
        if self.core["selected"] == PAUSED:
            return ("TUN: ТРАФИК БЛОКИРУЕТСЯ" if self.local["network_mode"] == "tun" else "ПРОКСИ ОТКЛЮЧЁН"), "dim"
        if not self.probes or self.probe_stale:
            return "ПРОКСИ НЕ ПРОВЕРЕН", "warn"
        hits = sum(bool(self.probes.get(k, {}).get("ok")) for k in ("SOCKS5", "HTTP"))
        if hits == 2:
            return "ПРОКСИ РАБОТАЕТ", "good"
        if hits == 1:
            return "ЧАСТИЧНО РАБОТАЕТ", "warn"
        return "ПРОКСИ НЕ ОТВЕЧАЕТ", "bad"


def init_colors(stdscr, state):
    try:
        if curses.has_colors():
            curses.start_color()
            curses.use_default_colors()
            for idx, (name, color) in enumerate(
                (("good", curses.COLOR_GREEN), ("bad", curses.COLOR_RED),
                 ("warn", curses.COLOR_YELLOW), ("accent", curses.COLOR_CYAN)), 1
            ):
                curses.init_pair(idx, color, -1)
                state.palette[name] = curses.color_pair(idx)
    except curses.error:
        pass
    state.palette["dim"] = curses.A_DIM


def draw_dashboard(stdscr, state):
    height, width = stdscr.getmaxyx()
    stdscr.erase()

    def line(y, text, x=0, attr=0):
        if 0 <= y < height and 0 <= x < width - 1:
            try:
                stdscr.addnstr(y, x, clean(text), max(0, width - x - 1), attr)
            except curses.error:
                pass

    def rule(y):
        line(y, "─" * (width - 1), attr=curses.A_DIM)

    def actions(y):
        rows = max(1, height - 3 - y)
        first = max(0, state.positions[state.tab] - rows + 1)
        for i, (name, _) in enumerate(state.actions()[first:]):
            if y + i >= height - 3:
                break
            active = first + i == state.positions[state.tab]
            line(y + i, (" ▶ " if active else "   ") + name,
                 attr=curses.A_REVERSE if active else 0)

    if height < 20 or width < 60:
        line(0, "Увеличьте терминал до 60 × 20. Q — выход.")
        stdscr.refresh()
        return
    title, color = state.traffic_status()
    line(0, f" ProxyTerm {VERSION}  │  Mihomo", attr=curses.A_BOLD)
    line(1, f" ● {title}", attr=state.palette.get(color, 0) | curses.A_BOLD)
    for y, row in enumerate(FOX_MARK):
        line(y, row, width - len(row) - 2, state.palette.get("accent", 0) | curses.A_BOLD)
    x = 1
    full_width = sum(len(tab) + 5 for tab in TABS) + 1
    for i, tab in enumerate(TABS if width >= full_width else SHORT_TABS):
        text = f" {i + 1} {tab} "
        line(3, text, x, curses.A_REVERSE | curses.A_BOLD if state.tab == i else curses.A_DIM)
        x += len(text) + 1
    rule(4)
    paused = state.core["selected"] == PAUSED
    active = state.core["active"] if not paused else ""
    stats = state.core["stats"] if state.core_ok else {}
    if state.tab == 0:
        line(5, f" Ядро: {'API доступен' if state.core_ok else 'API недоступен' if state.core_ok is False else 'проверяется'}")
        routing = "Полный (TUN)" if state.local["network_mode"] == "tun" else "Прокси"
        selection = "Блокировка" if paused else "Авто" if state.core["selected"] == AUTO else "Ручной" if state.core["selected"] else "—"
        hint = " · укажите порт в клиенте" if state.local["network_mode"] == "proxy" else ""
        line(6, f" Режим: {routing} · {selection}{hint}")
        line(7, f" Сервер: {display_name(active) or '—'}", attr=curses.A_BOLD)
        line(8, f" SOCKS5 :{state.local['socks_port']}  {'Отключён' if paused else probe_text(state.probes.get('SOCKS5'))}")
        line(9, f" HTTP   :{state.local['http_port']}  {'Отключён' if paused else probe_text(state.probes.get('HTTP'))}")
        if state.probe_stale and state.probes:
            line(10, " Результат устарел — ожидается новая проверка", attr=state.palette.get("warn", 0))
        else:
            line(10, f" Соединения: {human_count(stats.get('count'))}   ↓ {human_bytes(stats.get('download'))}   ↑ {human_bytes(stats.get('upload'))}")
        rule(11)
        actions(12)
    elif state.tab == 1:
        nodes = state.ordered()
        line(5, f" Узлов: {len(nodes)}    Активен: {display_name(active) or '—'}")
        line(6, f" Сортировка: {'задержка' if state.sort_by_delay else 'порядок подписки'}")
        line(7, "   ПРОТОКОЛ      ЗАДЕРЖКА    СЕРВЕР", attr=curses.A_BOLD)
        rows = max(1, height - 11)
        pos = state.positions[1]
        state.offset = min(state.offset, pos)
        state.offset = max(state.offset, pos - rows + 1)
        for i, node in enumerate(nodes[state.offset:state.offset + rows], state.offset):
            mark = "●" if node["name"] == active else " "
            text = f" {mark} {clean(node.get('type', '?'))[:12]:12}  {node_delay(node):10}  {display_name(node['name'])}"
            attr = curses.A_REVERSE if i == pos else (state.palette.get("good", 0) if mark == "●" else 0)
            line(8 + i - state.offset, text, attr=attr)
    elif state.tab == 2:
        c = state.cache
        r = state.record
        line(5, " Локальная подписка", attr=curses.A_BOLD)
        line(6, f" Кеш: {c.get('count', '—')} URI · {human_bytes(c.get('size'))}")
        line(7, f" Изменён (UTC): {c.get('modified', '—')}")
        line(8, f" Последняя попытка (UTC): {r.get('time', '—')}")
        line(9, f" Результат: {r.get('message', 'ещё не обновлялась')}",
             attr=state.palette.get("good" if r.get("ok") else "warn", 0))
        line(10, f" Автообновление: {activation_label(state.units['timer']['enabled'])} · {state.local['update_minutes']} мин")
        line(11, f" HWID · последний ответ: {r.get('hwid') or 'нет данных'}")
        identity = state.local_id or ("отправляется" if state.local["send_hwid"] else "отправка выключена")
        line(12, f" ID установки: {identity}")
        rule(13)
        actions(14)
    elif state.tab == 3 and state.route_lines:
        for i, text in enumerate(state.route_lines):
            line(5 + i, " " + text, attr=curses.A_BOLD if not i else 0)
    elif state.tab == 3 and not state.log_open:
        line(5, f" API: {'доступен' if state.core_ok else 'недоступен'} · последний ответ: {state.last_poll or '—'}")
        line(6, f" SOCKS5: {probe_text(state.probes.get('SOCKS5'))}")
        line(7, f" HTTP:   {probe_text(state.probes.get('HTTP'))}")
        line(8, f" Проверка (UTC): {state.probes.get('time', '—')}")
        line(9, f" Память ядра: {human_bytes(stats.get('memory'))} · текущие соединения: {human_count(stats.get('count'))}")
        line(10, f" Трафик ядра: ↓ {human_bytes(stats.get('download'))}    ↑ {human_bytes(stats.get('upload'))}")
        rule(11)
        actions(12)
    elif state.in_journal():
        events, stream_status = state.journal_events()
        state.log_width = width - 3
        state.log_height = max(1, height - 10)
        rows = log_rows(events, state.log_width, state.log_warnings)
        end = max(0, len(rows) - state.log_back)
        start = max(0, end - state.log_height)
        line(5, f" Журнал · поток: {stream_status} · {'Предупр. и ошибки' if state.log_warnings else 'Все'} · {len(events)} событий")
        line(6, " Режим: " + ("Прокрутка остановлена" if state.log_frozen is not None else "В реальном времени"),
             attr=curses.A_DIM)
        for i, (level, text) in enumerate(rows[start:end]):
            color = "bad" if level in ("error", "fatal") else "warn" if level == "warning" else "accent"
            line(7 + i, " " + text, attr=state.palette.get(color, 0))
        if not rows:
            line(7, " Пока нет событий. Воспроизведите проблему с подключением.")
    elif state.tab == 4:
        live = state.local
        line(5, f" Активно: {'TUN' if live['network_mode'] == 'tun' else 'Прокси'} · SOCKS5 {live['socks_port']} · HTTP {live['http_port']}")
        changed = state.draft != live
        pending = (CONFIG / ROLLBACK_NAME).exists()
        label = "TUN: ожидается подтверждение или откат" if pending else "Изменения сохранены · ожидают применения" if changed else "Нет изменений · автосохранение включено"
        line(6, f" {label}", attr=state.palette.get("warn" if changed or pending else "dim", 0))
        status = service_label(state.units["core"]["active"])
        timer = service_label(state.units["timer"]["active"])
        line(7, f" Служба: {status} · таймер: {timer}" if state.managed else " Для управления из меню: sudo proxyterm tui")
        rule(8)
        items = state.actions()
        rows = max(1, height - 12)
        pos = min(state.positions[4], len(items) - 1)
        state.positions[4] = pos
        state.settings_offset = max(0, min(state.settings_offset, pos))
        state.settings_offset = max(state.settings_offset, pos - rows + 1)
        for i, (name, _) in enumerate(items[state.settings_offset:state.settings_offset + rows], state.settings_offset):
            selected = i == pos
            line(9 + i - state.settings_offset, (" ▶ " if selected else "   ") + name,
                 attr=curses.A_REVERSE if selected else 0)
    rule(height - 3)
    line(height - 2, f" {state.operation + '…' if state.operation else state.message}",
         attr=curses.A_BOLD)
    if state.tab == 1:
        footer = " ↑↓ выбор  Enter использовать  T тест  B все  S сорт.  A авто  Q выход"
    elif state.tab == 3 and state.route_lines:
        footer = " Esc назад  Tab меню  Q выход"
    elif state.in_journal():
        footer = " ↑↓ PgUp/PgDn  F в конец  W ошибки  E экспорт  X очистить  Esc назад"
    elif state.tab == 4:
        footer = " ←→/Tab меню  ↑↓ параметр  Enter действие  S применить  Q выход"
    else:
        footer = " ←→/Tab меню  ↑↓ действие  Enter выполнить  C вкл/выкл  P проверка  Q выход"
    if width < 78:
        if state.tab == 1:
            footer = " ↑↓ выбор  Enter вкл  T тест  B все  S сорт.  A авто  Q"
        elif state.in_journal():
            footer = " ↑↓  F в конец  W ошибки  E экспорт  X очистить  Esc назад"
        elif state.tab == 4:
            footer = " Tab меню  ↑↓ выбор  Enter изменить  S применить  Q выход"
        elif not state.route_lines:
            footer = " Tab меню  ↑↓ выбор  Enter действие  P проверка  Q выход"
    line(height - 1, footer)
    stdscr.refresh()


def setting_input(stdscr, label, hint="Enter — принять, Esc — отменить", default=None):
    value = ""
    stdscr.timeout(-1)
    with contextlib.suppress(curses.error):
        curses.curs_set(1)
    try:
        while True:
            height, width = stdscr.getmaxyx()
            stdscr.erase()
            for i, text in enumerate((label, hint, value[-max(1, width - 2):])):
                if i < height:
                    with contextlib.suppress(curses.error):
                        stdscr.addnstr(i, 0, text, max(0, width - 1))
            stdscr.refresh()
            key = stdscr.get_wch()
            if key in ("\x1b",):
                return None
            if key in ("\n", "\r", curses.KEY_ENTER):
                return value if value else default
            if key in ("\b", "\x7f", curses.KEY_BACKSPACE):
                value = value[:-1]
            elif isinstance(key, str) and key.isprintable() and len(value) < 2048:
                value += key
    finally:
        stdscr.timeout(150)
        with contextlib.suppress(curses.error):
            curses.curs_set(0)


def tui(stdscr, managed=False, settings_page=False, diagnostics_page=False):
    with contextlib.suppress(curses.error):
        curses.curs_set(0)
    stdscr.keypad(True)
    stdscr.timeout(150)
    state = Dashboard(managed, settings_page, diagnostics_page)
    init_colors(stdscr, state)
    state.journal.add("APP", "info", f"ProxyTerm {VERSION}; SOCKS5 127.0.0.1:{state.local['socks_port']}; HTTP 127.0.0.1:{state.local['http_port']}")
    state.journal.start()
    next_poll = next_probe = 0.0
    poll = operation = None
    kind = ""
    probe_signature = None
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
    ops = {
        "probe": ("Проверка прокси", probe_both),
        "route": ("Проверка маршрута", lambda args: route_report(*args)),
        "toggle": ("Переключение прокси", toggle_proxy),
        "auto": ("Автоматический выбор", lambda: select(AUTO)),
        "select": ("Выбор сервера", select),
        "test": ("Проверка сервера", test_node),
        "test_all": ("Проверка узлов", test_all_nodes),
        "update": ("Обновление подписки", update_subscription),
        "cache": ("Проверка кеша", cache_summary),
    }

    def start(action, argument=None):
        nonlocal operation, kind, next_poll, probe_signature
        if action == "show_id":
            try:
                state.local_id = "" if state.local_id else installation_id()
                state.message = "Случайный ID ProxyTerm для этой установки"
            except ProxyError as err:
                state.message = str(err)
            return
        if action == "nodes":
            state.tab = 1
            return
        if action == "journal":
            state.log_open = True
            return
        if (state.tab == 4 and (action in SETTINGS_EXIT_CODES or action == "reset_settings" or action in SETTINGS_DEFAULTS)) or action == "service_logs":
            try:
                if action in SETTINGS_EXIT_CODES:
                    if operation is not None and kind != "probe" and action != "service_logs":
                        state.message = "Дождитесь завершения операции"
                        return None
                    if action == "apply_settings":
                        if (CONFIG / ROLLBACK_NAME).exists():
                            state.message = "Сначала подтвердите или откатите пробный TUN"
                            return None
                        if state.draft == state.local:
                            state.message = "Нет изменений для применения"
                            return None
                        validate_settings(state.draft)
                        save_draft(state.local, state.draft)
                    if not state.managed:
                        state.message = "Для управления службой из меню: sudo proxyterm tui"
                        return None
                    return SETTINGS_EXIT_CODES[action]
                elif action == "reset_settings":
                    save_draft(state.local, state.local)
                    state.draft = state.local.copy()
                    state.saved_draft = state.draft.copy()
                    state.message = "Изменения отменены и сохранены"
                else:
                    value = None
                    if action in ("socks_port", "http_port", "update_minutes", "lan_cidrs", "tun_exclude"):
                        hint = "Введите CIDR через пробел или запятую, '-' для очистки" if action in ("lan_cidrs", "tun_exclude") else "Введите новое число"
                        value = setting_input(stdscr, hint)
                        if value is None:
                            return
                    state.edit_setting(action, value)
                state.journal.add("APP", "info", state.message)
            except (ProxyError, OSError) as err:
                state.message = str(err) if isinstance(err, ProxyError) else "Не удалось сохранить черновик"
            return
        if action == "poll":
            next_poll = 0
            return
        if action in ("probe", "update", "test", "test_all", "route") and state.core["selected"] == PAUSED:
            state.message = "Прокси отключён; сначала подключите его"
            return
        if operation is not None:
            state.message = "Другая операция ещё выполняется"
            return
        if action == "route":
            host = setting_input(stdscr, "Домен, например example.org · HTTPS HEAD /",
                                 "Домен может попасть в журнал ядра. Esc — отменить")
            if not host:
                return
            try:
                host = route_host(host)
            except ProxyError as err:
                state.message = str(err)
                return
            consent = setting_input(stdscr, "Проверить также без прокси? Сайт может узнать ваш IP.",
                                    "Введите ДА для согласия. Enter — только прокси.", "нет")
            if consent is None:
                return
            argument = host, consent.lower() in ("да", "yes")
        if action == "toggle" and state.local["network_mode"] == "tun" and state.core["selected"] != PAUSED:
            consent = setting_input(stdscr, "Блокировка TUN может разорвать SSH.",
                                    "Введите ДА, чтобы запретить трафик. Esc — отмена")
            if not consent or consent.lower() not in ("да", "yes"):
                return
        label, func = ops[action]
        kind = action
        if action == "probe":
            probe_signature = (state.core["selected"], state.core["active"])
        state.operation = label
        state.journal.add("APP", "info", label + (f": {display_name(argument)}" if isinstance(argument, str) else ""))
        operation = pool.submit(func, argument) if argument is not None else pool.submit(func)

    try:
        while True:
            now = time.monotonic()
            if poll is not None and poll.done():
                try:
                    old = (state.core["selected"], state.core["active"])
                    was_ok = state.core_ok
                    state.units, core_result = poll.result()
                    if core_result is None:
                        raise ProxyError("API ядра недоступен")
                    state.set_core(core_result)
                    if was_ok is not True or old != (state.core["selected"], state.core["active"]):
                        next_probe = 0
                        state.journal.add("APP", "info", f"API доступен; выбран: {display_name(state.core['active'])}")
                    actual_settings = settings()
                    if actual_settings != state.local:
                        state.local = actual_settings
                        state.draft = draft_settings(actual_settings)
                        state.saved_draft = state.draft.copy()
                        state.probes = {}
                        state.probe_stale = True
                        next_probe = 0
                        state.journal.add("APP", "info", "Активные сетевые настройки изменились")
                    state.record = read_record()
                    state.cache = cache_summary()
                except Exception:
                    if state.core_ok is not False:
                        state.journal.add("APP", "error", "API ядра недоступен")
                    state.core_ok = False
                    state.probe_stale = True
                poll = None
                next_poll = now + 3
            if poll is None and now >= next_poll:
                poll = pool.submit(poll_operator)
            if operation is not None and operation.done():
                try:
                    result = operation.result()
                    if kind == "probe":
                        state.probes = result
                        state.probe_stale = probe_signature != (state.core["selected"], state.core["active"])
                        state.message = "Проверка завершена"
                        for name in ("SOCKS5", "HTTP"):
                            state.journal.add("APP", "info" if result[name]["ok"] else "warning",
                                              f"{name}: {probe_text(result[name])}")
                        next_probe = now + (5 if state.probe_stale else 60)
                    elif kind == "route":
                        state.tab = 3
                        state.log_open = False
                        state.local_id = ""
                        state.route_lines, ok = result
                        state.message = "Оба прокси ответили" if ok else "Не все прокси ответили"
                    elif kind == "test":
                        state.message = f"Задержка: {result} мс"
                    elif kind == "cache":
                        state.cache = result
                        state.message = ("Кеш читается" if result else "Кеш не удалось проверить")
                    elif kind == "toggle":
                        state.message = str(result)
                        state.probes = {}
                        state.probe_stale = True
                        next_probe = now + 3
                    elif kind in ("auto", "select", "update"):
                        state.message = ("Сервер выбран" if kind != "update" else str(result))
                        state.probe_stale = True
                        next_probe = 0
                    else:
                        state.message = str(result or "Готово")
                    if kind != "probe":
                        state.journal.add("APP", "info", state.message)
                except ProxyError as err:
                    state.message = str(err)
                    state.journal.add("APP", "error", state.message)
                except Exception:
                    state.message = "Операция завершилась ошибкой"
                    state.journal.add("APP", "error", state.message)
                if kind == "update":
                    state.cache = cache_summary()
                    state.record = read_record()
                operation = None
                state.operation = ""
                next_poll = 0
            if operation is None and state.core_ok and state.core["selected"] != PAUSED and (state.probe_stale or now >= next_probe):
                # Prevent a busy-loop if a local error makes the check itself fail.
                if now >= next_probe:
                    start("probe")
                    next_probe = now + 60
            draw_dashboard(stdscr, state)
            key = stdscr.getch()
            if key == 27 and state.local_id:
                state.local_id = ""
            elif key == 27 and state.route_lines:
                state.route_lines = []
            elif key == 27 and state.in_journal():
                state.log_open = False
            elif key in (ord("q"), ord("Q"), 27):
                if operation is None or kind == "probe":
                    return
                state.message = "Дождитесь завершения операции"
            elif key in (9, curses.KEY_RIGHT):
                state.next_tab(1)
            elif key in (curses.KEY_BTAB, curses.KEY_LEFT):
                state.next_tab(-1)
            elif ord("1") <= key <= ord("5"):
                state.tab = key - ord("1")
                state.log_open = False
                state.local_id = ""
                state.route_lines = []
            elif state.in_journal() and key in (curses.KEY_UP, ord("k"), curses.KEY_PPAGE):
                state.scroll_log(state.log_height if key == curses.KEY_PPAGE else 1)
            elif state.in_journal() and key in (curses.KEY_DOWN, ord("j"), curses.KEY_NPAGE):
                state.scroll_log(-state.log_height if key == curses.KEY_NPAGE else -1)
            elif state.in_journal() and key in (ord("f"), ord("F"), curses.KEY_END):
                state.follow_log()
            elif state.in_journal() and key in (ord("w"), ord("W")):
                state.log_warnings = not state.log_warnings
                state.follow_log()
            elif state.in_journal() and key in (ord("x"), ord("X")):
                state.journal.clear()
                state.follow_log()
            elif state.in_journal() and key in (ord("e"), ord("E")):
                try:
                    state.message = f"Экспорт: {state.journal.export()}"
                except OSError:
                    state.message = "Не удалось записать журнал"
            elif key in (curses.KEY_UP, ord("k")):
                state.move(-1)
            elif key in (curses.KEY_DOWN, ord("j")):
                state.move(1)
            elif key in (10, 13, curses.KEY_ENTER):
                action = state.choose()
                if action:
                    code = start(*action)
                    if code in SETTINGS_EXIT_CODES.values():
                        return code
            elif state.tab == 4 and key in (ord("s"), ord("S")):
                code = start("apply_settings")
                if code in SETTINGS_EXIT_CODES.values():
                    return code
            elif key in (ord("c"), ord("C")):
                start("toggle")
            elif key in (ord("a"), ord("A")):
                start("auto")
            elif key in (ord("t"), ord("T")) and state.node():
                start("test", state.node()["name"])
            elif key in (ord("b"), ord("B")):
                start("test_all")
            elif key in (ord("s"), ord("S")) and state.tab == 1:
                previous = state.node()
                state.sort_by_delay = not state.sort_by_delay
                if previous:
                    state.positions[1] = next(
                        (i for i, n in enumerate(state.ordered()) if n["name"] == previous["name"]), 0
                    )
            elif key in (ord("u"), ord("U")):
                start("update")
            elif key in (ord("p"), ord("P")):
                start("probe")
            elif key in (ord("r"), ord("R")):
                next_poll = 0
                state.cache = cache_summary()
                state.record = read_record()
    finally:
        state.journal.stop()
        pool.shutdown(wait=True, cancel_futures=True)


SETTINGS_EXIT_CODES = {"apply_settings": 42, "confirm_settings": 43, "rollback_settings": 44,
                       "toggle_autostart": 45, "toggle_auto_update": 46, "start_service": 47,
                       "stop_service": 48, "restart_service": 49, "service_logs": 50}


def root_confirm_settings():
    with root_settings_lock():
        if not (CONFIG / ROLLBACK_NAME).exists():
            raise ProxyError("Нет настроек, ожидающих подтверждения")
        finish_settings()
        return "Настройки подтверждены"


def root_rollback_settings():
    with root_settings_lock():
        return "Настройки восстановлены" if restore_settings() else "Нет ожидающего отката"


def root_input(prompt):
    try:
        return input(prompt).strip().lower()
    except EOFError:
        return ""


def managed_tui(ssh_peer=None, local_console=False):
    """Run the interactive UI without root; privileged actions need confirmation."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ProxyError("Для управления настройками нужен интерактивный терминал")
    argv = ["/usr/sbin/runuser", "--pty", "-u", "proxyterm", "--",
            "/usr/local/bin/proxyterm", "tui", "--managed-session"]
    while True:
        result = subprocess.run(argv, check=False)
        action = next((name for name, code in SETTINGS_EXIT_CODES.items()
                       if code == result.returncode), None)
        if action is None:
            return result.returncode
        try:
            if action == "apply_settings":
                base, draft = root_draft(pwd.getpwnam("proxyterm").pw_uid)
                if base != settings():
                    raise ProxyError("Черновик устарел — заново откройте настройки")
                print("\nПроверенные изменения:")
                for key in SETTINGS_DEFAULTS:
                    if draft[key] != base[key]:
                        print(f"  {key}: {base[key]} → {draft[key]}")
                if draft["network_mode"] == "tun":
                    print("TUN меняет маршруты хоста. Нужен запасной доступ к консоли.")
                if draft["send_hwid"] and not base["send_hwid"]:
                    print("X-HWID: провайдер получит постоянный ID установки. Перенаправления запрещены.")
                if draft["allow_lan"]:
                    print("LAN: доступ без пароля, только из разрешённых подсетей.")
                if root_input("Применить настройки? [y/N] ") in ("y", "yes", "д", "да"):
                    print(apply_settings(ssh_peer, local_console, expected_draft=(base, draft)))
                else:
                    print("Применение отменено; изменения сохранены")
            elif action == "confirm_settings":
                if root_input("Проверили SSH и сервисы? Отключить автооткат TUN? [y/N] ") in ("y", "yes", "д", "да"):
                    print(root_confirm_settings())
                else:
                    print("Автоматический откат остаётся активным")
            elif action == "rollback_settings":
                if root_input("Восстановить предыдущие настройки? [y/N] ") in ("y", "yes", "д", "да"):
                    print(root_rollback_settings())
            elif action in ("toggle_autostart", "toggle_auto_update"):
                unit = CORE_UNIT if action == "toggle_autostart" else UPDATE_TIMER
                expected = unit_state(unit)
                if expected["enabled"] not in ("enabled", "disabled", "enabled-runtime"):
                    raise ProxyError("Не удалось определить доступное состояние автозапуска")
                enabled = expected["enabled"] != "enabled"
                if unit == UPDATE_TIMER and expected["active"] == "active" and expected["enabled"] != "enabled":
                    enabled = False
                title = "автозапуск службы" if action == "toggle_autostart" else "автообновление подписки"
                if root_input(f"{'Включить' if enabled else 'Выключить'} {title}? [y/N] ") in ("y", "yes", "д", "да"):
                    print(change_autostart(unit, expected, enabled))
            elif action in ("start_service", "stop_service", "restart_service"):
                verb = {"start_service": "start", "stop_service": "stop", "restart_service": "restart"}[action]
                title = {"start": "Запустить", "stop": "Остановить", "restart": "Перезапустить"}[verb]
                if root_input(f"{title} службу ProxyTerm? [y/N] ") in ("y", "yes", "д", "да"):
                    print(control_service(verb, ssh_peer, local_console))
            elif action == "service_logs":
                logs = subprocess.run(["/usr/bin/journalctl", "-u", CORE_UNIT, "-u", UPDATE_UNIT,
                                       "-n", "100", "--no-pager"], check=True,
                                      stdout=subprocess.PIPE, text=True, errors="replace", timeout=10)
                for entry in logs.stdout.splitlines():
                    print(redact_log(entry))
        except ProxyError as err:
            print(f"ProxyTerm: {err}", file=sys.stderr)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            print("ProxyTerm: ошибка применения настроек; проверьте службу и таймер отката", file=sys.stderr)
        root_input("Enter — вернуться в приложение ")
        argv = [arg for arg in argv if arg not in ("--settings-page", "--diagnostics-page")]
        argv.append("--diagnostics-page" if action == "service_logs" else "--settings-page")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=VERSION)
    sub = parser.add_subparsers(dest="command")
    for action in ("status", "nodes", "auto", "update", "recover", "check", "connect", "disconnect", "logs"):
        sub.add_parser(action)
    route = sub.add_parser("route", help="проверить HTTPS через оба порта")
    route.add_argument("domain")
    route.add_argument("--compare-direct", action="store_true",
                       help="также выполнить запрос без прокси, раскрывая IP")
    tui_parser = sub.add_parser("tui")
    tui_access = tui_parser.add_mutually_exclusive_group()
    tui_access.add_argument("--ssh-peer")
    tui_access.add_argument("--local-console", action="store_true")
    tui_parser.add_argument("--managed-session", action="store_true", help=argparse.SUPPRESS)
    tui_parser.add_argument("--settings-page", action="store_true", help=argparse.SUPPRESS)
    tui_parser.add_argument("--diagnostics-page", action="store_true", help=argparse.SUPPRESS)
    for action in ("select", "test"):
        sub.add_parser(action).add_argument("name")
    apply_parser = sub.add_parser("apply-settings")
    access = apply_parser.add_mutually_exclusive_group()
    access.add_argument("--ssh-peer")
    access.add_argument("--local-console", action="store_true")
    sub.add_parser("confirm-settings")
    sub.add_parser("rollback-settings")
    seed = sub.add_parser("validate")
    seed.add_argument("file", type=Path)
    seed.add_argument("--url-file", type=Path)
    args = parser.parse_args()
    action = args.command or "tui"
    try:
        if action == "validate":
            count = len(normalized_subscription(args.file.read_bytes()).splitlines())
            if args.url_file:
                subscription_url(args.url_file)
            print(f"Validated {count} share URIs")
            return 0
        if action in ("apply-settings", "confirm-settings", "rollback-settings"):
            if os.geteuid() != 0:
                raise ProxyError("Применение настроек требует sudo")
            try:
                if action == "apply-settings":
                    print(apply_settings(args.ssh_peer, args.local_console))
                elif action == "rollback-settings":
                    print(root_rollback_settings())
                else:
                    print(root_confirm_settings())
                return 0
            except subprocess.SubprocessError:
                raise ProxyError("Ошибка systemd или проверки ядра; проверьте состояние службы") from None
        if action == "tui":
            if os.geteuid() == 0:
                return managed_tui(getattr(args, "ssh_peer", None), getattr(args, "local_console", False))
            return curses.wrapper(tui, getattr(args, "managed_session", False),
                                  getattr(args, "settings_page", False),
                                  getattr(args, "diagnostics_page", False)) or 0
        if os.geteuid() == 0:
            raise ProxyError("Run as the proxyterm service user, not root")
        if action == "logs":
            follow_logs()
        elif action == "status":
            print_status()
        elif action == "check":
            return print_check()
        elif action == "route":
            lines, ok = route_report(args.domain, args.compare_direct)
            print("\n".join(lines))
            return 0 if ok else 1
        elif action == "nodes":
            for node in provider_nodes():
                print(f"{clean(node.get('type', '?')):12} {node_delay(node):10} {clean(node['name'])}")
        elif action == "connect":
            print(resume_proxy())
        elif action == "disconnect":
            print(pause_proxy())
        elif action == "auto":
            select(AUTO)
        elif action == "select":
            select(args.name)
        elif action == "test":
            print(f"{test_node(args.name)} ms")
        elif action == "update":
            print(update_subscription())
        elif action == "recover":
            with update_lock(blocking=True):
                if restore_pending(reload=False):
                    print("Recovered previous subscription")
        return 0
    except ProxyError as err:
        print(f"ProxyTerm: {err}", file=sys.stderr)
        return 1
    except (OSError, ValueError, curses.error, KeyError):
        print("ProxyTerm: local configuration or terminal error", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
