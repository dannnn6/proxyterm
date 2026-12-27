"""Private, per-user Mihomo lifecycle for ProxyTerm Desktop."""
from __future__ import annotations

import base64
import binascii
import concurrent.futures
import contextlib
import gzip
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import socket
import subprocess
import tempfile
import time
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
import zipfile

from system_proxy import SystemProxy, SystemProxyError


VERSION = "0.7.4"
CORE = "v1.19.36"
REPO = "MetaCubeX/mihomo"
MAX_PROFILE = 2 * 1024 * 1024
MAX_ARCHIVE = 64 * 1024 * 1024
MAX_CORE = 128 * 1024 * 1024
TEST_URL = "https://www.google.com/generate_204"
IP_URL = "https://api64.ipify.org"
LINUX_SHA = "5777e4707c64d3b49767509e052783345353d676df04652c50ac4795526f2f0d"
PROTO = {"ss", "vmess", "vless", "trojan", "hysteria2", "hy2", "tuic"}
CRYPT5_HINT = ("Crypt5 не поддерживается. Попросите у провайдера обычную HTTPS-ссылку "
               "на подписку или файл со списком URI. Профиль не изменён.")
WINDOWS = os.name == "nt"
OPTIONS = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}


class ClientError(Exception):
    """Text safe to present in a notification."""


def state_path():
    if WINDOWS:
        return Path(os.environ["LOCALAPPDATA"]) / "ProxyTerm"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "proxyterm-desktop"


def write_atomic(path, data, mode=0o600):
    fd, filename = tempfile.mkstemp(dir=path.parent, prefix=".new-")
    temp = Path(filename)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temp.chmod(mode)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def valid_url(url):
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or len(url) > 8192
                or any(ord(c) < 33 or ord(c) == 127 or c in '\\"' for c in url)):
            raise ValueError
        _ = parsed.port
        return parsed
    except ValueError:
        raise ClientError("Нужна обычная HTTPS-ссылка без логина и пароля.") from None


class SecureRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        valid_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, limit, timeout=30):
    valid_url(url)
    opener = build_opener(ProxyHandler({}), SecureRedirect())
    request = Request(url, headers={"User-Agent": f"ProxyTerm/{VERSION}"})
    try:
        with opener.open(request, timeout=timeout) as response:
            data = response.read(limit + 1)
    except ClientError:
        raise
    except Exception as error:
        status = getattr(error, "code", None)
        reason = f"HTTP {status}" if isinstance(status, int) else "проверьте доступ к сети"
        raise ClientError(f"Ошибка загрузки · {reason}.") from None
    if not data or len(data) > limit:
        raise ClientError("Файл пуст или превышает ограничение размера.")
    return data


def decode_links(data):
    if not data or len(data) > MAX_PROFILE:
        raise ClientError("Размер профиля должен быть от 1 байта до 2 МиБ.")
    try:
        if b"://" not in data:
            data = b"".join(data.split())
            data = base64.b64decode(data + b"=" * (-len(data) % 4), altchars=b"-_", validate=True)
        text = data.decode("utf-8-sig")
    except (UnicodeError, ValueError, binascii.Error):
        raise ClientError("Профиль должен содержать ссылки на узлы или Base64.") from None
    links = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "happ://routing/")):
            continue
        if line.lower().startswith(("crypt5://", "happ://crypt5/")):
            raise ClientError(CRYPT5_HINT)
        scheme, sep, body = line.partition("://")
        if (scheme.lower() not in PROTO or not sep or not body
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in line)):
            raise ClientError("Неподдерживаемый формат. Нужен список ссылок на серверы.")
        links.append(line)
    if not 1 <= len(links) <= 256:
        raise ClientError("Профиль должен содержать от 1 до 256 узлов.")
    return links


def label(index, link):
    scheme, _, body = link.partition("://")
    fragment = unquote(body.partition("#")[2]).split("?", 1)[0].strip()
    if not fragment and scheme.lower() == "vmess":
        try:
            entry = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            fragment = str(entry.get("ps", "")).split("?", 1)[0]
        except (ValueError, AttributeError, binascii.Error):
            pass
    safe = "".join(ch for ch in fragment if ch.isprintable())[:76]
    if "://" in safe or "@" in safe or re.search(r"[A-Za-z0-9_=-]{32,}", safe):
        safe = ""
    return f"{index + 1:02}   {scheme.upper()}    {safe or 'Сервер'}"


