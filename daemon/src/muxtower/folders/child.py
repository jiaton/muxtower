"""One listing, in a process of its own (`lister.py` starts it, by this file's path, and kills it when it takes too
long): what is typed comes on stdin, the matching folders go to stdout as JSON. Standard library only, and nothing
of muxtower's: it starts for every pause in typing."""

import json
import os
import sys
import unicodedata

MAX_READ = 5000  # entries looked at in one folder, in the order the disk gives them: a match after them is not found
MAX_FOUND = 30


def _folded(name: str) -> str:
    """As compared: any case, and one form for an accent, which macOS may keep as a letter and a mark."""
    return unicodedata.normalize("NFC", name).lower()


def matching(typed: str) -> list[str]:
    """The folders in the one `typed` is in whose names start with its last part (any case), spelled in full: by
    name, hidden ones only when that part starts with a dot. None for a path not given in full, or one that cannot
    be read."""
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
    found: list[str] = []
    for entry in sorted(names, key=lambda e: (_folded(e.name), e.name)):
        try:
            if entry.is_dir():  # a link to a folder too
                found.append(os.path.join(parent, entry.name))
        except OSError:
            continue
        if len(found) == MAX_FOUND:
            break
    return found


if __name__ == "__main__":
    os.nice(10)
    json.dump(matching(sys.stdin.read()), sys.stdout)
