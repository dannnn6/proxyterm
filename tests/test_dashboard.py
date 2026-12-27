import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import proxyterm as app


class ProbeTests(unittest.TestCase):
    def test_https_is_proxied_and_204_is_success(self):
        def fake_curl(argv, **kwargs):
            self.assertEqual(argv[argv.index("--proxy") + 1], "socks5h://127.0.0.1:18082")
            self.assertEqual(argv[argv.index("--noproxy") + 1], "")
            self.assertNotIn("--insecure", argv)
            return subprocess.CompletedProcess(argv, 0, "204 0.323309", "")
        with patch.object(app.subprocess, "run", side_effect=fake_curl):
            self.assertEqual(app.probe_one(18082, "socks5h"),
                             {"ok": True, "status": 204, "ms": 323, "exit": 0})

    def test_http_error_is_not_connected(self):
        for result in (subprocess.CompletedProcess([], 0, "200 0.2", ""),
                       subprocess.CompletedProcess([], 28, "000 12.0", "")):
            with patch.object(app.subprocess, "run", return_value=result):
                self.assertFalse(app.probe_one(18083, "http")["ok"])

    def test_timeout_and_bad_output(self):
        with patch.object(app.subprocess, "run", side_effect=subprocess.TimeoutExpired("curl", 15)):
            self.assertFalse(app.probe_one(18083, "http")["ok"])
        with patch.object(app.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "bad", "")):
            self.assertFalse(app.probe_one(18083, "http")["ok"])

    def test_connections_aggregate_only(self):
        response = {"downloadTotal": 128, "uploadTotal": 64, "memory": 1024,
                    "connections": [{"metadata": {"host": "not-displayed.invalid"}}]}
        with patch.object(app, "request", return_value=response):
            self.assertEqual(app.connection_stats(), {"download": 128, "upload": 64,
                                                      "count": 1, "memory": 1024})


class FakeScreen:
    def __init__(self):
        self.lines = []
    def getmaxyx(self):
        return 24, 90
    def erase(self):
        self.lines.clear()
    def addnstr(self, y, x, text, n, attr):
        self.lines.append((y, x, text[:n]))
    def refresh(self):
        pass


class DashboardTests(unittest.TestCase):
    def make_state(self):
        with patch.object(app, "settings", return_value={"socks_port": 18082, "http_port": 18083}), patch.object(app, "cache_summary", return_value={}), patch.object(app, "read_record", return_value={}):
            return app.Dashboard()

    def test_status_distinguishes_api_and_actual_proxy(self):
        state = self.make_state()
        state.set_core({"nodes": [], "selected": app.AUTO, "active": "node", "stats": {}})
        self.assertIn("НЕ ПРОВЕРЕН", state.traffic_status()[0])
        state.probe_stale = False
        state.probes = {"SOCKS5": {"ok": True}, "HTTP": {"ok": False}}
        self.assertIn("ЧАСТИЧНО", state.traffic_status()[0])
        state.probes["HTTP"]["ok"] = True
        self.assertEqual(state.traffic_status()[0], "ПРОКСИ РАБОТАЕТ")
        state.core_ok = False
        self.assertEqual(state.traffic_status()[0], "API НЕДОСТУПЕН")

    def test_node_selection_and_menu(self):
        state = self.make_state()
        state.set_core({"nodes": [{"name": "slow", "history": [{"delay": 100}]},
                                  {"name": "fast", "history": [{"delay": 10}]}],
                        "selected": app.AUTO, "active": "fast", "stats": {}})
        self.assertEqual(state.choose(), ("toggle", None))
        state.next_tab(1)
        state.sort_by_delay = True
        self.assertEqual(state.choose(), ("select", "fast"))
        state.move(1)
        self.assertEqual(state.choose(), ("select", "slow"))
        state.next_tab(1)
        self.assertEqual(state.choose(), ("update", None))
        state.next_tab(1)
        self.assertEqual(state.choose(), ("probe", None))

    def test_compact_route_and_identity_pages(self):
        state = self.make_state()
        screen = FakeScreen()
        screen.getmaxyx = lambda: (20, 60)
        state.tab = 2
        state.local_id = "only-while-revealed"
        app.draw_dashboard(screen, state)
        self.assertIn("only-while-revealed", str(screen.lines))
        state.next_tab(1)
        self.assertEqual(state.local_id, "")
        state.move(100)
        self.assertEqual(state.choose(), ("route", None))
        app.draw_dashboard(screen, state)
        self.assertIn("Проверка маршрута", str(screen.lines))
        state.route_lines = ["Данные проверки"]
        self.assertIsNone(state.choose())
        app.draw_dashboard(screen, state)
        self.assertIn("Данные проверки", str(screen.lines))
        state.next_tab(1)
        self.assertFalse(state.route_lines)
        state.move(100)
        state.move(-1)
        self.assertEqual(state.choose(), ("send_hwid", None))
        app.draw_dashboard(screen, state)
        self.assertIn("X-HWID", str(screen.lines))

    def test_all_tabs_render(self):
        state = self.make_state()
        screen = FakeScreen()
        for tab in range(len(app.TABS)):
            state.tab = tab
            app.draw_dashboard(screen, state)
            self.assertTrue(any(f"ProxyTerm {app.VERSION}" in text for _, _, text in screen.lines))
            self.assertTrue(any(app.TABS[tab] in text for _, _, text in screen.lines))
            self.assertTrue(all(y < 24 for y, _, _ in screen.lines))


if __name__ == "__main__":
    unittest.main()
