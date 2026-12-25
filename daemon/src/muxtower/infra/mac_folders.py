"""On a Mac, Documents, Desktop, Downloads and iCloud Drive are folders to work in like any other, but macOS may block
an agent muxtower's background service starts there."""

import os
import sys
from collections.abc import Sequence
from pathlib import PurePath

FOLDERS = (("Documents",), ("Desktop",), ("Downloads",), ("Library", "Mobile Documents"))


def is_mac() -> bool:
    return sys.platform == "darwin"


def may_be_blocked(folder: str, homes: Sequence[str]) -> bool:
    """Whether `folder` is, or is in, one of them under one of `homes`, by its path (macOS tells no capitals apart)."""
    parts = _parts(folder)
    return any(parts[: len(top)] == top for home in homes for name in FOLDERS if (top := _parts(home, *name)))


def _parts(*path: str) -> tuple[str, ...]:
    return tuple(part.casefold() for part in PurePath(*path).parts)


def own_homes() -> list[str]:
    """The home folder as it is written, and where it really is (a link to another disk)."""
    home = os.path.expanduser("~")
    return list(dict.fromkeys([home, os.path.realpath(home)]))


def blocked_here(folder: str) -> bool:
    """Whether this machine may block an agent the background service starts in `folder`."""
    return is_mac() and may_be_blocked(folder, own_homes())