def get_asset(metadata, windows):
    target = "windows" if windows else "linux"
    ext = "zip" if windows else "gz"
    name = f"mihomo-{target}-amd64-v1-{CORE}.{ext}"
    if metadata.get("tag_name") == CORE:
        for asset in metadata.get("assets", []):
            if asset.get("name") == name:
                digest = asset.get("digest") or ""
                if (re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
                        and (windows or digest == "sha256:" + LINUX_SHA)):
                    return f"https://github.com/{REPO}/releases/download/{CORE}/{name}", digest[7:]
    raise ClientError("В официальном выпуске не найдено ядро с подходящей контрольной суммой.")


def unpack(blob, digest, windows):
    if hashlib.sha256(blob).hexdigest() != digest:
        raise ClientError("SHA-256 не совпадает. Запуск ядра отменён.")
    try:
        if windows:
            with zipfile.ZipFile(io.BytesIO(blob)) as archive:
                files = [f for f in archive.infolist() if f.filename.lower().endswith(".exe")]
                if len(files) != 1 or files[0].file_size > MAX_CORE:
                    raise ValueError
                with archive.open(files[0]) as source:
                    executable = source.read(MAX_CORE + 1)
        else:
            with gzip.GzipFile(fileobj=io.BytesIO(blob)) as source:
                executable = source.read(MAX_CORE + 1)
        if len(executable) > MAX_CORE or not executable.startswith(b"MZ" if windows else b"\x7fELF"):
            raise ValueError
        return executable
    except (ValueError, OSError, EOFError, zipfile.BadZipFile):
        raise ClientError("Архив ядра не читается.") from None


def ports(socks, http):
    try:
        values = (int(socks), int(http))
        if values[0] == values[1] or not all(1024 <= p <= 65535 for p in values):
            raise ValueError
        return values
    except (ValueError, TypeError):
        raise ClientError("Укажите два разных порта от 1024 до 65535.") from None


def config(pair):
    return {
        "socks-port": pair[0], "port": pair[1], "allow-lan": False, "mode": "rule",
        "log-level": "error", "tun": {"enable": False},
        "proxy-providers": {"desktop": {"type": "file", "path": "./nodes.txt"}},
        "proxy-groups": [{"name": "PT-AUTO", "type": "url-test", "use": ["desktop"],
                          "url": TEST_URL, "interval": 300, "lazy": False, "empty-fallback": "REJECT"}],
        "rules": ["MATCH,PT-AUTO"],
    }


def curl_command(protocol, port):
    binary = Path(os.environ["SystemRoot"]) / "System32/curl.exe" if WINDOWS else Path("/usr/bin/curl")
    return [str(binary), "--disable", "--noproxy", "", "--proxy", f"{protocol}://127.0.0.1:{port}",
            "--proto", "=https", "--max-time", "10", "--silent"]


def probe(protocol, port):
    command = curl_command(protocol, port) + ["--output", os.devnull,
                                              "--write-out", "%{http_code} %{time_total}", TEST_URL]
    try:
        proc = subprocess.run(command, capture_output=True, timeout=13, check=False, **OPTIONS)
        code, elapsed = proc.stdout.decode("ascii").split()
        if proc.returncode:
            return f"curl {proc.returncode}"
        return f"HTTP {int(code)} · {round(float(elapsed) * 1000)} мс"
    except (OSError, ValueError, subprocess.SubprocessError):
        return "Проверьте curl"


def egress_ip(protocol, port):
    """Request only via the specified local proxy. Never return arbitrary server text."""
    command = curl_command(protocol, port) + ["--fail", "--max-filesize", "64",
                                             "--write-out", "\n%{http_code}", IP_URL]
    try:
        proc = subprocess.run(command, capture_output=True, timeout=13, check=False, **OPTIONS)
        body, _, code = proc.stdout.rpartition(b"\n")
        if proc.returncode or code != b"200" or len(body) > 64 or b"%" in body:
            return None
        ip = ipaddress.ip_address(body.decode("ascii").strip())
        if ip.is_global and not ip.is_multicast and not ip.is_reserved:
            return str(ip)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


