"""Produce identical zip bytes for identical signed bundles. Never run the helper."""

import hashlib
import sys
import zipfile
from pathlib import Path

APP = "muxtower helper.app"
FILES = {
    "Contents/Info.plist": 0o644,
    "Contents/MacOS/muxtower helper": 0o755,
    "Contents/_CodeSignature/CodeResources": 0o644,
}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def package(folder: Path) -> None:
    app = folder / APP
    expected = {app / name for name in FILES}
    directories = {app, app / "Contents", app / "Contents/MacOS", app / "Contents/_CodeSignature"}
    if app.is_symlink() or set(app.rglob("*")) != (expected | directories) - {app}:
        raise ValueError("unexpected bundle contents")
    if any(path.is_symlink() or not path.is_dir() for path in directories):
        raise ValueError("unexpected bundle directory")
    if any(path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1 for path in expected):
        raise ValueError("expected only regular files with a single link")
    hashes = []
    archive = folder / "helper.zip"
    with zipfile.ZipFile(archive, "x") as out:
        for name, mode in FILES.items():
            path = app / name
            entry = zipfile.ZipInfo(f"{APP}/{name}", (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (0o100000 | mode) << 16
            data = path.read_bytes()
            out.writestr(entry, data)
            hashes.append(f"{digest(data)}  {entry.filename}")
    hashes.append(f"{digest(archive.read_bytes())}  {archive.name}")
    (folder / "SHA256SUMS").write_text("\n".join(hashes) + "\n", encoding="ascii")


if __name__ == "__main__":
    package(Path(sys.argv[1]))
