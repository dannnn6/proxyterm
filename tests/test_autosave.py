import io
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import proxyterm as app


class AutoSaveTests(unittest.TestCase):
    def test_edit_is_persistent_and_invalid_edit_does_not_replace_it(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(app, "STATE", Path(temp)), patch.object(app, "settings", return_value=app.validate_settings({})), patch.object(app, "cache_summary", return_value={}), patch.object(app, "read_record", return_value={}):
            ui = app.Dashboard()
            ui.edit_setting("http_port", "19083")
            self.assertEqual(app.Dashboard().draft["http_port"], 19083)
            with self.assertRaises(app.ProxyError):
                ui.edit_setting("http_port", "18082")
            self.assertEqual(app.Dashboard().draft["http_port"], 19083)
            self.assertEqual(ui.local["http_port"], 18083)
            self.assertTrue((Path(temp) / app.DRAFT_NAME).is_file())

    def test_incomplete_lan_is_saved_but_not_applicable(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(app, "STATE", Path(temp)), patch.object(app, "settings", return_value=app.validate_settings({})), patch.object(app, "cache_summary", return_value={}), patch.object(app, "read_record", return_value={}):
            ui = app.Dashboard()
            ui.edit_setting("allow_lan")
            resumed = app.Dashboard()
            self.assertTrue(resumed.draft["allow_lan"])
            with self.assertRaisesRegex(app.ProxyError, "подсети LAN"):
                app.validate_settings(resumed.draft)
            resumed.edit_setting("lan_cidrs", "192.168.1.0/24")
            self.assertTrue(app.validate_settings(resumed.draft)["allow_lan"])

    def test_failed_autosave_does_not_change_displayed_draft(self):
        with patch.object(app, "settings", return_value=app.validate_settings({})), patch.object(app, "draft_settings", side_effect=lambda d: d.copy()), patch.object(app, "cache_summary", return_value={}), patch.object(app, "read_record", return_value={}), patch.object(app, "save_draft", side_effect=OSError("disk")):
            ui = app.Dashboard()
            with self.assertRaises(OSError):
                ui.edit_setting("http_port", "19083")
            self.assertEqual(ui.draft, ui.local)

    def test_missing_draft_gives_specific_message(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(app, "STATE", Path(temp)):
            with self.assertRaisesRegex(app.ProxyError, "Нет сохранённых изменений"):
                app.root_draft(993)


class Terminal(io.StringIO):
    def isatty(self):
        return True


class ManagedTests(unittest.TestCase):
    def check_run(self, answers, codes):
        old = app.validate_settings({})
        new = {**old, "http_port": 19083}
        with patch.object(app.sys, "stdin", Terminal()), patch.object(app.sys, "stdout", Terminal()), patch.object(app.subprocess, "run", side_effect=[subprocess.CompletedProcess([], code) for code in codes]) as run, patch.object(app, "root_draft", return_value=(old, new)), patch.object(app.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=993)), patch.object(app, "settings", return_value=old), patch.object(app, "root_input", side_effect=answers), patch.object(app, "apply_settings", return_value="OK") as apply:
            result = app.managed_tui("203.0.113.1")
        self.assertIn("--pty", run.call_args_list[0].args[0])
        self.assertIn("--managed-session", run.call_args_list[0].args[0])
        return result, apply, old, new, run

    def test_apply_requires_operator_confirmation_and_returns_to_settings(self):
        result, apply, old, new, run = self.check_run(["y", ""], [42, 0])
        self.assertEqual(result, 0)
        apply.assert_called_once_with("203.0.113.1", False, expected_draft=(old, new))
        self.assertIn("--settings-page", run.call_args_list[1].args[0])

    def test_cancel_does_not_apply(self):
        result, apply, _, _, _ = self.check_run(["n", ""], [42, 0])
        self.assertEqual(result, 0)
        apply.assert_not_called()

    def test_ctrl_c_does_not_apply(self):
        result, apply, _, _, _ = self.check_run([], [130])
        self.assertEqual(result, 130)
        apply.assert_not_called()


if __name__ == "__main__":
    unittest.main()
