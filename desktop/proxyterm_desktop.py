"""ProxyTerm Desktop • per-user Linux and Windows proxy client."""
from __future__ import annotations

import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from engine import CORE, CRYPT5_HINT, VERSION, WINDOWS, ClientError, Engine, instance_lock, label, ports
from system_proxy import SystemProxyError


BG = "#101722"
PANEL = "#192333"
ENTRY = "#0e1621"
EDGE = "#304159"
TEXT = "#eef5fd"
MUTED = "#a9bad0"
MINT = "#5ce1bb"
YELLOW = "#f4c578"
ERROR = "#ff9e95"
FONT = "Segoe UI" if WINDOWS else "DejaVu Sans"
MONO = "Consolas" if WINDOWS else "DejaVu Sans Mono"
SYSTEM_MODE = "Системный прокси Windows"
LOCAL_MODE = "Ручной прокси приложений"


def frame(parent, color=PANEL):
    return tk.Frame(parent, bg=color, highlightthickness=0, borderwidth=0)


def caption(parent, text, size=10, *, color=TEXT, bold=False, mono=False):
    return tk.Label(parent, text=text, anchor="w", bg=parent["bg"], fg=color,
                    font=(MONO if mono else FONT, size, "bold" if bold else "normal"),
                    padx=0, pady=0, justify="left")


def button(parent, text, command, primary=False):
    color = MINT if primary else EDGE
    return tk.Button(parent, text=text, command=command, font=(FONT, 10, "bold"),
                     relief="flat", borderwidth=0, cursor="hand2", padx=13, pady=9,
                     bg=color, activebackground="#83efd3" if primary else "#465c78",
                     activeforeground=BG if primary else TEXT,
                     fg=BG if primary else TEXT, disabledforeground="#71849d")


def field(parent, token=False):
    widget = tk.Entry(parent, bg=ENTRY, fg=TEXT, relief="flat", bd=7, width=9,
                      font=(MONO, 11), insertbackground=MINT, show="•" if token else "",
                      disabledbackground=ENTRY, disabledforeground=MUTED,
                      highlightthickness=1, highlightbackground=EDGE, highlightcolor=MINT)
    widget.bind("<Control-a>", lambda event: event.widget.selection_range(0, "end"))
    return widget


