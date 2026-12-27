import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import proxyterm as app


class ServiceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.conf = Path(temp.name)
        patcher = patch.object(app, "CONFIG", self.conf)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.states = {
            app.CORE_UNIT: {"enabled": "disabled", "active": "active"},
            app.UPDATE_TIMER: {"enabled": "disabled", "active": "inactive"},
        }
        self.calls = []
        for name, effect in (("unit_state", self.state), ("systemctl", self.systemctl)):
            patcher = patch.object(app, name, side_effect=effect)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name, value in (("settings", app.validate_settings({})), ("updater_busy", False), ("verify_core", None)):
            patcher = patch.object(app, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def state(self, unit):
        return self.states[unit].copy()

    def systemctl(self, *args, **kwargs):
        self.calls.append(args)
        verb, unit = args[0], args[-1]
        state = self.states[unit]
        if verb == "enable":
            state["enabled"] = "enabled"
        elif verb == "disable":
            state["enabled"] = "disabled"
            if "--now" in args:
                state["active"] = "inactive"
        elif verb in ("start", "restart"):
            state["active"] = "active"
        elif verb == "stop":
            state["active"] = "inactive"
        return 0

    def test_boot_autostart_does_not_restart_or_stop_core(self):
        app.change_autostart(app.CORE_UNIT, self.state(app.CORE_UNIT), True)
        app.change_autostart(app.CORE_UNIT, self.state(app.CORE_UNIT), False)
        self.assertEqual(self.calls, [("enable", app.CORE_UNIT), ("disable", app.CORE_UNIT)])
        self.assertEqual(self.states[app.CORE_UNIT]["active"], "active")

    def test_subscription_timer_toggle_changes_only_timer(self):
        app.change_autostart(app.UPDATE_TIMER, self.state(app.UPDATE_TIMER), True)
        app.change_autostart(app.UPDATE_TIMER, self.state(app.UPDATE_TIMER), False)
        self.assertEqual(self.calls, [("enable", app.UPDATE_TIMER), ("start", app.UPDATE_TIMER),
                                      ("disable", "--now", app.UPDATE_TIMER)])
        self.assertEqual(self.states[app.CORE_UNIT]["active"], "active")

    def test_enable_timer_while_stopped_does_not_start_core(self):
        self.states[app.CORE_UNIT]["active"] = "inactive"
        app.change_autostart(app.UPDATE_TIMER, self.state(app.UPDATE_TIMER), True)
        self.assertEqual(self.calls, [("enable", app.UPDATE_TIMER)])
        self.assertEqual(self.states[app.UPDATE_TIMER]["active"], "inactive")
        self.assertEqual(self.states[app.CORE_UNIT]["active"], "inactive")

    def test_stop_and_start_preserve_autostart_preferences(self):
        self.states[app.CORE_UNIT]["enabled"] = "enabled"
        self.states[app.UPDATE_TIMER] = {"enabled": "enabled", "active": "active"}
        app.control_service("stop")
        app.control_service("start")
        self.assertEqual(self.calls, [("stop", app.UPDATE_TIMER), ("stop", app.CORE_UNIT),
                                      ("start", app.CORE_UNIT), ("start", app.UPDATE_TIMER)])
        self.assertEqual(self.states[app.CORE_UNIT]["enabled"], "enabled")
        self.assertEqual(self.states[app.UPDATE_TIMER]["enabled"], "enabled")

    def test_pending_trial_blocks_changes(self):
        (self.conf / app.ROLLBACK_NAME).touch()
        with self.assertRaisesRegex(app.ProxyError, "пробный TUN"):
            app.change_autostart(app.CORE_UNIT, self.state(app.CORE_UNIT), True)
        with self.assertRaisesRegex(app.ProxyError, "пробный TUN"):
            app.control_service("restart")
        self.assertEqual(self.calls, [])

    def test_stale_confirmation_does_not_modify_state(self):
        expected = self.state(app.CORE_UNIT)
        self.states[app.CORE_UNIT]["enabled"] = "enabled"
        with self.assertRaisesRegex(app.ProxyError, "изменилось"):
            app.change_autostart(app.CORE_UNIT, expected, True)
        self.assertEqual(self.calls, [])

    def test_tun_restart_requires_known_management_address(self):
        app.settings.return_value = app.validate_settings({"network_mode": "tun", "tun_exclude": ["203.0.113.1/32"]})
        with self.assertRaises(app.ProxyError):
            app.control_service("restart")
        with self.assertRaisesRegex(app.ProxyError, "не исключён"):
            app.control_service("restart", ssh_peer="203.0.113.2")
        self.assertEqual(self.calls, [])
        app.control_service("restart", ssh_peer="203.0.113.1")
        self.assertEqual(self.calls, [("restart", app.CORE_UNIT)])


class StateTests(unittest.TestCase):
    def test_systemd_state_is_read_not_inferred_from_api(self):
        result = subprocess.CompletedProcess([], 0, "ActiveState=inactive\nUnitFileState=enabled\n", "")
        with patch.object(app.subprocess, "run", return_value=result):
            self.assertEqual(app.unit_state(app.CORE_UNIT), {"enabled": "enabled", "active": "inactive"})
        with patch.object(app.subprocess, "run", side_effect=OSError):
            self.assertEqual(app.unit_state(app.CORE_UNIT), {"enabled": "unknown", "active": "unknown"})

    def test_service_state_still_available_with_core_down(self):
        units = {"core": {"enabled": "enabled", "active": "inactive"}}
        with patch.object(app, "service_snapshot", return_value=units), patch.object(app, "poll_core", side_effect=app.ProxyError("down")):
            self.assertEqual(app.poll_operator(), (units, None))

    def test_settings_menu_includes_service_controls(self):
        with patch.object(app, "settings", return_value=app.validate_settings({})), patch.object(app, "draft_settings", side_effect=lambda d: d.copy()), patch.object(app, "cache_summary", return_value={}), patch.object(app, "read_record", return_value={}):
            ui = app.Dashboard(True, True)
        ui.units["core"] = {"enabled": "enabled", "active": "active"}
        actions = {key: title for title, key in ui.setting_actions()}
        self.assertIn("Вкл", actions["toggle_autostart"])
        self.assertIn("Остановить", actions["stop_service"])
        self.assertIn("Перезапустить", actions["restart_service"])
        self.assertIn("toggle_auto_update", actions)


if __name__ == "__main__":
    unittest.main()
