"""Exercise the actual upgrade script without touching the host installation."""
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
import uuid

SOURCE = Path(__file__).resolve().parents[1]


class Upgrades(unittest.TestCase):
    def test_supported_versions_and_repeat_install(self):
        for version in ("0.5.0", "0.5.1", "0.6.0", "0.7.0", "0.7.1", "0.7.2", "0.7.3", "0.7.4", "0.7.5", "0.7.6"):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                binary = root / "bin"
                config = root / "config"
                binary.mkdir()
                config.mkdir()
                script = (SOURCE / "upgrade.sh").read_text()
                script = script.replace("/usr/local/bin", str(binary)).replace("/etc/proxyterm", str(config))
                script = script.replace('[[ $EUID -eq 0 ]]', 'true')
                script = script.replace('$(stat -c %u "$target") == 0', '1 == 1')
                script = script.replace(f'$(stat -c %u {config}) == 0', '1 == 1')
                script = script.replace('chown root:proxyterm', 'true')
                script = script.replace('install -o root -g root', 'install')
                (root / "upgrade.sh").write_text(script)
                shutil.copyfile(SOURCE / "proxyterm.py", root / "proxyterm.py")
                target = binary / "proxyterm"
                original = f'#!/bin/sh\necho {version}\n'
                target.write_text(original)
                target.chmod(0o755)
                settings = config / "settings.json"
                settings.write_text('{"http_port": 19999}')
                file = config / "installation-id"
                if version in ("0.7.0", "0.7.1", "0.7.2", "0.7.3", "0.7.4", "0.7.5", "0.7.6"):
                    existing = str(uuid.uuid4())
                    file.write_text(existing)
                    file.chmod(0o640)
                for attempt in range(2):
                    result = subprocess.run(["bash", str(root / "upgrade.sh")],
                                            capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                    self.assertEqual(target.read_bytes(), (SOURCE / "proxyterm.py").read_bytes())
                    self.assertEqual((binary / f"proxyterm-v{version}.bak").read_text(), original)
                    self.assertEqual(settings.read_text(), '{"http_port": 19999}')
                    if version in ("0.7.0", "0.7.1", "0.7.2", "0.7.3", "0.7.4", "0.7.5", "0.7.6"):
                        self.assertEqual(file.read_text(), existing)
                    self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o640)
                    if attempt == 0:
                        identifier = file.read_text().strip()
                        self.assertEqual(uuid.UUID(identifier).version, 4)
                    self.assertEqual(identifier, file.read_text().strip())
