"""Let pipx's uv upgrade use the cache filled by runpip, just for this install.

Old node updates left --no-cache-dir in pipx's record. Only upgrade replays it. An empty
--pip-args falls back to that record and a nonempty override sticks. Between the rollback
marker and verification, temporarily take out just that singleton, then put it back in
pipx's *new* record. Any interruption or failure restores the entire original environment.
"""

import json
import os
import stat
import tempfile
from pathlib import Path

from muxtower.updates.install import PACKAGE

_FLAG = "--no-cache-dir"
_ERROR = "cannot safely change pipx's cache setting"


def _read(path: Path) -> tuple[bytes, os.stat_result]:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
            raise OSError(_ERROR)
        return f.read(), info


def _replace(path: Path, info: os.stat_result, data: str) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data.encode())
            f.flush()
            os.fchmod(f.fileno(), info.st_mode & 0o777)
            os.fsync(f.fileno())
            now = path.lstat()
            if not os.path.samestat(info, now) or now.st_ctime_ns != info.st_ctime_ns:
                raise OSError(_ERROR)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def _change(path: Path, version: str, snapshot: Path | None) -> bool:
    removing = snapshot is not None
    data, info = _read(path)
    record = json.loads(data)
    main = record.get("main_package") if isinstance(record, dict) else None
    if not (
        isinstance(main, dict)
        and record.get("backend") == "uv"
        and main.get("package") == PACKAGE
        and main.get("package_version") == version
        and (
            main.get("package_or_url") == PACKAGE
            or (removing and main.get("package_or_url") == f"{PACKAGE}=={version}")
        )
        and main.get("pinned", False) is False
        and main.get("pip_args") == ([_FLAG] if removing else [])
    ):
        return False
    if snapshot is not None and data != _read(snapshot / path.name)[0]:
        raise OSError(_ERROR)
    main["pip_args"] = [] if removing else [_FLAG]
    _replace(path, info, json.dumps(record, indent=4))
    return True


def suppress(path: Path, version: str, snapshot: Path) -> bool:
    try:
        return _change(path, version, snapshot)
    except (OSError, ValueError, RecursionError):
        raise OSError(_ERROR) from None


def restore(path: Path, version: str) -> None:
    try:
        if _change(path, version, None):
            return
    except (OSError, ValueError, RecursionError):
        raise OSError(_ERROR) from None
    raise OSError(_ERROR)
