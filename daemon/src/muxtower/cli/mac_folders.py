"""On a Mac, Documents, Desktop, Downloads and iCloud Drive are folders to work in like any other, but macOS may block
an agent muxtower's background service starts there. One started from the owner's terminal has the terminal's access,
and should keep it in a tmux server started there (not tried on a Mac yet)."""

import os
import shlex
import shutil
from collections.abc import Sequence
from pathlib import PurePath

from muxtower.infra.tmux import literal, plain

FOLDERS = (("Documents",), ("Desktop",), ("Downloads",), ("Library", "Mobile Documents"))
DEFAULT_SERVER = "default"

BLOCKED = """\
macOS may block an agent muxtower's background service starts here.
Start it from this terminal instead, with the terminal's own access:

  {command}
"""
ADOPTED = (
    "muxtower then finds it by itself: its state is read from the screen only, without hooks or muxtower's tools.\n"
)
NOT_ADOPTED = 'muxtower would not find it there: "default" is not in `adopt_sockets` of its config.\n'
ASK = "Start it that way [Enter], in muxtower anyway [m], or not at all [q]: "
ASK_NOT_ADOPTED = "Start it in muxtower anyway [m], or not at all [Enter]: "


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


def tmux_command(binary: str, args: Sequence[str], name: str | None, detach: bool) -> list[str]:
    """As tmux takes it, for this folder: with no `-c` it is the one this process is in, whatever its name."""
    options = [*(["-d"] if detach else []), *(["-s", plain(name)] if name else [])]
    return ["tmux", "new", *options, *(literal(arg) for arg in (binary, *args))]


def offer(command: list[str], adopted: bool) -> str:
    """Says why, and asks: "terminal" (run `command` in its place), "muxtower" or "stop"."""
    print(BLOCKED.format(command=shlex.join(command)))
    print(ADOPTED if adopted else NOT_ADOPTED)
    try:
        said = input(ASK if adopted else ASK_NOT_ADOPTED).strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return "stop"
    if said == "m":
        return "muxtower"
    return "terminal" if adopted and not said else "stop"


def start_in_terminal(command: list[str]) -> None:
    """In place of this process, on the default tmux server, from inside another tmux too."""
    env = {key: value for key, value in os.environ.items() if key != "TMUX"}
    os.execve(shutil.which("tmux") or "tmux", command, env)  # noqa: S606 - no shell
