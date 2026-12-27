import base64
import contextlib
import http.server
import json
from pathlib import Path
import socketserver
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import proxyterm as app

OLD = b"vless://example@localhost:443#old\n"
NEW = b"ss://example@localhost:443#new\n"


class SubscriptionTests(unittest.TestCase):
    def test_plain_and_base64(self):
        self.assertEqual(app.normalized_subscription(OLD), OLD)
        self.assertEqual(app.normalized_subscription(base64.b64encode(OLD)), OLD)
        self.assertEqual(app.normalized_subscription(base64.b64encode(OLD).rstrip(b"=")), OLD)

    def test_crypt5_wrappers_fail_without_disclosing_input(self):
        for raw in (b"  crypt5://private-fixture  ", b"HaPp://CrYpT5/private-fixture\n"):
            for value in (raw, OLD + raw, base64.b64encode(raw)):
                with self.subTest(value=value), self.assertRaisesRegex(app.ProxyError, "Crypt5") as error:
                    app.normalized_subscription(value)
                self.assertIn("HTTPS", str(error.exception))
                self.assertNotIn("private-fixture", str(error.exception))

    def test_metadata_is_ignored(self):
        self.assertEqual(app.normalized_subscription(b"#title: test\n" + OLD + b"happ://routing/off\n"), OLD)

    def test_untrusted_or_empty_response(self):
        for value in (b"", b"<html>blocked</html>", b"proxies:\n- name: bad", b"vless://\n", b"https://example.org"):
            with self.subTest(value=value), self.assertRaises(app.ProxyError):
                app.normalized_subscription(value)

    def test_url_input(self):
        with tempfile.TemporaryDirectory() as path:
            p = Path(path) / "url"
            p.write_text("https://example.invalid/sub?token=test\n")
            self.assertEqual(app.subscription_url(p), "https://example.invalid/sub?token=test")
            for value in ("http://example.invalid", 'https://example.invalid/a\nurl = "bad"', "https://user:pass@example.invalid"):
                p.write_text(value)
                with self.assertRaises(app.ProxyError):
                    app.subscription_url(p)


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name)
        self.active = self.state / "subscription.txt"
        self.active.write_bytes(OLD)
        self.state_patch = patch.object(app, "STATE", self.state)
        self.state_patch.start()
        self.addCleanup(self.state_patch.stop)
        self.group_patch = patch.object(app, "group", return_value={"now": app.AUTO})
        self.group_patch.start()
        self.addCleanup(self.group_patch.stop)

    def test_crypt5_url_keeps_profile_and_skips_curl(self):
        with patch.object(app, "CONFIG", self.state), patch.object(app.subprocess, "run") as run:
            for url in ("  happ://CRYPT5/private-fixture ", "\ufeff  CrYpT5://private-fixture"):
                (self.state / "subscription.url").write_text(url)
                with self.assertRaisesRegex(app.ProxyError, "Crypt5"):
                    app.update_subscription()
                self.assertNotIn("private-fixture", app.read_record()["message"])
                self.assertEqual(self.active.read_bytes(), OLD)
                self.assertFalse((self.state / "update.pending").exists())
            run.assert_not_called()

    def test_successful_update(self):
        with patch.object(app, "download", return_value=NEW), patch.object(app, "reload_provider"), patch.object(app, "provider_nodes", return_value=[{"name": "new"}]), patch.object(app, "any_healthy", return_value=True):
            self.assertIn("1 accepted", app.update_subscription())
        self.assertEqual(self.active.read_bytes(), NEW)
        self.assertEqual((self.state / "subscription.previous.txt").read_bytes(), OLD)
        self.assertFalse((self.state / "update.pending").exists())
        self.assertTrue(app.read_record()["ok"])

    def test_reject_unhealthy_and_restore(self):
        with patch.object(app, "download", return_value=NEW), patch.object(app, "reload_provider") as reload, patch.object(app, "provider_nodes", return_value=[{"name": "new"}]), patch.object(app, "any_healthy", return_value=False):
            with self.assertRaisesRegex(app.ProxyError, "previous subscription restored"):
                app.update_subscription()
        self.assertEqual(reload.call_count, 2)
        self.assertEqual(self.active.read_bytes(), OLD)
        self.assertFalse((self.state / "update.pending").exists())
        self.assertFalse(app.read_record()["ok"])

    def test_download_failure_keeps_cache(self):
        with patch.object(app, "download", side_effect=app.ProxyError("download failed")):
            with self.assertRaisesRegex(app.ProxyError, "download failed"):
                app.update_subscription()
        self.assertEqual(self.active.read_bytes(), OLD)

    def test_download_uses_explicit_proxy_and_stdin(self):
        def fake_curl(argv, **kwargs):
            from subprocess import CompletedProcess
            self.assertIn("socks5h://127.0.0.1:18082", argv)
            self.assertEqual(argv[argv.index("--noproxy") + 1], "")
            self.assertEqual(argv[argv.index("--proto-redir") + 1], "=https")
            self.assertNotIn("https://example.invalid/private", argv)
            self.assertIn(b"https://example.invalid/private", kwargs["input"])
            Path(argv[argv.index("--output") + 1]).write_bytes(NEW)
            return CompletedProcess(argv, 0)
        with patch.object(app, "subscription_url", return_value="https://example.invalid/private"), patch.object(app, "settings", return_value={"socks_port": 18082}), patch.object(app.subprocess, "run", side_effect=fake_curl):
            self.assertEqual(app.download(), NEW)

    def test_interrupted_transaction_recovery(self):
        (self.state / "subscription.previous.txt").write_bytes(OLD)
        (self.state / "update.pending").touch()
        self.active.write_bytes(NEW)
        self.assertTrue(app.restore_pending(reload=False))
        self.assertEqual(self.active.read_bytes(), OLD)
        self.assertFalse((self.state / "update.pending").exists())

    def test_same_content_no_reload(self):
        with patch.object(app, "download", return_value=OLD), patch.object(app, "reload_provider") as reload:
            self.assertEqual(app.update_subscription(), "Subscription unchanged")
        reload.assert_not_called()

    def test_rollback_reload_failure_marks_pending(self):
        with patch.object(app, "download", return_value=NEW), patch.object(app, "reload_provider", side_effect=app.ProxyError("offline")):
            with self.assertRaisesRegex(app.ProxyError, "recovery pending"):
                app.update_subscription()
        self.assertEqual(self.active.read_bytes(), OLD)
        self.assertTrue((self.state / "update.pending").exists())


class ApiHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, data):
        data = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.endswith("/subscription"):
            self.send_json({"proxies": [{"name": "test node", "type": "Vless"}]})
        elif "/healthcheck?" in self.path:
            self.send_json({"delay": 23})
        elif self.path.startswith("/proxies/"):
            self.send_json({"now": "test node"})
        else:
            self.send_error(404)

    def do_PUT(self):
        size = int(self.headers.get("Content-Length", "0"))
        self.server.last_put = (self.path, self.rfile.read(size))
        self.send_response(204)
        self.end_headers()


class UnixApiTests(unittest.TestCase):
    def test_api_contract_without_socket(self):
        def fake_request(method, path, body=None, timeout=6):
            if path == "/providers/proxies/subscription":
                return {"proxies": [{"name": "test node", "type": "Vless"}]}
            if "/healthcheck?" in path:
                self.assertIn("/test%20node/", path)
                return {"delay": 23}
            if method == "PUT":
                self.assertEqual(path, "/proxies/__proxyterm_select__")
                self.assertEqual(body, {"name": "test node"})
                return None
            if path == "/proxies/__proxyterm_select__":
                return {"now": "test node"}
            self.fail(f"Unexpected API route: {path}")
        with patch.object(app, "request", side_effect=fake_request):
            self.assertEqual(app.provider_nodes()[0]["name"], "test node")
            self.assertEqual(app.test_node("test node"), 23)
            app.select("test node")
            self.assertEqual(app.group(app.SELECT)["now"], "test node")

    def test_control_over_socket(self):
        with tempfile.TemporaryDirectory() as path:
            sock = Path(path) / "api.sock"
            try:
                server = socketserver.UnixStreamServer(str(sock), ApiHandler)
            except PermissionError:
                self.skipTest("Unix sockets are prohibited in this execution environment")
            with server:
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                try:
                    with patch.object(app, "SOCKET", sock):
                        self.assertEqual(app.provider_nodes()[0]["name"], "test node")
                        self.assertEqual(app.test_node("test node"), 23)
                        app.select("test node")
                        self.assertEqual(json.loads(server.last_put[1]), {"name": "test node"})
                        self.assertEqual(app.group(app.SELECT)["now"], "test node")
                finally:
                    server.shutdown()
                    thread.join()


if __name__ == "__main__":
    unittest.main()