class Desktop:
    def __init__(self, root, engine):
        self.root = root
        self.engine = engine
        self.busy = False
        self.closing = False
        self.events = queue.SimpleQueue()
        self.failed_child = None
        self.verified = 0
        self.next_system_check = 0
        self.root.title("ProxyTerm Desktop")
        # PyInstaller and the DEB install this file beside the entry point.
        self.icon = tk.PhotoImage(master=root, file=str(Path(__file__).with_name("proxyterm-desktop.png")))
        self.header_icon = self.icon.subsample(3)
        root.iconphoto(True, self.icon, self.header_icon, self.icon.subsample(6))
        self.root.configure(bg=BG)
        self.root.geometry("1020x700")
        self.root.minsize(910, 660)
        self.root.protocol("WM_DELETE_WINDOW", self.exit)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground=ENTRY, background=EDGE, foreground=TEXT,
                        arrowcolor=MINT, bordercolor=EDGE, lightcolor=EDGE, darkcolor=EDGE,
                        selectbackground=ENTRY, selectforeground=TEXT, padding=8)
        style.map("TCombobox", fieldbackground=[("readonly", ENTRY), ("disabled", ENTRY)],
                  foreground=[("disabled", MUTED), ("readonly", TEXT)])
        root.option_add("*TCombobox*Listbox.background", ENTRY)
        root.option_add("*TCombobox*Listbox.foreground", TEXT)
        root.option_add("*TCombobox*Listbox.selectBackground", EDGE)
        root.option_add("*TCombobox*Listbox.font", (FONT, 10))

        body = frame(root, BG)
        body.pack(fill="both", expand=True, padx=24, pady=16)
        header = frame(body, BG)
        header.pack(fill="x", pady=(0, 12))
        self.logo = tk.Label(header, image=self.header_icon, bg=BG, bd=0, highlightthickness=0)
        self.logo.pack(side="left", padx=(0, 10))
        caption(header, "ProxyTerm", 19, bold=True).pack(side="left")
        caption(header, "  /  Desktop", 13, color=MUTED).pack(side="left", pady=(6, 0))
        caption(header, f"v{VERSION}", 10, color=MUTED, mono=True).pack(side="right")
        self.mode = ttk.Combobox(header, state="readonly", font=(FONT, 10), width=29,
                                 values=(SYSTEM_MODE, LOCAL_MODE) if WINDOWS else (LOCAL_MODE,))
        self.mode.pack(side="right", padx=12)
        self.mode.current(0)
        self.mode.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        caption(header, "Режим", color=MUTED).pack(side="right")

        hero = frame(body, "#183441")
        hero.pack(fill="x")
        self.toggle = button(hero, "Подключить", self.toggle_core, primary=True)
        self.toggle.pack(side="right", padx=22, ipadx=16, ipady=5)
        self.status = caption(hero, "Отключено", 17, bold=True)
        self.status.pack(anchor="w", padx=21, pady=(13, 5))
        self.detail = caption(hero, "", color=MUTED)
        self.detail.configure(wraplength=575)
        self.detail.pack(anchor="w", padx=21, pady=(0, 13))

        area = frame(body, BG)
        area.pack(fill="both", expand=True, pady=12)
        area.grid_columnconfigure(0, weight=1, uniform="column")
        area.grid_columnconfigure(1, weight=1, uniform="column")
        area.grid_rowconfigure(0, weight=1)
        left = frame(area)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        right = frame(area)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        self.build_profile(left)
        self.build_endpoints(right)

        self.note = caption(body, "", color=MUTED)
        # Reserve the notice's height before laying out the expanding cards.
        self.note.pack(before=area, side="bottom", anchor="w", fill="x")
        self.note.configure(wraplength=840)
        body.bind("<Configure>", lambda event: self.note.configure(wraplength=max(1, event.width - 6)))
        self.populate()
        self.refresh()
        self.tell("Установите Mihomo и импортируйте профиль." if not engine.core.is_file()
                  else "Проверка соединения выполняется при каждом запуске.")
        self.root.after(150, self.tick)

    def recover_proxy(self):
        """Only for a real session after acquiring the instance lock."""
        try:
            if self.engine.system.recover():
                self.tell("Восстановлены настройки прокси Windows после предыдущего запуска.", YELLOW)
        except SystemProxyError as error:
            if error.retryable:
                self.mode.configure(values=(LOCAL_MODE,))
                self.mode.current(0)
                self.refresh()
                self.tell(f"{error} Доступен ручной режим. Проверьте прокси Windows и перезапустите ProxyTerm.", ERROR)
            else:
                self.tell(str(error), YELLOW)

    def build_profile(self, parent):
        card = frame(parent)
        card.pack(fill="both", expand=True, padx=20, pady=18)
        caption(card, "Подписка", 14, bold=True).pack(anchor="w")
        caption(card, "HTTPS-ссылка или URI узла · без Crypt5", color=MUTED).pack(anchor="w", pady=(16, 7))
        self.input = field(card, token=True)
        self.input.pack(fill="x", ipady=3)
        self.input.bind("<Return>", lambda _: self.import_link())
        actions = frame(card)
        actions.pack(fill="x", pady=10)
        self.add = button(actions, "Импортировать", self.import_link)
        self.add.pack(side="left", fill="x", expand=True, padx=(0, 7))
        self.load = button(actions, "Из файла", self.import_file)
        self.load.pack(side="left")
        self.count = caption(card, "Сервер", color=MUTED)
        self.count.pack(anchor="w", pady=(8, 7))
        self.node = ttk.Combobox(card, state="readonly", font=(FONT, 10), width=20, height=10)
        self.node.pack(fill="x")
        bottom = frame(card)
        bottom.pack(side="bottom", fill="x", pady=(9, 0))
        self.core_label = caption(bottom, f"Mihomo {CORE}", 10, mono=True, color=MUTED)
        self.core_label.pack(side="left")
        self.install = button(bottom, "Установить ядро", self.get_core)
        self.install.pack(side="right")

    def build_endpoints(self, parent):
        card = frame(parent)
        card.pack(fill="both", expand=True, padx=20, pady=18)
        caption(card, "Локальные порты", 14, bold=True).pack(anchor="w")
        caption(card, "Адрес для приложений · 127.0.0.1", color=MUTED).pack(anchor="w", pady=(9, 3))
        self.entries = []
        self.results = []
        self.addresses = []
        self.copy_buttons = []
        for i, protocol in enumerate(("SOCKS5", "HTTP")):
            row = frame(card)
            row.pack(fill="x", pady=(5, 0))
            caption(row, protocol, 11, bold=True, mono=True).pack(side="left")
            copy = button(row, "Копировать", lambda n=i: self.copy_endpoint(n))
            copy.pack(side="right")
            value = field(row)
            value.insert(0, str(self.engine.pair[i]))
            value.pack(side="right", padx=9, ipady=2)
            result = caption(card, "Нет проверки", 9, color=MUTED)
            result.pack(anchor="w", pady=(3, 0))
            address = caption(card, "IP не проверен", 9, color=MUTED, mono=True)
            address.pack(anchor="w", pady=(1, 4))
            self.addresses.append(address)
            self.entries.append(value)
            self.results.append(result)
            self.copy_buttons.append(copy)
        actions = frame(card)
        actions.pack(fill="x", pady=(4, 7))
        self.test = button(actions, "Тест HTTPS", lambda: self.run("Проверка HTTPS…", self.engine.check))
        self.test.pack(side="left", fill="x", expand=True, padx=(0, 7))
        self.test_ip = button(actions, "Внешний IP", lambda: self.run("Запрос через оба порта…", self.engine.check_ips))
        self.test_ip.pack(side="left", fill="x", expand=True)
        hint = caption(card, "HTTP 204 проверяет запрос к Google. «Внешний IP» обращается к ipify через каждый порт.", 9, color=MUTED)
        hint.configure(wraplength=340)
        hint.pack(anchor="w")

    def tell(self, text, color=MUTED):
        self.note.config(text=text, fg=color)

    def populate(self):
        names = [label(i, link) for i, link in enumerate(self.engine.links)]
        self.count.config(text=f"Серверы · {len(names)}")
        self.node.configure(values=["Автоматически по задержке", *names])
        self.node.current(0)

    def get_core(self):
        if messagebox.askyesno("Mihomo", f"Скачать {CORE} из MetaCubeX/mihomo на GitHub и проверить SHA-256?"):
            self.run("Загрузка ядра с GitHub…", self.engine.install)

    def import_link(self):
        if self.busy or self.engine.running:
            return
        source = self.input.get().strip()
        self.input.delete(0, "end")
        if not source:
            self.tell("Вставьте HTTPS-ссылку или выберите локальный файл.", YELLOW)
            return
        self.run("Импорт профиля…", self.engine.import_profile, source, "link")

    def import_file(self):
        filename = filedialog.askopenfilename(title="Выберите список URI или Base64")
        if filename:
            self.run("Чтение файла…", self.engine.import_profile, filename, "file")

    def current_ports(self):
        return ports(*(entry.get() for entry in self.entries))

    def copy_endpoint(self, index):
        try:
            port = self.current_ports()[index]
        except ClientError as error:
            self.tell(str(error), ERROR)
            return
        address = f"{('socks5h', 'http')[index]}://127.0.0.1:{port}"
        self.root.clipboard_clear()
        self.root.clipboard_append(address)
        self.tell(f"Скопировано · {address}", MINT)

    def toggle_core(self):
        if self.engine.running or self.engine.managed:
            self.run("Остановка…", self.engine.stop)
            return
        try:
            pair = self.current_ports()
        except ClientError as error:
            self.tell(str(error), ERROR)
            return
        self.run("Запуск ядра и проверка HTTPS…", self.engine.start, pair,
                 self.node.current() - 1, self.mode.get() == SYSTEM_MODE)

    def refresh(self):
        running = self.engine.running
        installed = self.engine.core.is_file()
        pending = self.engine.managed and not running
        locked = self.busy or running or pending
        for widget in [self.input, self.add, self.load, *self.entries]:
            widget.configure(state="disabled" if locked else "normal")
        self.node.config(state="disabled" if locked or not self.engine.links else "readonly")
        self.mode.config(state="disabled" if locked or not WINDOWS else "readonly")
        for action in (self.test, self.test_ip):
            action.config(state="normal" if running and not self.busy else "disabled")
        self.toggle.config(text="Восстановить" if pending else "Отключить" if running else "Подключить",
                           state="normal" if not self.busy and (running or pending or (installed and self.engine.links)) else "disabled")
        self.install.config(state="disabled" if locked else "normal",
                            text="Переустановить" if installed else "Установить ядро")
        self.core_label.config(fg=MINT if installed else MUTED)
        if not running:
            self.verified = 0
            self.status.config(text="Отключено", fg=TEXT)
            self.detail.config(text=("После подключения Windows направит через прокси только совместимые приложения."
                                     if self.mode.get() == SYSTEM_MODE else
                                     "Укажите адрес и порт вручную в настройках браузера или приложения."))
            for result in self.results:
                result.config(text="Нет проверки", fg=MUTED)
            for address in self.addresses:
                address.config(text="IP не проверен", fg=MUTED)
            if pending:
                self.status.config(text="Ядро остановлено", fg=YELLOW)
                self.detail.config(text="Требуется восстановление настроек прокси Windows.")
        else:
            self.show_scope()

    def show_scope(self):
        self.next_system_check = time.monotonic() + 3
        title, detail = "Локальные порты открыты", "Укажите прокси в браузере вручную. Системные настройки не менялись."
        good = self.verified == 2
        if self.engine.managed:
            try:
                if self.engine.system.active():
                    title = "Системный прокси Windows включён"
                    detail = "Только приложения с системными настройками прокси. Это не VPN для всего трафика."
                else:
                    title = "Настройки Windows изменились"
                    detail = "Локальные порты доступны. Проверьте системный прокси и настройки браузера."
                    good = False
            except SystemProxyError as error:
                title, detail, good = "Не удалось проверить прокси Windows", str(error), False
        self.status.config(text=title, fg=MINT if good else YELLOW)
        self.detail.config(text=detail)

    def run(self, description, func, *args):
        if self.busy:
            return
        self.busy = True
        self.tell(description)
        self.refresh()

        def worker():
            try:
                self.events.put((func, func(*args), None))
            except (ClientError, SystemProxyError) as error:
                self.events.put((func, None, str(error)))
            except Exception:
                self.events.put((func, None, "Ошибка операции. Проверьте права на файлы и доступ к сети."))

        threading.Thread(target=worker, daemon=False).start()

    def tick(self):
        if self.busy:
            try:
                func, result, error = self.events.get_nowait()
            except queue.Empty:
                pass
            else:
                self.busy = False
                if error:
                    self.tell(error, ERROR)
                elif func == self.engine.check_ips:
                    for widget, address in zip(self.addresses, result):
                        widget.config(text=f"IP {address}" if address else "IP недоступен",
                                      fg=MINT if address else YELLOW)
                    self.tell("IP выхода каждого порта по данным ipify. Маршрут браузера проверяйте в самом браузере.")
                elif isinstance(result, tuple):
                    self.verified = sum(value.startswith("HTTP 204 ") for value in result)
                    for widget, value in zip(self.results, result):
                        widget.config(text=value, fg=MINT if value.startswith("HTTP 204 ") else YELLOW)
                    self.tell("Проверка завершена · www.google.com/generate_204")
                else:
                    if func == self.engine.import_profile:
                        self.populate()
                    if func == self.engine.stop:
                        self.tell("Прокси остановлен. Отключите ручные настройки браузера, если они указывают на эти порты.")
                    else:
                        self.tell(result, MINT)
                self.refresh()
        if (not self.busy and not self.closing and self.engine.process
                and self.engine.process is not self.failed_child and not self.engine.running):
            self.failed_child = self.engine.process
            self.run("Ядро остановилось. Восстановление настроек…", self.cleanup_crash)
        elif not self.busy and self.engine.running and self.engine.managed and time.monotonic() >= self.next_system_check:
            self.show_scope()
        if self.closing:
            if not self.busy:
                try:
                    self.engine.stop()
                except SystemProxyError as error:
                    if error.retryable:
                        if not messagebox.askyesno("Системный прокси", f"{error}\n\nПри выходе интернет может стать недоступен. Всё равно закрыть?"):
                            self.closing = False
                            self.root.after(150, self.tick)
                            return
                        self.engine.stop(force=True)
                    else:
                        messagebox.showwarning("Системный прокси", str(error))
                self.root.destroy()
                return
            self.tell("Закрытие после завершения текущей операции…", YELLOW)
        self.root.after(150, self.tick)

    def exit(self):
        self.closing = True

    def cleanup_crash(self):
        self.engine.stop()
        raise ClientError("Ядро неожиданно завершило работу. Проверьте профиль и повторите подключение.")


