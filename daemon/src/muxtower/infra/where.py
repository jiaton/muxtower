"""Where a path really is, told by a process of its own (`bounded.py`): this file is also what that process runs, with
the standard library only."""

import json
import os
import sys
from typing import NamedTuple


class Where(NamedTuple):
    real: str  # its links followed
    folder: str  # the folder that is in, or the nearest one above that is there


def where(path: str) -> Where:
    """Blocking, a few seconds at most. `bounded.Unread` when it cannot be told."""
    from muxtower.infra import bounded

    try:
        # Isolated and without site-packages: it starts sooner, and imports nothing from the folder it runs in.
        done = bounded.run(os.path.dirname(path), [sys.executable, "-I", "-S", "-X", "utf8", __file__, path], {})
        return Where(*json.loads(done.stdout))
    except (bounded.NoCommand, ValueError, TypeError) as exc:
        raise bounded.Unread from exc


def _look(path: str) -> tuple[str, str]:
    real = os.path.realpath(path)
    folder = os.path.dirname(real)
    while folder != os.path.dirname(folder):
        try:
            os.stat(os.path.join(folder, "."))
            break
        except (FileNotFoundError, NotADirectoryError):  # not made yet; any other error is no answer
            folder = os.path.dirname(folder)
    return real, folder


if __name__ == "__main__":
    json.dump(_look(sys.argv[1]), sys.stdout)
