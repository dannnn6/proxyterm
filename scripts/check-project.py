"""Fail when cross-platform release metadata or local documentation drifts."""
import ast
from pathlib import Path
import re
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "VERSION").read_text().strip()


def require(condition, reason):
    if not condition:
        raise SystemExit(reason)


def constants(filename):
    tree = ast.parse((ROOT / filename).read_text(encoding="utf-8"))
    return {
        node.targets[0].id: node.value.value for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
        and isinstance(node.value, ast.Constant)
    }


def main():
    require(re.fullmatch(r"\d+\.\d+\.\d+", VERSION), "Bad VERSION")
    desktop = constants("desktop/engine.py")
    require(constants("proxyterm.py")["VERSION"] == desktop["VERSION"] == VERSION,
            "Linux and desktop versions must match VERSION")
    manifest = ElementTree.parse(ROOT / "android/AndroidManifest.xml").getroot()
    namespace = "{http://schemas.android.com/apk/res/android}"
    require(manifest.get(namespace + "versionName") == VERSION, "Bad Android version")
    for filename in ["get.sh", "install.sh", "upgrade.sh", "android/build.sh",
                     "docs/release-notes.md", "CHANGELOG.md", "README.md"]:
        raw = (ROOT / filename).read_text(encoding="utf-8")
        require(VERSION in raw, f"Update {filename} for {VERSION}")
    installer = (ROOT / "install.sh").read_text(encoding="utf-8")
    require(f"mihomo_sha='{desktop['LINUX_SHA']}'" in installer, "Inconsistent Linux pins")
    require(f"mihomo-linux-amd64-v1-{desktop['CORE']}.gz" in installer,
            "Inconsistent Linux core versions")
    for folder in ["", "docs", "desktop", "android"]:
        for doc in (ROOT / folder).glob("*.md"):
            for target in re.findall(r"\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
                if target.startswith(("https://", "#", "mailto:")):
                    continue
                path = (doc.parent / target.split("#")[0]).resolve()
                require(path.is_relative_to(ROOT) and path.exists(), f"{doc.name}: {target}")
    print(f"ProxyTerm {VERSION}: version, Linux pins and document paths agree")


if __name__ == "__main__":
    main()
