"""Per-user Windows LAN proxy, with conditional, crash-safe recovery.

The desktop application holds its per-user instance lock across recover, enable
and restore. No RAS, WinHTTP, firewall, service or routing changes are made.
"""
from __future__ import annotations

import ctypes as c
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import tempfile
import uuid


class SystemProxyError(Exception):
    """Only operator-safe messages. Never include proxy settings or PAC URLs."""

    def __init__(self, message, *, retryable=True):
        self.retryable = retryable
        super().__init__(message)


@dataclass(frozen=True)
class _Settings:
    flags: int
    server: str
    bypass: str
    pac: str

    def __post_init__(self):
        if type(self.flags) is not int or not 0 <= self.flags <= 0xffffffff:
            raise ValueError
        for text in (self.server, self.bypass, self.pac):
            if not isinstance(text, str) or "\0" in text:
                raise ValueError


def _target(port):
    if type(port) is not int or not 1024 <= port <= 65535:
        raise SystemProxyError("Укажите порт HTTP от 1024 до 65535.")
    # PROXY_TYPE_DIRECT | PROXY_TYPE_PROXY. Neither auto-detect nor PAC is active.
    return _Settings(3, f"127.0.0.1:{port}", "localhost;127.*;[::1];<local>", "")


# wininet.h: INTERNET_PER_CONN_OPTIONW and INTERNET_PER_CONN_OPTION_LISTW.
# Preserve native pointer alignment on both 32- and 64-bit Windows.
DWORD = c.c_uint32
PTR = c.c_void_p
FLAGS, SERVER, BYPASS, PAC, FLAGS_UI = 1, 2, 3, 4, 10
PER_CONNECTION, SETTINGS_CHANGED, REFRESH = 75, 39, 37


class _Value(c.Union):
    _fields_ = [("number", DWORD), ("pointer", PTR), ("filetime", DWORD * 2)]


class _Option(c.Structure):
    _fields_ = [("key", DWORD), ("value", _Value)]


class _Options(c.Structure):
    _fields_ = [("size", DWORD), ("connection", PTR), ("count", DWORD),
                ("error", DWORD), ("items", c.POINTER(_Option))]


class _Blob(c.Structure):
    _fields_ = [("length", DWORD), ("data", PTR)]


class _WinInet:
    def __init__(self):
        self.internet = c.WinDLL("wininet.dll", use_last_error=True)
        self.kernel = c.WinDLL("kernel32.dll", use_last_error=True)
        self.crypt = c.WinDLL("crypt32.dll", use_last_error=True)
        self.query = self.internet.InternetQueryOptionW
        self.query.argtypes = [PTR, DWORD, PTR, c.POINTER(DWORD)]
        self.apply = self.internet.InternetSetOptionW
        self.apply.argtypes = [PTR, DWORD, PTR, DWORD]
        for free in (self.kernel.GlobalFree, self.kernel.LocalFree):
            free.argtypes, free.restype = [PTR], PTR
        for function in (self.crypt.CryptProtectData, self.crypt.CryptUnprotectData):
            function.argtypes = [c.POINTER(_Blob), PTR, PTR, PTR, PTR, DWORD, c.POINTER(_Blob)]

    def protect(self, data, *, decrypt=False):
        # DPAPI user scope, CRYPTPROTECT_UI_FORBIDDEN. No plaintext on disk.
        function = self.crypt.CryptUnprotectData if decrypt else self.crypt.CryptProtectData
        buf = c.create_string_buffer(data)
        source = _Blob(len(data), c.cast(buf, PTR))
        output = _Blob()
        if not function(c.byref(source), None, None, None, None, 1, c.byref(output)):
            raise OSError
        try:
            return c.string_at(output.data, output.length)
        finally:
            self.kernel.LocalFree(output.data)

    @staticmethod
    def _options(flags):
        # NULL connection selects LAN, without enumerating any dial-up or VPN connections.
        entries = (_Option * 4)()
        for item, key in zip(entries, (flags, SERVER, BYPASS, PAC)):
            item.key = key
        return _Options(c.sizeof(_Options), None, len(entries), 0, entries)

    def read(self, flags=FLAGS_UI):
        options = self._options(flags)
        size = DWORD(options.size)
        try:
            if not self.query(None, PER_CONNECTION, c.byref(options), c.byref(size)):
                # Older WinINet versions don't support the UI auto-detect flag.
                if flags == FLAGS_UI and c.get_last_error() in (50, 87, 12009):
                    return self.read(FLAGS)
                raise OSError
            fields = []
            for index in (1, 2, 3):
                pointer = options.items[index].value.pointer
                fields.append(c.wstring_at(pointer) if pointer else "")
            return _Settings(options.items[0].value.number, *fields)
        finally:
            # WinINet allocates each string returned by InternetQueryOptionW.
            for index in (1, 2, 3):
                pointer = options.items[index].value.pointer
                if pointer:
                    self.kernel.GlobalFree(pointer)

    def write(self, snapshot):
        import winreg

        # Do not use the machine-wide settings even if an administrator runs the app.
        key = r"Software\Policies\Microsoft\Windows\CurrentVersion\Internet Settings"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as policy:
                if winreg.QueryValueEx(policy, "ProxySettingsPerUser")[0] == 0:
                    raise SystemProxyError("Политика Windows разрешает только общие настройки прокси.")
        except FileNotFoundError:
            pass
        options = self._options(FLAGS)
        options.items[0].value.number = snapshot.flags
        buffers = [c.create_unicode_buffer(s) for s in (snapshot.server, snapshot.bypass, snapshot.pac)]
        for index, value in enumerate(buffers, 1):
            options.items[index].value.pointer = c.cast(value, PTR)
        if not self.apply(None, PER_CONNECTION, c.byref(options), options.size):
            raise OSError

    def refresh(self):
        for key in (SETTINGS_CHANGED, REFRESH):
            if not self.apply(None, key, None, 0):
                raise OSError


