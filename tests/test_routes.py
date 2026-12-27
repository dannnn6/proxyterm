"""Network-free tests for consent, route diagnostics and device metadata."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import proxyterm as app


class Routes(unittest.TestCase):
    def setUp(self):
        local = patch.object(app, "settings", return_value=app.validate_settings({}))
        local.start()
        self.addCleanup(local.stop)

    def test_domain_only(self):
        self.assertEqual(app.route_host(" ПРИМЕР.РФ "), "xn--e1afmkfd.xn--p1ai")
        for bad in ("user@example.org", "https://example.org", "host", "a..b",
                    "example.org?token", "abc.com:443", "127.0.0.1", "x.onion",
                    "a.0x7f", "127.1", 'evil.example"\nproxy=""', "a.localhost"):
            with self.subTest(bad=bad), self.assertRaises(app.ProxyError):
                app.route_host(bad)

    def test_both_proxy_ports_and_no_direct_by_default(self):
        def fake_curl(argv, **kwargs):
            self.assertEqual(argv[1], "--disable")
            self.assertEqual(argv[argv.index("--noproxy") + 1], "")
            self.assertEqual(kwargs["input"], 'url = "https://example.org/"\n')
            self.assertNotIn("--location", argv)
            self.assertNotIn("--insecure", argv)
            self.assertIn("--head", argv)
            return subprocess.CompletedProcess(argv, 0, "403 0.001 0.12 0.145")
        with patch.object(app.subprocess, "run", side_effect=fake_curl) as run:
            report, ok = app.route_report("example.org")
        self.assertTrue(ok)
        self.assertEqual(run.call_count, 2)
        proxies = {c.args[0][c.args[0].index("--proxy")+1] for c in run.call_args_list}
        self.assertEqual(proxies, {"socks5h://127.0.0.1:18082", "http://127.0.0.1:18083"})
        self.assertIn("HTTP 403 · 145 мс", "\n".join(report))
        self.assertIn("4xx/5xx", "\n".join(report))

    def test_explicit_direct_comparison_does_not_inherit_proxy(self):
        def fake_curl(argv, **kwargs):
            if argv[argv.index("--proxy") + 1]:
                return subprocess.CompletedProcess(argv, 7)
            self.assertEqual(argv[argv.index("--noproxy") + 1], "*")
            return subprocess.CompletedProcess(argv, 0, "204 0.001 0.12 0.145")
        with patch.object(app.subprocess, "run", side_effect=fake_curl) as run:
            report, ok = app.route_report("example.org", True)
        self.assertEqual(run.call_count, 3)
        self.assertFalse(ok)
        self.assertIn("TCP до локального прокси", "\n".join(report))
        self.assertIn("Без прокси есть ответ", "\n".join(report))

    def test_stage_and_timeout(self):
        for code, stage in ((6, "DNS"), (60, "TLS"), (97, "SOCKS5")):
            with patch.object(app.subprocess, "run", return_value=subprocess.CompletedProcess([], code)):
                self.assertIn(stage, app.route_probe("example.org", "proxy")[1])
        with patch.object(app.subprocess, "run", side_effect=subprocess.TimeoutExpired("curl", 15)):
            self.assertIn("таймаут", app.route_probe("example.org", "proxy")[1])


class Identity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        cfg = patch.multiple(app, CONFIG=self.root, STATE=self.root)
        cfg.start()
        self.addCleanup(cfg.stop)
        self.identifier = str(uuid.uuid4())
        (self.root / "installation-id").write_text(self.identifier + "\n")
        (self.root / "subscription.url").write_text("https://example.org/private")
        (self.root / "settings.json").write_text("{}")

    def test_random_id_validated_and_setting_not_coerced(self):
        self.assertEqual(app.installation_id(), self.identifier)
        self.assertFalse(app.settings()["send_hwid"])
        with self.assertRaises(app.ProxyError):
            app.validate_settings({"send_hwid": "false"})
        for value in ("bad", str(uuid.uuid1()), self.identifier + '\nheader="other"'):
            (self.root / "installation-id").write_text(value)
            with self.assertRaises(app.ProxyError):
                app.installation_id()

    def test_no_id_by_default_and_no_redirects_with_id(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                headers = b"HTTP/2 200\r\nX-HWID-ACTIVE: true\r\nSet-Cookie: private\r\n\r\n"
                def fake_curl(argv, **kwargs):
                    self.assertNotIn(self.identifier, " ".join(argv))
                    self.assertEqual(b'header = "X-HWID: ' in kwargs["input"], enabled)
                    self.assertEqual(self.identifier.encode() in kwargs["input"], enabled)
                    self.assertEqual(argv[argv.index("--max-redirs") + 1], "0" if enabled else "5")
                    self.assertIn("--globoff", argv)
                    Path(argv[argv.index("--output") + 1]).write_bytes(b"ss://node@example.org:443\n")
                    return subprocess.CompletedProcess(argv, 0, headers)
                with patch.object(app, "settings", return_value=app.validate_settings({"send_hwid": enabled})), \
                     patch.object(app.subprocess, "run", side_effect=fake_curl):
                    app.download()
                self.assertEqual((self.root / "provider-hwid").read_text(), "x-hwid-active")
                self.assertIn("контроль", app.read_record()["hwid"])

    def test_only_final_boolean_flags(self):
        self.assertIsNone(app.provider_hwid(b"HTTP/1.1 302\r\nX-HWID-Limit: true\r\n\r\n"
                                             b"HTTP/2 200\r\nX-HWID-Limit: false\r\n\r\n"))
        self.assertIsNone(app.provider_hwid(b"HTTP/2 200\r\nX-HWID: private\r\n\r\n"))
        self.assertEqual(app.provider_hwid(b"HTTP/2 200\r\nx-hwid-active:true\r\n"
                                           b"x-hwid-not-supported: true\r\n"), "x-hwid-not-supported")

    def test_provider_rejection_keeps_cache_private(self):
        old = b"ss://old@example.org:443\n"
        (self.root / "subscription.txt").write_bytes(old)
        headers = b"HTTP/2 403\r\nx-hwid-max-devices-reached: true\r\nSet-Cookie: private\r\n\r\n"
        with patch.object(app, "group", return_value={"now": app.AUTO}), \
             patch.object(app.subprocess, "run", return_value=subprocess.CompletedProcess([], 22, headers)):
            with self.assertRaisesRegex(app.ProxyError, "лимит"):
                app.update_subscription()
        self.assertEqual((self.root / "subscription.txt").read_bytes(), old)
        self.assertNotIn("private", str(app.read_record()))


if __name__ == "__main__":
    unittest.main()
