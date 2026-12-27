from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, call
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import proxyterm as app


class ConnectionSwitchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        state = patch.object(app, "STATE", self.directory)
        state.start()
        self.addCleanup(state.stop)

    def test_pause_rejects_and_closes(self):
        group = {"now": "node-one", "all": [app.AUTO, app.PAUSED, "node-one"]}
        with patch.object(app, "group", return_value=group), patch.object(app, "request") as api:
            app.pause_proxy()
        self.assertEqual(api.call_args_list, [
            call("PUT", f"/proxies/{app.SELECT}", {"name": "REJECT"}),
            call("DELETE", "/connections"),
        ])
        self.assertIn("node-one", (self.directory / "resume-selection.json").read_text())

    def test_missing_reject_does_not_change_connection(self):
        with patch.object(app, "group", return_value={"now": app.AUTO, "all": [app.AUTO]}), patch.object(app, "request") as api:
            with self.assertRaises(app.ProxyError):
                app.pause_proxy()
            api.assert_not_called()

    def test_close_failure_not_reported_as_success(self):
        with patch.object(app, "group", return_value={"now": app.AUTO, "all": [app.AUTO, app.PAUSED]}), patch.object(app, "request", side_effect=[None, app.ProxyError("offline")]):
            with self.assertRaisesRegex(app.ProxyError, "старые соединения"):
                app.pause_proxy()

    def test_resume_restores_previous_or_auto(self):
        (self.directory / "resume-selection.json").write_text('{"name":"old-node"}')
        with patch.object(app, "group", return_value={"now": app.PAUSED}), patch.object(app, "provider_nodes", return_value=[{"name":"old-node"}]), patch.object(app, "select") as select:
            app.resume_proxy()
            select.assert_called_once_with("old-node")
        with patch.object(app, "group", return_value={"now": app.PAUSED}), patch.object(app, "provider_nodes", return_value=[{"name":"different"}]), patch.object(app, "select") as select:
            app.resume_proxy()
            select.assert_called_once_with(app.AUTO)

    def test_paused_update_is_skipped(self):
        with patch.object(app, "group", return_value={"now": app.PAUSED}), patch.object(app, "download") as download:
            self.assertIn("пропущено", app.update_subscription())
            download.assert_not_called()

    def test_null_connection_count_and_unknown_distinguish(self):
        with patch.object(app, "request", return_value={"connections": None}):
            self.assertEqual(app.connection_stats()["count"], 0)
        with patch.object(app, "request", return_value={}):
            self.assertIsNone(app.connection_stats()["count"])
        self.assertEqual(app.human_count(None), "—")

    def test_description_removed_only_for_display(self):
        self.assertEqual(app.display_name("Example?serverDescription=payload"), "Example")
        self.assertEqual(app.display_name("Example"), "Example")

    def test_paused_status(self):
        with patch.object(app, "settings", return_value={"socks_port":18082,"http_port":18083}), patch.object(app, "cache_summary", return_value={}), patch.object(app, "read_record", return_value={}):
            state = app.Dashboard()
        state.set_core({"nodes": [], "selected": app.PAUSED, "active": app.PAUSED, "stats": {}})
        self.assertEqual(state.traffic_status()[0], "ПРОКСИ ОТКЛЮЧЁН")
        self.assertEqual(state.actions()[0], ("Подключить", "toggle"))


if __name__ == "__main__":
    unittest.main()
