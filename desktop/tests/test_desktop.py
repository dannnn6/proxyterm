"""Desktop tests never use the public network or real subscription data."""
import base64
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import engine


NODES = b"ss://sample@example.invalid:443#First%20node\ntrojan://sample@example.invalid:443#Two\n"


class Profiles(unittest.TestCase):
    def test_base64_and_uri(self):
        for raw in (NODES, base64.b64encode(NODES).rstrip(b"=")):
            result = engine.decode_links(raw)
            self.assertEqual(len(result), 2)
            self.assertIn("First node", engine.label(0, result[0]))
            self.assertNotIn("sample", engine.label(0, result[0]))

    def test_invalid_profiles_are_rejected(self):
        for raw in (b"", b"proxies:\n - name: x", b"ss://", b"ss://z\x00", NODES * 129):
            with self.subTest(data=raw[:12]), self.assertRaises(engine.ClientError):
                engine.decode_links(raw)

    def test_reject_insecure_url(self):
        for url in ("http://example.invalid", "https://a:b@host", "file:///tmp/test", "https://a/\n"):
            with self.assertRaises(engine.ClientError):
                engine.valid_url(url)

    def test_download_errors_never_show_url(self):
        with patch.object(engine, "build_opener") as build:
            build.return_value.open.side_effect = ValueError("https://example.invalid/token")
            with self.assertRaises(engine.ClientError) as ctx:
                engine.fetch("https://example.invalid/token", 128)
            self.assertNotIn("token", str(ctx.exception))

    def test_no_remote_or_system_controller(self):
        cfg = engine.config((28082, 28083))
        self.assertNotIn("external-controller", cfg)
        self.assertFalse(cfg["allow-lan"])
        self.assertFalse(cfg["tun"]["enable"])
        self.assertEqual(cfg["proxy-groups"][0]["empty-fallback"], "REJECT")

    def test_invalid_ports(self):
        for pair in ((1082, 1082), (80, 1082), (65536, 2000), ("?", "2000")):
            with self.assertRaises(engine.ClientError):
                engine.ports(*pair)

    def test_profile_is_replaced_only_after_success(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            manager = engine.Engine(path)
            with patch.object(engine, "fetch", return_value=NODES):
                manager.import_profile("https://example.invalid/secret-url", "link")
            with self.assertRaises(engine.ClientError):
                manager.import_profile("bad profile", "link")
            self.assertEqual(manager.profile.read_bytes(), NODES)
            self.assertEqual(engine.Engine(path).links, engine.decode_links(NODES))
            if not engine.WINDOWS:
                self.assertEqual(manager.profile.stat().st_mode & 0o777, 0o600)
            self.assertNotIn(b"secret-url", manager.profile.read_bytes())

    def test_crypt5_never_fetched_or_persisted(self):
        samples = ("  happ://crypt5/synthetic-value  ", "\tHaPp://CRyPT5/synthetic-value\r\n",
                   " crypt5://synthetic-value ", "\n CRYPT5://synthetic-value \t")
        with tempfile.TemporaryDirectory() as temp, patch.object(engine, "fetch") as fetch:
            manager = engine.Engine(Path(temp))
            manager.import_profile(NODES.decode(), "link")
            for value in samples:
                with self.subTest(scheme=value.split(":", 1)[0]), self.assertRaises(engine.ClientError) as ctx:
                    manager.import_profile(value, "link")
                self.assertIn("Crypt5", str(ctx.exception))
                self.assertIn("HTTPS", str(ctx.exception))
                self.assertNotIn("synthetic-value", str(ctx.exception))
                self.assertEqual(manager.links, engine.decode_links(NODES))
                self.assertEqual(manager.profile.read_bytes(), NODES)
            fetch.assert_not_called()

    def test_crypt5_in_files_rejects_entire_import(self):
        mixed = NODES + b"\tHaPP://CryPt5/synthetic-value \n"
        with tempfile.TemporaryDirectory() as temp, patch.object(engine, "fetch") as fetch:
            manager = engine.Engine(Path(temp))
            source = Path(temp) / "incoming.txt"
            for data in (mixed, base64.b64encode(mixed), b"\xef\xbb\xbf  Crypt5://synthetic-value"):
                source.write_bytes(data)
                with self.assertRaisesRegex(engine.ClientError, "Crypt5"):
                    manager.import_profile(source, "file")
                self.assertFalse(manager.profile.exists())
                self.assertEqual(manager.links, [])
            fetch.assert_not_called()


class CoreInstall(unittest.TestCase):
    def test_linux_install_uses_pinned_archive_without_api(self):
        blob = gzip.compress(b"\x7fELFvm")
        digest = hashlib.sha256(blob).hexdigest()
        with tempfile.TemporaryDirectory() as temp, patch.object(engine, "WINDOWS", False), \
                patch.object(engine, "LINUX_SHA", digest), \
                patch.object(engine, "fetch", return_value=blob) as fetch:
            instance = engine.Engine(Path(temp))
            instance.install()
            fetch.assert_called_once_with(
                f"https://github.com/{engine.REPO}/releases/download/{engine.CORE}/"
                f"mihomo-linux-amd64-v1-{engine.CORE}.gz", engine.MAX_ARCHIVE, 90)
            self.assertEqual(instance.core.read_bytes(), b"\x7fELFvm")

    def test_download_is_pinned_and_must_have_digest(self):
        name = f"mihomo-windows-amd64-v1-{engine.CORE}.zip"
        info = {"tag_name": engine.CORE, "assets": [{"name": name}]}
        with self.assertRaises(engine.ClientError):
            engine.get_asset(info, True)
        info["assets"][0].update(digest="sha256:" + "a" * 64, browser_download_url="https://example.invalid")
        url, digest = engine.get_asset(info, True)
        self.assertEqual(digest, "a" * 64)
        self.assertEqual(url, f"https://github.com/MetaCubeX/mihomo/releases/download/{engine.CORE}/{name}")
        info["tag_name"] = "untested"
        with self.assertRaises(engine.ClientError):
            engine.get_asset(info, True)

    def test_linux_digest_must_match_local_pin(self):
        name = f"mihomo-linux-amd64-v1-{engine.CORE}.gz"
        asset = {"name": name, "digest": "sha256:" + "b" * 64}
        info = {"tag_name": engine.CORE, "assets": [asset]}
        with self.assertRaises(engine.ClientError):
            engine.get_asset(info, False)
        asset["digest"] = "sha256:" + engine.LINUX_SHA
        self.assertEqual(engine.get_asset(info, False)[1], engine.LINUX_SHA)

    def test_checksum_and_extraction(self):
        linux = gzip.compress(b"\x7fELFvm")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("mihomo.exe", b"MZtest")
        for raw, windows, expected in ((linux, False, b"\x7fELFvm"), (buf.getvalue(), True, b"MZtest")):
            digest = hashlib.sha256(raw).hexdigest()
            self.assertEqual(engine.unpack(raw, digest, windows), expected)
            with self.assertRaises(engine.ClientError):
                engine.unpack(raw, "0" * 64, windows)


class Lifecycle(unittest.TestCase):
    def test_system_mode_is_applied_after_both_checks_and_restored_before_stop(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(engine.socket, "socket"), \
                patch.object(engine.socket, "create_connection"), patch.object(engine.subprocess, "Popen") as popen:
            instance = engine.Engine(Path(temp))
            instance.links = engine.decode_links(NODES)
            instance.core.touch()
            instance.system = Mock()
            order = []
            instance.system.enable.side_effect = lambda port: order.append(port)
            instance.system.restore.side_effect = lambda: order.append("restore")
            popen.return_value.poll.return_value = None
            popen.return_value.terminate.side_effect = lambda: order.append("stop")
            ok = "HTTP 204 · 33 мс"
            for checks in ((ok, "HTTP 403 · 11 мс"), ("curl 28", ok)):
                with patch.object(instance, "check", return_value=checks), self.assertRaises(engine.ClientError):
                    instance.start((28082, 28083), 0, True)
                self.assertFalse(instance.running)
                instance.system.enable.assert_not_called()
                instance.system.restore.assert_not_called()
            order.clear()
            def check():
                order.append("probe")
                return ok, ok
            with patch.object(instance, "check", side_effect=check):
                instance.start((28082, 28083), 0, True)
            self.assertTrue(instance.managed)
            instance.stop()
            self.assertEqual(order, ["probe", 28083, "restore", "stop"])
            self.assertFalse(instance.managed)

    def test_retryable_restore_failure_preserves_working_ports(self):
        with tempfile.TemporaryDirectory() as temp:
            instance = engine.Engine(Path(temp))
            instance.process = Mock()
            instance.process.poll.return_value = None
            instance.managed = True
            instance.system = Mock()
            failure = engine.SystemProxyError("read failed")
            failure.retryable = True
            instance.system.restore.side_effect = failure
            with self.assertRaises(engine.SystemProxyError):
                instance.stop()
            self.assertTrue(instance.managed)
            instance.process.terminate.assert_not_called()
            failure.retryable = False
            with self.assertRaises(engine.SystemProxyError):
                instance.stop()
            self.assertFalse(instance.managed)
            self.assertFalse(instance.running)

    def test_egress_uses_only_two_explicit_proxies(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(engine.subprocess, "run") as run:
            instance = engine.Engine(Path(temp))
            with self.assertRaises(engine.ClientError):
                instance.check_ips()
            run.assert_not_called()
            instance.process = Mock()
            instance.process.poll.return_value = None
            def response(cmd, **kwargs):
                address = b"8.8.8.8" if "socks5h://127.0.0.1:28082" in cmd else b"2606:4700:4700::1111"
                return subprocess.CompletedProcess(cmd, 0, stdout=address + b"\n200")
            run.side_effect = response
            self.assertEqual(instance.check_ips(), ("8.8.8.8", "2606:4700:4700::1111"))
            self.assertEqual(run.call_count, 2)
            proxies = set()
            for invocation in run.call_args_list:
                cmd = invocation.args[0]
                self.assertEqual(cmd[-1], engine.IP_URL)
                self.assertEqual(cmd[cmd.index("--noproxy") + 1], "")
                proxies.add(cmd[cmd.index("--proxy") + 1])
            self.assertEqual(proxies, {"socks5h://127.0.0.1:28082", "http://127.0.0.1:28083"})

    def test_egress_rejects_non_public_ips_and_untrusted_output(self):
        with patch.object(engine.subprocess, "run") as run:
            for response in (b"127.0.0.1", b"239.1.1.1", b"::1", b"fe80::1%lo", b"8.8.8.8\n8.8.4.4",
                             b"2001:4860:4860::8888%scope", b"<html>not an IP</html>", b"\xff", b""):
                run.return_value = subprocess.CompletedProcess([], 0, stdout=response + b"\n200")
                self.assertIsNone(engine.egress_ip("http", 28083))
            run.return_value = subprocess.CompletedProcess([], 0, stdout=b"8.8.8.8\n302")
            self.assertIsNone(engine.egress_ip("http", 28083))

    def test_self_test_fails_closed_when_tk_cannot_open(self):
        import proxyterm_desktop as desktop

        with patch.object(engine, "state_path") as state, \
                patch.object(desktop.tk, "Tk", side_effect=desktop.tk.TclError("display unavailable")), \
                patch.object(sys, "argv", ["proxyterm-desktop", "--self-test"]):
            self.assertEqual(desktop.main(), 1)
            state.assert_not_called()

    def test_manual_node_selection_and_cleanup(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(engine.socket, "socket"), \
                patch.object(engine.socket, "create_connection"), patch.object(engine.subprocess, "Popen") as popen:
            instance = engine.Engine(Path(temp))
            instance.links = engine.decode_links(NODES)
            instance.core.touch()
            popen.return_value.poll.return_value = None
            checks = ("HTTP 204 · 33 мс", "HTTP 204 · 35 мс")
            with patch.object(instance, "check", return_value=checks):
                self.assertEqual(instance.start((28082, 28083), 1), checks)
            runtime = Path(instance.session.name)
            self.assertEqual((runtime / "nodes.txt").read_text().strip(), instance.links[1])
            self.assertEqual(json.loads((runtime / "config.yaml").read_text())["port"], 28083)
            self.assertNotIn("sample", str(popen.call_args))
            instance.stop()
            self.assertFalse(runtime.exists())
            popen.return_value.terminate.assert_called_once()

    def test_probe_keeps_proxy_explicit(self):
        with patch.object(engine.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, stdout=b"204 0.044")
            self.assertEqual(engine.probe("socks5h", 28082), "HTTP 204 · 44 мс")
            self.assertIn("socks5h://127.0.0.1:28082", run.call_args.args[0])
            self.assertIn("--noproxy", run.call_args.args[0])


@unittest.skipUnless(engine.WINDOWS or os.environ.get("DISPLAY"), "No display, run under xvfb-run for GUI smoke test")
class Interface(unittest.TestCase):
    def test_self_test_uses_empty_private_profile_and_exits(self):
        import proxyterm_desktop as desktop

        with patch.object(engine, "state_path", side_effect=AssertionError), \
                patch.object(engine, "fetch", side_effect=AssertionError), \
                patch.object(engine.subprocess, "Popen", side_effect=AssertionError), \
                patch.object(sys, "argv", ["proxyterm-desktop", "--self-test"]):
            self.assertEqual(desktop.main(), 0)

    def test_window_profile_and_ports(self):
        import tkinter as tk
        from proxyterm_desktop import Desktop

        with tempfile.TemporaryDirectory() as temp:
            window = tk.Tk()
            try:
                instance = engine.Engine(Path(temp))
                instance.links = engine.decode_links(NODES)
                app = Desktop(window, instance)
                # Dispatch native window mapping events as in the portable self-test.
                window.update()
                window.update_idletasks()
                self.assertEqual(app.current_ports(), (28082, 28083))
                self.assertEqual(len(app.node.cget("values")), 3)
                for widget in (app.toggle, app.input, app.node, app.count, app.test, app.install):
                    self.assertTrue(widget.winfo_ismapped(), str(widget))
            finally:
                window.destroy()


if __name__ == "__main__":
    unittest.main()
