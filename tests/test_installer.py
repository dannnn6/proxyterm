"""Exercise the installer flow in a disposable tree with fake system commands.

No network, user creation, systemd changes, or privileged execution occur.
The real checksum and subscription normalization run against test fixtures.
"""
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

SOURCE = Path(__file__).resolve().parents[1]
PIN = "5777e4707c64d3b49767509e052783345353d676df04652c50ac4795526f2f0d"


class InstallerTests(unittest.TestCase):
    def run_install(self, *, bad_digest=False, send_hwid=False, answers=None,
                    url_text="https://example.invalid/subscription-token", seed=None):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixtures = root / "fixtures"
            fixtures.mkdir()
            engine = fixtures / "engine.gz"
            engine.write_bytes(gzip.compress(b"test engine, not executable"))
            digest = hashlib.sha256(engine.read_bytes()).hexdigest()
            (fixtures / "nodes.txt").write_text("ss://fixture-value@example.invalid:443#test\n")
            url = fixtures / "subscription.url"
            url.write_text(url_text + "\n")
            if bad_digest:
                engine.write_bytes(b"corrupt")
            install_root = root / "installed"
            (install_root / "usr/local/bin").mkdir(parents=True)
            (install_root / "etc/systemd/system").mkdir(parents=True)
            tmp = root / "tmp"
            tmp.mkdir()
            copy = root / "source"
            copy.mkdir()
            shutil.copyfile(SOURCE / "proxyterm.py", copy / "proxyterm.py")
            shutil.copytree(SOURCE / "systemd", copy / "systemd")
            script = (SOURCE / "install.sh").read_text()
            script = script.replace('[[ $EUID -eq 0 ]]', 'true', 1)
            script = script.replace('[[ -d /run/systemd/system ]]', 'true', 1)
            for path in ("/opt/proxyterm", "/etc/proxyterm", "/var/lib/proxyterm", "/usr/local/bin/proxyterm", "/etc/systemd/system"):
                script = script.replace(path, str(install_root) + path)
            if answers is not None:
                script = script.replace("[[ -t 0 && -t 1 ]]", "true")
            script = script.replace(PIN, digest)
            (copy / "install.sh").write_text(script)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            log = root / "commands.log"

            def stub(name, text):
                file = bin_dir / name
                file.write_text(text)
                file.chmod(0o755)

            stub("systemctl", '#!/bin/bash\nprintf "systemctl %s\\n" "$*" >> "$MOCK_LOG"\n')
            stub("useradd", '#!/bin/bash\nprintf "useradd\\n" >> "$MOCK_LOG"\n')
            stub("getent", '#!/bin/bash\nexit 2\n')
            stub("install", '''#!/usr/bin/python3
import os, sys
args = []
it = iter(sys.argv[1:])
for arg in it:
    if arg in ("-o", "-g"):
        next(it)
    else:
        args.append(arg)
os.execv("/usr/bin/install", ["install", *args])
''')
            stub("curl", '''#!/usr/bin/python3
import os, shutil, sys
from pathlib import Path
args = sys.argv[1:]
assert "--disable" in args and "--proto" in args and "--proto-redir" in args
out = Path(args[args.index("--output") + 1])
name = {"mihomo.gz": "engine.gz", "subscription.txt": "nodes.txt"}[out.name]
shutil.copyfile(Path(os.environ["FIXTURES"]) / name, out)
if out.name == "subscription.txt":
    assert "--dump-header" in args
    private = Path(args[args.index("--config") + 1]).read_text()
    assert "subscription-token" not in repr(args)
    if os.environ["SEND_ID"] == "yes":
        identifier = (out.parent / "installation-id").read_text().strip()
        assert identifier not in repr(args) and "X-HWID: " + identifier in private
        assert args[args.index("--max-redirs") + 1] == "0"
    else:
        assert "X-HWID" not in private
    print("HTTP/2 200")
    print("X-HWID-Active: true")
    print("Set-Cookie: test-token")
with open(os.environ["MOCK_LOG"], "a") as f:
    f.write("curl " + out.name + "\\n")
''')
            stub("python3", f'''#!/bin/bash
# Skip actual kernel port binding and live Mihomo verification only.
if [[ " $* " == *" - "* ]]; then
    code=$(cat)
    if [[ "$code" == *'sock.bind'* || "$code" == *'app["verify_core"]'* ]]; then
        exit 0
    fi
    printf '%s\\n' "$code" | {sys.executable} "$@"
else
    exec {sys.executable} "$@"
fi
''')
            env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ["PATH"],
                       FIXTURES=str(fixtures), MOCK_LOG=str(log), TMPDIR=str(tmp),
                       SEND_ID="yes" if send_hwid else "no")
            options = ["--no-tui"]
            if answers is None:
                options += ["--url-file", str(url)]
            if seed is not None:
                (fixtures / "nodes.txt").write_text(seed)
                options += ["--seed", str(fixtures / "nodes.txt")]
            if send_hwid:
                options.append("--send-hwid")
            result = subprocess.run(["bash", str(copy / "install.sh"), *options],
                                    capture_output=True, text=True, env=env, timeout=20, input=answers)
            commands = log.read_text().splitlines() if log.exists() else []
            config = install_root / "etc/proxyterm/settings.json"
            exists = config.exists()
            if exists:
                identifier = (config.parent / "installation-id").read_text().strip()
                self.assertEqual(uuid.UUID(identifier).version, 4)
                self.assertNotIn(identifier, result.stdout + result.stderr)
                self.assertEqual(json.loads(config.read_text())["send_hwid"], send_hwid)
                flag = install_root / "var/lib/proxyterm/provider-hwid"
                if seed is None:
                    self.assertEqual(flag.read_text(), "x-hwid-active")
                else:
                    self.assertFalse(flag.exists())
                self.assertEqual((config.parent / "subscription.url").read_text().strip(), url_text)
            return result, commands, exists

    def test_single_install_flow_downloads_verifies_starts_and_enables(self):
        result, calls, exists = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertTrue(exists)
        self.assertEqual(calls, ["curl mihomo.gz", "curl subscription.txt", "useradd", "systemctl daemon-reload",
                                 "systemctl start proxyterm.service", "systemctl enable proxyterm.service",
                                 "systemctl enable --now proxyterm-update.timer"])

    def test_send_installation_id_only_by_explicit_consent(self):
        result, calls, exists = self.run_install(send_hwid=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertTrue(exists)

    def test_unsupported_local_url_or_seed_does_not_download(self):
        for option in ({"url_text": "  cRyPt5://private-fixture  "}, {"seed": "HAPP://Crypt5/private-fixture"}):
            result, calls, exists = self.run_install(**option)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Crypt5", result.stderr)
            self.assertNotIn("private-fixture", result.stdout + result.stderr)
            self.assertEqual(calls, [])
            self.assertFalse(exists)

    def test_interactive_retry_hides_url(self):
        answers = "http://example.invalid\nHapp://Crypt5/private-fixture\nhttps://example.invalid/subscription-token\n"
        result, calls, exists = self.run_install(answers=answers)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Crypt5", result.stderr)
        self.assertNotIn("private-fixture", result.stdout + result.stderr)
        self.assertNotIn("subscription-token", result.stdout + result.stderr)
        self.assertEqual(calls.count("curl subscription.txt"), 1)
        self.assertTrue(exists)

    def test_interactive_retry_can_cancel(self):
        result, calls, exists = self.run_install(answers="crypt5://private-fixture\n\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("отменена", result.stderr)
        self.assertEqual(calls, [])
        self.assertFalse(exists)

    def test_valid_local_seed_without_subscription_download(self):
        result, calls, exists = self.run_install(seed="ss://fixture-value@example.invalid:443#test")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("curl subscription.txt", calls)
        self.assertTrue(exists)

    def test_wrong_digest_aborts_before_system_changes(self):
        result, calls, exists = self.run_install(bad_digest=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, ["curl mihomo.gz"])
        self.assertFalse(exists)


if __name__ == "__main__":
    unittest.main()
