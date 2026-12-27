import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import proxyterm as app


class JournalTests(unittest.TestCase):
    def test_core_ndjson_and_filter(self):
        journal = app.LiveJournal(capacity=3)
        journal.consume_line(json.dumps({"type": "info", "payload": "[TCP] local --> example.invalid:443"}).encode())
        journal.consume_line(b'{"type":"warning","payload":"TLS handshake failed"}\n')
        journal.consume_line(b'not JSON')
        journal.consume_line(b'{"type":"info","payload":42}')
        events, _ = journal.snapshot()
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["source"], "CORE")
        self.assertEqual(events[1]["level"], "warning")
        rows = app.log_rows(events, 60, warnings_only=True)
        self.assertTrue(any("TLS handshake failed" in row[1] for row in rows))
        self.assertTrue(all(row[0] == "warning" for row in rows))

    def test_bounded_and_clear(self):
        journal = app.LiveJournal(capacity=2)
        for i in range(5):
            journal.add("APP", "info", f"event {i}")
        self.assertEqual([x["text"] for x in journal.snapshot()[0]], ["event 3", "event 4"])
        journal.clear()
        self.assertEqual(len(journal.snapshot()[0]), 1)

    def test_redact_credential_tokens(self):
        sample = ("https://example.invalid/private-secret "
                  "vless://fake-uuid@example.invalid:443 "
                  "uuid=12345678-90ab-cdef-1234-567890abcdef "
                  "token=abc123 Authorization: Bearer xyz "
                  "?serverDescription=encoded-value")
        redacted = app.redact_log(sample)
        for secret in ("private-secret", "fake-uuid", "12345678", "abc123", "xyz", "encoded-value"):
            self.assertNotIn(secret, redacted)
        self.assertIn("[URL скрыт]", redacted)

    def test_export_is_private(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(app, "STATE", Path(temp)):
            journal = app.LiveJournal()
            journal.add("APP", "warning", "test")
            path = journal.export()
            self.assertIn("WARNING", path.read_text())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_http_stream_reconnect_and_parser(self):
        class FakeSocket:
            def settimeout(self, value):
                pass
            def connect(self, value):
                self.path = value
            def close(self):
                pass
        class FakeResponse:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                pass
            def readline(self, limit):
                journal.stopping.set()
                return b'{"type":"warning","payload":"dial timeout"}\n'
        class FakeConnection:
            def __init__(self, host):
                pass
            def request(self, method, path, headers):
                self.called = (method, path)
                self.assert_path()
            def assert_path(self):
                assert self.called == ("GET", "/logs?level=info")
            def getresponse(self):
                return FakeResponse()
            def close(self):
                pass
        journal = app.LiveJournal()
        with patch.object(app.socket, "socket", return_value=FakeSocket()), patch.object(app.http.client, "HTTPConnection", FakeConnection):
            journal._run()
        events, _ = journal.snapshot()
        self.assertTrue(any(e["source"] == "CORE" and e["text"] == "dial timeout" for e in events))

    def test_scroll_freeze(self):
        with patch.object(app, "settings", return_value={"socks_port":18082,"http_port":18083}), patch.object(app, "read_record", return_value={}), patch.object(app, "cache_summary", return_value={}):
            ui = app.Dashboard()
        ui.log_height = 2
        for i in range(10):
            ui.journal.add("CORE", "info", f"event {i}")
        ui.scroll_log(1)
        self.assertIsNotNone(ui.log_frozen)
        ui.journal.add("CORE", "info", "new")
        self.assertNotEqual(ui.journal_events()[0][-1]["text"], "new")
        ui.follow_log()
        self.assertEqual(ui.journal_events()[0][-1]["text"], "new")


if __name__ == "__main__":
    unittest.main()
