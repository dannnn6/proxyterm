"""Linux host smoke test of the native executable and TUN file descriptor transfer."""
import array
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest
import uuid


class LauncherTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.launch = self.home / "launch"
        source = Path(__file__).parent / "native" / "launch.c"
        subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-std=c17", "-o",
                        self.launch, source], check=True)

    def test_proxy_mode(self):
        result = subprocess.run([self.launch, str(os.getpid()), "/bin/echo", self.home, "-"],
                                check=True, stdout=subprocess.PIPE, text=True)
        self.assertEqual(result.stdout.strip(), f"-d {self.home} -f config.yaml")

    def test_wrong_parent(self):
        result = subprocess.run([self.launch, "0", "/bin/echo", self.home, "-"])
        self.assertEqual(result.returncode, 2)

    def test_tun_descriptor(self):
        token = "pt-" + str(uuid.uuid4())
        target = self.home / "target"
        target.write_text("#!/bin/sh\ncat <&3\n")
        target.chmod(0o700)
        try:
            client = socket.socket(socket.AF_UNIX)
        except PermissionError as exc:
            self.skipTest(str(exc))
        with client, tempfile.TemporaryFile() as tun:
            tun.write(b"tun")
            tun.seek(0)
            child = subprocess.Popen([self.launch, str(os.getpid()), target, self.home, token],
                                     stdout=subprocess.PIPE)
            try:
                for _ in range(100):
                    try:
                        client.connect("\0" + token)
                        break
                    except ConnectionRefusedError:
                        time.sleep(0.01)
                else:
                    self.fail("launcher did not listen")
                descriptors = array.array("i", [tun.fileno()])
                client.sendmsg([b"."], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, descriptors)])
                data, _ = child.communicate(timeout=3)
                self.assertEqual(child.returncode, 0)
                self.assertEqual(data, b"tun")
            finally:
                child.kill()
                child.wait()


if __name__ == "__main__":
    unittest.main()
