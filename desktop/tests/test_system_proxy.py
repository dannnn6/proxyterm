"""Use an in-memory WinINet surrogate except on an explicitly opted-in GitHub runner."""
from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import system_proxy as proxy


ORIGINAL = proxy._Settings(15, "http=intranet.invalid:81;https=corp.invalid:82",
                           "*.corp.invalid;<local>", "https://example.invalid/private.pac")


class FakeInternet:
    def __init__(self):
        self.current = ORIGINAL
        self.writes = []
        self.refresh_count = 0

    def read(self):
        return self.current

    def write(self, snapshot):
        self.writes.append(snapshot)
        self.current = snapshot

    def refresh(self):
        self.refresh_count += 1

    def protect(self, data, *, decrypt=False):
        # Verify the journal passes through protection in both directions.
        return data[::-1]


class SystemProxyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.api = FakeInternet()
        self.client = proxy.SystemProxy(self.root, backend=self.api)

    def test_round_trip_flags_pac_bypass_exactly(self):
        self.assertFalse(self.client.recover())
        self.assertFalse(self.client.active())
        self.client.enable(28083)
        self.assertTrue(self.client.active())
        self.assertEqual(self.api.current.server, "127.0.0.1:28083")
        self.assertEqual(self.api.current.flags, 3)
        self.assertFalse(self.api.current.pac)
        self.assertNotIn(b"private.pac", self.client.path.read_bytes())
        self.assertTrue(self.client.restore())
        self.assertEqual(self.api.current, ORIGINAL)
        self.assertFalse(self.client.path.exists())
        self.assertFalse(self.client.restore())
        self.assertEqual(self.api.refresh_count, 2)

    def test_crash_recovery_and_exclusive_journal(self):
        self.client.enable(28083)
        second = proxy.SystemProxy(self.root, backend=self.api)
        with self.assertRaises(proxy.SystemProxyError):
            second.enable(28084)
        self.assertEqual(len(self.api.writes), 1)
        self.assertTrue(second.recover())
        self.assertEqual(self.api.current, ORIGINAL)

    def test_fault_before_apply_and_after_restore(self):
        self.client._save(ORIGINAL, 28083)
        self.assertTrue(self.client.recover())
        self.assertEqual(self.api.writes, [])
        self.client.enable(28083)
        with patch.object(self.api, "refresh", side_effect=OSError):
            with self.assertRaises(proxy.SystemProxyError) as err:
                self.client.restore()
        self.assertTrue(err.exception.retryable)
        self.assertTrue(self.client.path.exists())
        self.assertEqual(self.api.current, ORIGINAL)
        self.assertTrue(self.client.recover())
        self.assertFalse(self.client.path.exists())

    def test_external_change_wins(self):
        self.client.enable(28083)
        external = replace(ORIGINAL, server="third-party.invalid:1234")
        self.api.current = external
        self.assertFalse(self.client.active())
        with self.assertRaises(proxy.SystemProxyError) as err:
            self.client.recover()
        self.assertFalse(err.exception.retryable)
        self.assertEqual(self.api.current, external)
        self.assertFalse(self.client.path.exists())
        self.assertFalse(self.client.recover())

    def test_external_change_still_using_proxyterm(self):
        self.client.enable(28083)
        external = replace(self.api.current, bypass="another.invalid")
        self.api.current = external
        with self.assertRaises(proxy.SystemProxyError) as err:
            self.client.restore()
        self.assertTrue(err.exception.retryable)
        self.assertEqual(self.api.current, external)
        self.assertTrue(self.client.path.exists())
        self.api.current = replace(external, flags=1)
        with self.assertRaises(proxy.SystemProxyError) as err:
            self.client.restore()
        self.assertFalse(err.exception.retryable)
        self.assertFalse(self.client.path.exists())

    def test_protocol_mapping_preserves_active_endpoint_only(self):
        self.client.enable(28083)
        self.api.current = replace(self.api.current, server="http=127.0.0.1:28083;https=127.0.0.1:28083")
        with self.assertRaises(proxy.SystemProxyError) as err:
            self.client.restore()
        self.assertTrue(err.exception.retryable)
        self.assertTrue(self.client.path.exists())
        self.api.current = replace(self.api.current, server="http=127.0.0.1:2808;https=127.0.0.1:28084")
        with self.assertRaises(proxy.SystemProxyError) as err:
            self.client.restore()
        self.assertFalse(err.exception.retryable)
        self.assertFalse(self.client.path.exists())

    def test_partial_apply_archives_backup(self):
        def partial(snapshot):
            self.api.current = replace(ORIGINAL, bypass=snapshot.bypass)
            raise OSError
        with patch.object(self.api, "write", side_effect=partial), self.assertRaises(proxy.SystemProxyError):
            self.client.enable(28083)
        self.assertFalse(self.client.path.exists())
        self.assertEqual(len(list(self.root.glob("system-proxy-review-*.dpapi"))), 1)
        self.assertFalse(self.client.recover())

    def test_truncated_backup_prevents_write(self):
        with patch.object(proxy.os, "fsync", side_effect=lambda fd: os.ftruncate(fd, 0)):
            with self.assertRaises(proxy.SystemProxyError):
                self.client.enable(28083)
        self.assertEqual(self.api.writes, [])
        self.assertFalse(self.client.path.exists())

    def test_external_change_before_apply(self):
        with patch.object(self.api, "read", side_effect=[ORIGINAL, replace(ORIGINAL, flags=1)]):
            with self.assertRaises(proxy.SystemProxyError):
                self.client.enable(28083)
        self.assertFalse(self.client.path.exists())
        self.assertEqual(self.api.writes, [])

    def test_bad_port_or_protection_failure_cannot_apply(self):
        for value in (0, 1000, True, 90000, "1234"):
            with self.assertRaises(proxy.SystemProxyError):
                self.client.enable(value)
        with patch.object(self.api, "protect", side_effect=OSError("private.pac")):
            with self.assertRaises(proxy.SystemProxyError) as err:
                self.client.enable(28083)
        self.assertNotIn("private.pac", str(err.exception))
        self.assertEqual(self.api.writes, [])

    def test_apply_failure_after_write_rolled_back(self):
        with patch.object(self.api, "refresh", side_effect=[OSError, None]):
            with self.assertRaises(proxy.SystemProxyError):
                self.client.enable(28083)
        self.assertEqual(self.api.current, ORIGINAL)
        self.assertFalse(self.client.path.exists())

    def test_failed_restore_preserves_journal(self):
        self.client.enable(28083)
        for method in ("read", "write"):
            with patch.object(self.api, method, side_effect=OSError("private.pac")):
                with self.assertRaises(proxy.SystemProxyError) as err:
                    self.client.restore()
            self.assertNotIn("private.pac", str(err.exception))
            self.assertTrue(self.client.active())
        self.assertTrue(self.client.recover())

    def test_damaged_journal_never_applied(self):
        self.client.path.write_bytes(b"bad")
        with self.assertRaises(proxy.SystemProxyError):
            self.client.recover()
        self.assertEqual(self.api.writes, [])
        self.assertTrue(self.client.path.exists())

    @unittest.skipIf(os.name == "nt", "Non-Windows behavior")
    def test_linux_no_side_effects(self):
        client = proxy.SystemProxy(self.root)
        self.assertFalse(client.recover())
        self.assertFalse(client.active())
        self.assertFalse(client.restore())
        with self.assertRaises(proxy.SystemProxyError):
            client.enable(28083)
        self.assertEqual(list(self.root.iterdir()), [])


@unittest.skipUnless(os.name == "nt" and os.getenv("GITHUB_ACTIONS") == "true"
                     and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
                     and os.getenv("PROXYTERM_WINDOWS_SYSTEM_PROXY_TEST") == "1",
                     "Requires an opted-in, disposable GitHub Windows runner")
class WinInetSmoke(unittest.TestCase):
    def test_real_windows_proxy(self):
        with tempfile.TemporaryDirectory() as temp:
            api = proxy._WinInet()
            saved = api.read()
            client = proxy.SystemProxy(temp)
            try:
                client.enable(28083)
                self.assertTrue(api.read() == proxy._target(28083), "LAN settings differ")
                self.assertTrue(client.active())
            finally:
                client.restore()
            self.assertTrue(api.read() == saved, "Previous LAN settings were not restored")


if __name__ == "__main__":
    unittest.main()
