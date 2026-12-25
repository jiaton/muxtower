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
from dataclasses import dataclass
from pathlib import Path

from muxtower.updates.install import PACKAGE

_FLAG = "--no-cache-dir"
_ERROR = "cannot safely change pipx's cache setting"


def _read(path: Path) -> tuple[bytes, os.stat_result]:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
            or not info.st_mode & stat.S_IWUSR
        ):
            raise OSError(_ERROR)
        return f.read(), info


@dataclass(frozen=True, repr=False)
class Change:
    path: Path
    info: os.stat_result
    data: bytes

    def apply(self) -> None:
        """Replace last, so an error here means the live record has not changed by our hand."""
        fd, temp = tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(self.data)
                f.flush()
                os.fchmod(f.fileno(), self.info.st_mode & 0o777)
                os.fsync(f.fileno())
            now = self.path.lstat()
            if not os.path.samestat(self.info, now) or now.st_ctime_ns != self.info.st_ctime_ns:
                raise OSError(_ERROR)
            os.replace(temp, self.path)
        except OSError:
            Path(temp).unlink(missing_ok=True)
            raise OSError(_ERROR) from None


def prepare(path: Path, version: str, snapshot: Path | None) -> Change | None:
    removing = snapshot is not None
    try:
        data, info = _read(path)
        if snapshot is not None and data != _read(snapshot / path.name)[0]:
            raise OSError(_ERROR)
        record = json.loads(data)
    except (OSError, ValueError, RecursionError):
        raise OSError(_ERROR) from None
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
        return None
    main["pip_args"] = [] if removing else [_FLAG]
    return Change(path, info, json.dumps(record, indent=4).encode())


def restore(path: Path, version: str) -> None:
    change = prepare(path, version, None)
    if change is None:
        raise OSError(_ERROR)
    change.apply()
