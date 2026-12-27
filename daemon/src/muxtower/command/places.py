"""Where the command's socket is: daemon and command work it out alike, and try the places in this order.

1. `<state>/run/command.sock`.
2. `/tmp/muxtower-<uid>/<hash of the state folder>.sock`, where the first is too long for a socket's address or its file
   system holds no sockets or no private modes. `/tmp` itself, never `$TMPDIR`: a service's differs from a terminal's.

Its folder is this user's own and closed to everybody else (0700), and so is the socket (0600). Both are looked at
before they are used, as themselves: a link in their place is refused. `/tmp` may be one (macOS)."""

import hashlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path

LONGEST = 103  # bytes of a socket's path: 104 with its end on macOS, 108 on Linux
TMP = Path("/tmp")  # noqa: S108 - a folder of our own in it, checked before use


class Unusable(Exception):
    """This place cannot be used: why, for people."""


@dataclass(frozen=True)
class Place:
    socket: Path

    @property
    def folder(self) -> Path:
        return self.socket.parent

    @property
    def lock(self) -> Path:
        """Held by the daemon that listens here, for as long as it runs."""
        return self.socket.with_suffix(".lock")


def places(state_dir: Path, uids: list[int]) -> list[Place]:
    """`uids`: whose folder in /tmp, in this order."""
    state = os.path.realpath(state_dir)  # one folder, however each side writes it
    name = hashlib.sha256(os.fsencode(state)).hexdigest()[:16] + ".sock"
    found = [Path(state) / "run" / "command.sock", *(TMP / f"muxtower-{uid}" / name for uid in dict.fromkeys(uids))]
    return [Place(path) for path in found if len(os.fsencode(path)) <= LONGEST]


def owners(state_dir: Path) -> list[int]:
    """Whose daemon a command of this user may talk to: its own; root's commands also that of the state folder's owner
    (`sudo muxtower`, `docker exec` as root)."""
    me = os.geteuid()
    if me != 0:
        return [me]
    try:
        return list(dict.fromkeys([state_dir.stat().st_uid, me]))
    except OSError:
        return [me]


def _private(path: Path, allowed: list[int], kind: str) -> os.stat_result:
    try:
        found = path.lstat()
    except OSError as exc:
        raise Unusable(f"{path}: {exc.strerror or exc}") from exc
    if not (stat.S_ISDIR if kind == "folder" else stat.S_ISSOCK)(found.st_mode):
        raise Unusable(f"{path} is no {kind}")
    if found.st_uid not in allowed:
        raise Unusable(f"{path} belongs to another user")
    if found.st_mode & 0o077:
        raise Unusable(f"{path} is open to other users")
    return found


def private_folder(path: Path, allowed: list[int]) -> os.stat_result:
    return _private(path, allowed, "folder")


def private_socket(path: Path, allowed: list[int]) -> os.stat_result:
    return _private(path, allowed, "socket")
