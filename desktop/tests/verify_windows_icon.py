"""Verify that PyInstaller embedded each image from the project ICO in the EXE."""
from pathlib import Path
import struct
import sys


def verify(executable: Path) -> None:
    icon = (Path(__file__).resolve().parents[1] / "proxyterm-desktop.ico").read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", icon)
    if reserved or kind != 1 or not count:
        raise ValueError("Invalid ICO header")
    binary = executable.read_bytes()
    for index in range(count):
        size, offset = struct.unpack_from("<II", icon, 6 + index * 16 + 8)
        image = icon[offset:offset + size]
        if not size or len(image) != size or image not in binary:
            raise ValueError(f"Missing or invalid icon image {index + 1}")
    print(f"Verified all {count} icon images in {executable.name}")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
