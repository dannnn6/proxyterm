"""Exercise the actual Mihomo download, process and sockets without a live account."""
from pathlib import Path
import socket
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
from engine import Engine  # noqa: E402


def main():
    with tempfile.TemporaryDirectory() as folder:
        engine = Engine(Path(folder))
        engine.install()
        engine.import_profile(
            "vless://00000000-0000-4000-8000-000000000001@127.0.0.1:29999"
            "?encryption=none&security=none&type=tcp#Smoke", "link")
        try:
            # This node intentionally has no upstream. Only test the local listeners.
            engine.start((28082, 28083), -1)
            with socket.create_connection(("127.0.0.1", 28082), timeout=4) as socks:
                socks.sendall(b"\x05\x01\x00")
                with socks.makefile("rb") as stream:
                    if stream.read(2) != b"\x05\x00":
                        raise RuntimeError("The SOCKS5 listener did not accept negotiation")
            with socket.create_connection(("127.0.0.1", 28083), timeout=4) as http:
                http.sendall(b"CONNECT example.invalid:443 HTTP/1.1\r\n"
                             b"Host: example.invalid:443\r\n\r\n")
                if not http.recv(256).startswith(b"HTTP/"):
                    raise RuntimeError("No HTTP proxy response")
        finally:
            engine.stop()
        if engine.running:
            raise RuntimeError("Mihomo still running after stop")
        print("Desktop core downloaded and verified. Both local protocols answered.")


if __name__ == "__main__":
    main()