@contextlib.contextmanager
def instance_lock(base):
    """Only one Windows process may claim or recover this user's proxy settings."""
    if not WINDOWS:
        yield
        return
    import msvcrt
    with (base / "desktop.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise ClientError("ProxyTerm уже открыт или файл блокировки недоступен.") from None
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


class Engine:
    """One local child process. No remote control sockets or privileged operations."""

    def __init__(self, base=None):
        self.base = base or state_path()
        self.base.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not WINDOWS:
            self.base.chmod(0o700)
        self.core = self.base / ("mihomo-" + CORE + (".exe" if WINDOWS else ""))
        self.profile = self.base / "profile.txt"
        self.prefs = self.base / "ports.json"
        self.process = None
        self.session = None
        self.system = SystemProxy(self.base)
        self.managed = False
        self.links = []
        self.pair = (28082, 28083)
        with contextlib.suppress(ClientError, OSError, ValueError, TypeError):
            self.pair = ports(*json.loads(self.prefs.read_text()))
        with contextlib.suppress(ClientError, OSError):
            self.links = decode_links(self.profile.read_bytes())

    @property
    def running(self):
        return self.process is not None and self.process.poll() is None

    def install(self):
        if platform.machine().lower() not in ("amd64", "x86_64"):
            raise ClientError("Для этой сборки нужен процессор x86-64.")
        if WINDOWS:
            metadata = json.loads(fetch(f"https://api.github.com/repos/{REPO}/releases/tags/{CORE}", 2**21))
            url, digest = get_asset(metadata, True)
        else:
            # The Linux archive already has a trusted pinned SHA-256.
            # Download it without consuming the unauthenticated GitHub API quota.
            url = f"https://github.com/{REPO}/releases/download/{CORE}/mihomo-linux-amd64-v1-{CORE}.gz"
            digest = LINUX_SHA
        executable = unpack(fetch(url, MAX_ARCHIVE, 90), digest, WINDOWS)
        write_atomic(self.core, executable, 0o700)
        return "Ядро установлено"

    def import_profile(self, source, kind):
        if self.running:
            raise ClientError("Сначала отключите прокси.")
        if kind == "file":
            with Path(source).open("rb") as stream:
                raw = stream.read(MAX_PROFILE + 1)
        elif source.lower().startswith("https://"):
            raw = fetch(source, MAX_PROFILE)
        else:
            raw = source.encode()
        values = decode_links(raw)
        write_atomic(self.profile, ("\n".join(values) + "\n").encode())
        self.links = values
        return f"Импортировано узлов · {len(values)}"

    def start(self, pair, index, use_system=False):
        if self.running:
            raise ClientError("Прокси уже запущен.")
        self.stop()
        if not self.core.is_file():
            raise ClientError("Сначала установите ядро Mihomo.")
        if not self.links or not -1 <= index < len(self.links):
            raise ClientError("Импортируйте профиль и выберите узел.")
        for port in pair:
            try:
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", port))
            except OSError:
                raise ClientError(f"Порт {port} занят или недоступен.") from None
        nodes = self.links if index == -1 else [self.links[index]]
        self.session = tempfile.TemporaryDirectory(dir=self.base, prefix="run-")
        folder = Path(self.session.name)
        try:
            write_atomic(folder / "nodes.txt", ("\n".join(nodes) + "\n").encode())
            write_atomic(folder / "config.yaml", json.dumps(config(pair)).encode())
            self.process = subprocess.Popen(
                [str(self.core), "-d", str(folder), "-f", str(folder / "config.yaml")],
                cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **OPTIONS)
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                if not self.running:
                    raise ClientError("Ядро остановилось. Проверьте профиль и порты.")
                try:
                    for port in pair:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                            pass
                except OSError:
                    time.sleep(0.10)
                    continue
                self.pair = pair
                checks = self.check()
                if use_system:
                    if not self.running or not all(item.startswith("HTTP 204 ") for item in checks):
                        raise ClientError("Проверка HTTPS не пройдена. Системный прокси Windows не включён.")
                    self.managed = True
                    self.system.enable(pair[1])
                    if not self.system.active() or not self.running:
                        raise ClientError("Не удалось подтвердить системный прокси Windows.")
                write_atomic(self.prefs, json.dumps(pair).encode())
                return checks
            raise ClientError("Порты не открылись за 8 секунд.")
        except Exception:
            self.stop()
            raise

    def check(self):
        if not self.running:
            raise ClientError("Запустите локальный прокси.")
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            return tuple(pool.map(probe, ("socks5h", "http"), self.pair))

    def check_ips(self):
        if not self.running:
            raise ClientError("Запустите локальный прокси.")
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            return tuple(pool.map(egress_ip, ("socks5h", "http"), self.pair))

    def stop(self, force=False):
        warning = None
        if self.managed:
            try:
                self.system.restore()
            except SystemProxyError as error:
                if error.retryable and not force:
                    raise
                warning = error
            self.managed = False
        if self.running:
            with contextlib.suppress(ProcessLookupError):
                self.process.terminate()
            try:
                self.process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=4)
        self.process = None
        if self.session:
            self.session.cleanup()
            self.session = None
        if warning and not force:
            raise warning
        return "Прокси остановлен"