class SystemProxy:
    def __init__(self, base, *, backend=None):
        self.path = Path(base) / "system-proxy.dpapi"
        self._backend = backend
        self.supported = backend is not None or os.name == "nt"

    @property
    def _api(self):
        if self._backend is None:
            try:
                self._backend = _WinInet()
            except (OSError, AttributeError):
                raise SystemProxyError("Не удалось загрузить компоненты Windows для прокси.") from None
        return self._backend

    def _snapshot(self):
        try:
            return self._api.read()
        except (OSError, ValueError):
            raise SystemProxyError("Не удалось прочитать настройки прокси Windows.") from None

    def _load(self):
        if not self.supported:
            return None
        try:
            with self.path.open("rb") as stream:
                data = stream.read(1024 * 1024 + 1)
        except FileNotFoundError:
            return None
        except OSError:
            raise SystemProxyError("Не удалось прочитать резервную копию настроек прокси.") from None
        try:
            if not data or len(data) > 1024 * 1024:
                raise ValueError
            record = json.loads(self._api.protect(data, decrypt=True))
            if record["version"] != 1:
                raise ValueError
            return _Settings(**record["previous"]), _target(record["port"])
        except (KeyError, TypeError, ValueError, OSError, SystemProxyError):
            raise SystemProxyError("Не удалось проверить резервную копию. Проверьте прокси Windows.") from None

    def _save(self, previous, port):
        try:
            record = json.dumps({"version": 1, "previous": asdict(previous), "port": port})
            encrypted = self._api.protect(record.encode("ascii"))
            if not encrypted or len(encrypted) > 1024 * 1024:
                raise ValueError
            self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            fd, filename = tempfile.mkstemp(dir=self.path.parent)
            temp = Path(filename)
            try:
                with os.fdopen(fd, "wb") as file:
                    if file.write(encrypted) != len(encrypted):
                        raise OSError
                    file.flush()
                    os.fsync(file.fileno())
                if temp.stat().st_size != len(encrypted):
                    raise OSError
                # Atomic publish without replacing a concurrent owner's journal.
                os.link(temp, self.path)
            finally:
                temp.unlink(missing_ok=True)
        except FileExistsError:
            raise SystemProxyError("Уже есть сеанс управления прокси. Сначала восстановите настройки.") from None
        except (ValueError, OSError):
            raise SystemProxyError("Не удалось сохранить настройки. Системный прокси не изменён.") from None

    def _discard(self):
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            raise SystemProxyError("Не удалось удалить резервную копию настроек прокси.") from None

    def _external_change(self, current, target, *, archive=False):
        endpoints = {part.rsplit("=", 1)[-1].lower().removeprefix("http://")
                     for part in re.split(r"[;\s]+", current.server)}
        if target.server in endpoints and current.flags & 2:
            raise SystemProxyError("Изменены настройки Windows, но адрес ProxyTerm ещё используется. "
                                   "Проверьте системный прокси и отключите его вручную.")
        if archive:
            try:
                self.path.rename(self.path.with_name(f"system-proxy-review-{uuid.uuid4().hex}.dpapi"))
            except OSError:
                raise SystemProxyError("Не удалось перенести резервную копию. Проверьте прокси Windows.") from None
            raise SystemProxyError("Часть настроек могла измениться. Проверьте прокси Windows вручную. "
                                   "Зашифрованная резервная копия сохранена.", retryable=False)
        self._discard()
        raise SystemProxyError("Настройки изменились вне ProxyTerm. Оставлены текущие настройки Windows.",
                               retryable=False)

    def active(self):
        saved = self._load()
        return saved is not None and self._snapshot() == saved[1]

    def enable(self, port):
        if not self.supported:
            raise SystemProxyError("Системный прокси доступен только в Windows.")
        target = _target(port)
        previous = self._snapshot()
        self._save(previous, port)
        current = self._snapshot()
        if current != previous:
            self._external_change(current, target)
        try:
            self._api.write(target)
            self._api.refresh()
            if self._snapshot() != target:
                raise SystemProxyError("Windows не применила запрошенные настройки прокси.")
        except (OSError, SystemProxyError):
            # A failed WinINet call can still have changed the connection.
            self._restore(archive_conflict=True)
            raise SystemProxyError("Не удалось включить прокси Windows. Восстановлены прежние настройки.") from None
        return True

    def restore(self):
        return self._restore(archive_conflict=False)

    def _restore(self, *, archive_conflict):
        saved = self._load()
        if saved is None:
            return False
        previous, target = saved
        current = self._snapshot()
        if current not in (previous, target):
            self._external_change(current, target, archive=archive_conflict)
        try:
            if current != previous:
                self._api.write(previous)
            self._api.refresh()
            current = self._snapshot()
        except OSError:
            raise SystemProxyError("Не удалось восстановить прокси Windows. Повторите попытку.") from None
        if current == previous:
            self._discard()
            return True
        if current != target:
            self._external_change(current, target, archive=True)
        raise SystemProxyError("Прокси Windows ещё включён. Повторите восстановление.")

    def recover(self):
        return self.restore()
