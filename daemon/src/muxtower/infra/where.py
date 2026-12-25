"""Where paths really are, told by a process of its own (`bounded.py`): this file is also what that process runs, with
the standard library only."""

import json
import os
import sys
from collections.abc import Sequence
from typing import NamedTuple


class Where(NamedTuple):
    real: str  # its links followed
    folder: str  # the folder that is in, or the nearest one above that is there


def where(paths: Sequence[str]) -> list[Where]:
    """Blocking, a few seconds at most: each of them, by one process. `bounded.Unread` when it cannot be told."""
    from muxtower.infra import bounded

    # Isolated and without site-packages: it starts sooner, and imports nothing from the folder it runs in.
    command = [sys.executable, "-I", "-S", "-X", "utf8", __file__, *paths]
    try:
        done = bounded.run(os.path.dirname(paths[0]), command, {})
        return [Where(*found) for found in json.loads(done.stdout)]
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
    json.dump([_look(path) for path in sys.argv[1:]], sys.stdout)
