"""Render the dashboard from test data. Never consult a local installation."""
import curses
from html import escape
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import proxyterm as app  # noqa: E402


class Screen:
    def getmaxyx(self):
        return 21, 86

    def erase(self):
        self.items = []

    def addnstr(self, y, x, text, n, attr):
        text = text[:n]
        left, top = 20 + 10 * x, 49 + 23 * y
        if text in app.FOX_MARK:
            # Render half blocks without depending on the browser's fallback font.
            for col, block in enumerate(text):
                for half, filled in enumerate(("█▀", "█▄")):
                    if block in filled:
                        self.items.append(
                            f'<rect fill="#61dec3" x="{left + 10 * col}" '
                            f'y="{top + 11.5 * half}" width="10" height="11.5"/>')
            return
        color = "#dce8f5"
        if attr & curses.A_REVERSE:
            color = "#0b1720"
            self.items.append(
                f'<rect fill="#84e0ce" rx="3" x="{left}" y="{top}" '
                f'width="{10 * len(text)}" height="22"/>')
        elif attr & curses.A_DIM:
            color = "#95aac5" if "─" not in text else "#36475d"
        elif y == 1:
            color = "#86e6ab"
        width = 10 * len(text)
        if width:
            self.items.append(
                f'<text fill="{color}" x="{left}" y="{top + 16}" '
                f'textLength="{width}" lengthAdjust="spacingAndGlyphs">'
                f'{escape(text)}</text>')

    def refresh(self):
        pass


def render():
    with tempfile.TemporaryDirectory() as temp, patch.object(app, "STATE", Path(temp)), \
            patch.object(app, "CONFIG", Path(temp)):
        (Path(temp) / "settings.json").write_text('{"socks_port":18082,"http_port":18083}')
        state = app.Dashboard(managed=True)
        state.set_core({
            "selected": app.AUTO, "active": "Amsterdam 01", "nodes": [],
            "stats": {"count": 4, "download": 7130719, "upload": 348971},
        })
        state.probes = {"SOCKS5": {"ok": True, "status": 204, "ms": 219},
                        "HTTP": {"ok": True, "status": 204, "ms": 224}}
        state.probe_stale = False
        state.message = "Проверка завершена"
        state.positions[0] = len(state.actions()) - 1
        screen = Screen()
        app.draw_dashboard(screen, state)
    return "\n".join([
        '<svg xmlns="http://www.w3.org/2000/svg" width="900" height="550" '
        'viewBox="0 0 900 550" font-family="DejaVu Sans Mono,monospace" '
        'font-size="16" xml:space="preserve">',
        '<title>ProxyTerm · Пример главного экрана с тестовыми данными</title>',
        '<rect width="900" height="550" rx="14" fill="#101b29"/>',
        '<text x="29" y="27" fill="#91a8c4" font-size="13">SSH   /   proxyterm tui</text>',
        '<text x="870" y="27" fill="#91a8c4" text-anchor="end" font-size="13">'
        'демонстрационные данные</text>',
        *screen.items, '</svg>', '',
    ])


if __name__ == "__main__":
    (ROOT / "docs/dashboard.svg").write_text(render(), encoding="utf-8")
