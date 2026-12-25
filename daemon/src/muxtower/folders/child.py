"""One listing, in a process of its own (`lister.py` starts it, by this file's path, and kills it when it takes too
long): what is typed comes on stdin, the matching folders go to stdout as JSON. Standard library only, and nothing
of muxtower's: it starts for every pause in typing. Its arguments are the folders of the home folder that are read only
once the path typed is in them (on a Mac, those macOS guards)."""

import json
import os
import sys
import unicodedata
from collections.abc import Sequence

MAX_READ = 5000  # entries looked at in one folder, in the order the disk gives them: a match after them is not found
MAX_FOUND = 30
MAX_LINKS = 40  # followed for one path, as the system does


def _folded(name: str) -> str:
    """As compared: any case, and one form for an accent, which macOS may keep as a letter and a mark."""
    return unicodedata.normalize("NFC", name).lower()


def _leads_into(path: str, guarded: Sequence[str]) -> str | None:
    """Which of the `guarded` folders `path` is, or is in, its links followed one by one: nothing in a guarded folder
    is looked at to tell."""
    home = os.path.expanduser("~")
    tops = {_folded(os.path.join(h, name)): name for h in (home, os.path.realpath(home)) for name in guarded}
    at, left, links = "/", path.split("/")[::-1], 0
    while left:
        part = left.pop()
        if part in ("", "."):
            continue
        if part == "..":
            at = os.path.dirname(at)
            continue
        at = os.path.join(at, part)
        if top := tops.get(_folded(at)):
            return top
        try:
            target = os.readlink(at)
        except OSError:  # no link
            continue
        links += 1
        if links > MAX_LINKS:
            return None
        at = "/" if target.startswith("/") else os.path.dirname(at)
        left += target.split("/")[::-1]
    return None


def matching(typed: str, guarded: Sequence[str] = ()) -> list[str]:
    """The folders in the one `typed` is in whose names start with its last part (any case), spelled in full: by
    name, hidden ones only when that part starts with a dot. None for a path not given in full, or one that cannot
    be read. Nothing in a `guarded` folder is looked at unless `typed` is in it: a link that leads into one is offered
    as it is, whatever it leads to."""
    path = os.path.expanduser("~/" if typed == "~" else typed)
    if not os.path.isabs(path):
        return []
    parent, start = os.path.split(path)
    wanted = _folded(start)
    names: list[os.DirEntry[str]] = []
    try:
        with os.scandir(parent) as entries:
            for read, entry in enumerate(entries):
                if read >= MAX_READ:
                    break
                if entry.name.startswith(".") and not start.startswith("."):
                    continue
                # A name that is no text (its bytes are not UTF-8) or has control characters cannot be typed either.
                if _folded(entry.name).startswith(wanted) and entry.name.isprintable():
                    names.append(entry)
    except (OSError, ValueError):
        return []
    inside = _leads_into(parent, guarded) if guarded else None
    others = [name for name in guarded if name != inside]
    found: list[str] = []
    for entry in sorted(names, key=lambda e: (_folded(e.name), e.name)):
        try:
            unseen = bool(others) and entry.is_symlink() and _leads_into(entry.path, others) is not None
            if unseen or entry.is_dir():  # a link to a folder too
                found.append(os.path.join(parent, entry.name))
        except OSError:
            continue
        if len(found) == MAX_FOUND:
            break
    return found


if __name__ == "__main__":
    os.nice(10)
    json.dump(matching(sys.stdin.read(), sys.argv[1:]), sys.stdout)
