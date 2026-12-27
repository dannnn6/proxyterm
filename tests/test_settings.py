import contextlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import proxyterm as app
from test_dashboard import FakeScreen


class SettingsTests(unittest.TestCase):
    def test_existing_settings_and_config_compatible(self):
        data = app.validate_settings({"socks_port": 18082, "http_port": 18083})
        self.assertEqual(data["network_mode"], "proxy")
        install = (Path(app.__file__).parent / "install.sh").read_text()
        original = install.split('cat > "$tmp/config.yaml" <<EOF\n')[1].split('\nEOF')[0] + '\n'
        self.assertEqual(app.legacy_config(data), original.replace('$http_port', '18083').replace('$socks_port', '18082').encode())

    def test_invalid_inputs(self):
        for extra in ({"http_port": True}, {"http_port": 18082}, {"socks_port": 80},
                      {"network_mode": "root"}, {"lan_cidrs": ["0.0.0.0/0"]},
                      {"allow_lan": True}, {"lan_cidrs": ["8.8.8.8/32"]},
                      {"tun_exclude": ["::/0"]}, {"update_minutes": 1},
                      {"external-controller": "0.0.0.0:9090"}):
            with self.subTest(extra=extra), self.assertRaises(app.ProxyError):
                app.validate_settings(extra)

    def test_lan_keeps_local_probes_and_access_is_restricted(self):
        data = app.validate_settings({"allow_lan": True, "lan_cidrs": ["192.168.1.0/24"]})
        cfg = json.loads(app.core_config(data, 993))
        self.assertEqual(cfg["lan-allowed-ips"], ["127.0.0.0/8", "::1/128", "192.168.1.0/24"])
        self.assertTrue(cfg["allow-lan"])
        self.assertNotIn("external-controller", cfg)
        self.assertIsNone(app.core_dropin(data))
        self.assertFalse(cfg["tun"]["enable"])

    def test_tun_settings_include_safety_exclusions(self):
        data = app.validate_settings({"network_mode": "tun", "tun_exclude": ["203.0.113.56/32"]})
        cfg = json.loads(app.core_config(data, 993))
        tun = cfg["tun"]
        self.assertTrue(tun["auto-route"])
        self.assertFalse(tun["auto-redirect"])
        self.assertIn("203.0.113.56/32", tun["route-exclude-address"])
        self.assertIn("192.168.0.0/16", tun["route-exclude-address"])
        self.assertEqual(tun["exclude-uid"], [993])
        self.assertIn(b"CAP_NET_ADMIN", app.core_dropin(data))
        self.assertIn(b"DeviceAllow=/dev/net/tun rw", app.core_dropin(data))
        self.assertNotIn("dns", cfg)
        self.assertIn(b"OnBootSec=2min", app.timer_dropin(data))

    def test_draft_does_not_change_live_settings(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(app, "STATE", Path(temp)):
            old = app.validate_settings({})
            edited = {**old, "socks_port": 19082}
            app.save_draft(old, edited)
            self.assertEqual(app.draft_settings(old), edited)
            updated = {**old, "http_port": 19083}
            self.assertEqual(app.draft_settings(updated), updated)
            self.assertEqual((Path(temp) / app.DRAFT_NAME).stat().st_mode & 0o777, 0o600)

    def test_journal_inside_diagnostics_and_settings_scroll(self):
        with patch.object(app, "settings", return_value=app.validate_settings({})), patch.object(app, "draft_settings", side_effect=lambda d: d.copy()), patch.object(app, "cache_summary", return_value={}), patch.object(app, "read_record", return_value={}):
            state = app.Dashboard()
        screen = FakeScreen()
        state.tab = 3
        state.move(3)
        self.assertEqual(state.choose(), ("journal", None))
        state.log_open = True
        app.draw_dashboard(screen, state)
        self.assertTrue(any("Журнал · поток" in text for _, _, text in screen.lines))
        state.next_tab(1)
        self.assertFalse(state.in_journal())
        self.assertEqual(app.TABS[4], "Настройки")
        with tempfile.TemporaryDirectory() as temp, patch.object(app, "STATE", Path(temp)):
            state.edit_setting("network_mode")
            state.edit_setting("socks_port", "19082")
            self.assertEqual(app.draft_settings(state.local), state.draft)
        self.assertEqual(state.draft["network_mode"], "tun")
        self.assertEqual(state.local["socks_port"], 18082)
        state.move(100)
        app.draw_dashboard(screen, state)
        self.assertTrue(any("Отменить изменения" in text for _, _, text in screen.lines))


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.conf = root / "config"
        self.conf.mkdir()
        self.old = app.validate_settings({})
        self.new = {**self.old, "socks_port": 19082}
        (self.conf / "settings.json").write_text(json.dumps(self.old))
        (self.conf / "config.yaml").write_bytes(app.legacy_config(self.old))
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(app, "CONFIG", self.conf))
        stack.enter_context(patch.object(app, "CORE_DROPIN", root / "core.conf"))
        stack.enter_context(patch.object(app, "TIMER_DROPIN", root / "timer.conf"))
        stack.enter_context(patch.object(app.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=993, pw_gid=993)))
        stack.enter_context(patch.object(app, "root_draft", side_effect=lambda uid: (self.old, self.new)))
        stack.enter_context(patch.object(app, "root_write", side_effect=self.write))
        self.ctl = stack.enter_context(patch.object(app, "systemctl", side_effect=self.control))
        self.verify = stack.enter_context(patch.object(app, "verify_core"))
        stack.enter_context(patch.object(app, "check_free_ports"))
        stack.enter_context(patch.object(app, "updater_busy", return_value=False))
        self.run = stack.enter_context(patch.object(app.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)))

    @staticmethod
    def write(path, data, *args, **kwargs):
        if data is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(data)

    @staticmethod
    def control(*args, **kwargs):
        return int(args == ("is-active", "--quiet", "proxyterm-update.service"))

    def test_apply_proxy_preserves_provider_and_finishes(self):
        self.assertEqual(app.apply_settings(), "Настройки применены")
        self.assertEqual(app.settings()["socks_port"], 19082)
        self.assertFalse((self.conf / app.ROLLBACK_NAME).exists())
        self.assertIn("subscription", json.loads((self.conf / "config.yaml").read_text())["proxy-providers"])
        self.verify.assert_called_once_with(self.new)
        self.assertIn(unittest.mock.call("enable", "--now", app.ROLLBACK_TIMER), self.ctl.call_args_list)

    def test_validation_failure_restores_exact_old_files(self):
        self.run.side_effect = subprocess.CalledProcessError(1, "mihomo")
        with self.assertRaisesRegex(app.ProxyError, "восстановлена"):
            app.apply_settings()
        self.assertEqual(app.settings(), self.old)
        self.assertEqual((self.conf / "config.yaml").read_bytes(), app.legacy_config(self.old))
        self.assertFalse((self.conf / app.ROLLBACK_NAME).exists())

    def test_custom_config_is_not_overwritten(self):
        (self.conf / "config.yaml").write_text("custom: true\n")
        with self.assertRaisesRegex(app.ProxyError, "вручную"):
            app.apply_settings()
        self.assertEqual((self.conf / "config.yaml").read_text(), "custom: true\n")
        self.ctl.assert_not_called()

    def test_tun_requires_explicit_management_access(self):
        self.new["network_mode"] = "tun"
        with self.assertRaisesRegex(app.ProxyError, "ssh-peer"):
            app.apply_settings()
        self.ctl.assert_not_called()

    def test_tun_retains_rollback_until_confirmation(self):
        self.new["network_mode"] = "tun"
        original_exists = Path.exists
        with patch.object(Path, "exists", lambda p: str(p) == "/dev/net/tun" or original_exists(p)):
            result = app.apply_settings(ssh_peer="203.0.113.21")
        self.assertIn("confirm-settings", result)
        self.assertIn("203.0.113.21/32", app.settings()["tun_exclude"])
        self.assertTrue((self.conf / app.ROLLBACK_NAME).exists())
        self.assertTrue(app.restore_settings())
        self.assertEqual(app.settings(), self.old)
        self.assertFalse(app.CORE_DROPIN.exists())
        self.assertFalse((self.conf / app.ROLLBACK_NAME).exists())


if __name__ == "__main__":
    unittest.main()