def self_test():
    """Render the packaged Tk widgets offline and leave the user's profile untouched."""
    with tempfile.TemporaryDirectory(prefix="proxyterm-test-") as directory:
        engine = Engine(Path(directory))
        root = tk.Tk(className="Proxyterm-desktop")
        try:
            app = Desktop(root, engine)
            app.tell(CRYPT5_HINT, ERROR)
            # Windows dispatches mapping and resize messages outside Tk's idle queue.
            root.update()
            root.update_idletasks()
            controls = {key: getattr(app, key) for key in
                        ("logo", "toggle", "input", "node", "add", "load", "install", "test", "test_ip", "mode", "note")}
            for index, widget in enumerate(app.entries + app.copy_buttons + app.addresses):
                controls[f"endpoint-{index}"] = widget
            missing = [k for k, w in controls.items() if not w.winfo_ismapped() or w.winfo_width() <= 1]
            if missing:
                raise RuntimeError(f"Unmapped controls: {missing}, window {root.winfo_geometry()}")
            if app.current_ports() != (28082, 28083) or app.node.current() != 0:
                raise RuntimeError("Unexpected initial profile or ports")
            if str(app.toggle.cget("state")) != "disabled":
                raise RuntimeError("Connect enabled without a profile")
            if app.mode.get() != (SYSTEM_MODE if WINDOWS else LOCAL_MODE) or engine.managed:
                raise RuntimeError("Unexpected system proxy mode")
            actual, required = app.note.winfo_height(), app.note.winfo_reqheight()
            if actual < required:
                raise RuntimeError(f"Clipped notice: {actual} of {required} pixels")
            if engine.running or any(engine.base.iterdir()):
                raise RuntimeError("Offline self-test created profile data")
            return True
        finally:
            root.destroy()


def main():
    if not WINDOWS and os.geteuid() == 0:
        raise SystemExit("Запускайте ProxyTerm Desktop от обычного пользователя.")
    if sys.argv[1:] == ["--self-test"]:
        # A windowed PyInstaller build must fail without opening a blocking traceback dialog.
        try:
            return 0 if self_test() else 1
        except Exception:
            report = os.environ.get("PROXYTERM_TEST_REPORT")
            if report:
                import traceback
                with open(report, "x", encoding="utf-8") as output:
                    traceback.print_exc(file=output)
            return 1
    root = tk.Tk(className="Proxyterm-desktop")
    try:
        engine = Engine()
    except OSError:
        messagebox.showerror("ProxyTerm", "Не удалось открыть каталог данных.")
        root.destroy()
        return
    try:
        with instance_lock(engine.base):
            app = Desktop(root, engine)
            app.recover_proxy()
            try:
                root.mainloop()
            finally:
                if engine.process or engine.managed:
                    engine.stop(force=True)
    except (OSError, ClientError) as error:
        messagebox.showerror("ProxyTerm", str(error) if isinstance(error, ClientError) else "Ошибка каталога данных.")
        root.destroy()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
