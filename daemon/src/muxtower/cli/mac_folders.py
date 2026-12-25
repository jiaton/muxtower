"""`muxtower run` on a Mac in a folder macOS may block to what muxtower's background service starts
(`infra/mac_folders.py`): it starts the tmux server `TERMINAL_SERVER` from the owner's terminal, for the daemon to
launch in, so that the agent should keep the terminal's access (not tried on a Mac yet) and has its hooks and
muxtower's tools. Where that cannot work, it offers to start the agent from the terminal itself."""

import os
import shlex
import shutil
from collections.abc import Sequence
from typing import Any

from muxtower import __version__
from muxtower.cli.client import DaemonError, LocalDaemon
from muxtower.errors import ConflictCode
from muxtower.infra.tmux import OF_A_SESSION, STARTED_INSIDE_CLAUDE, TmuxCli, TmuxError, literal, matches, plain
from muxtower.terminal.ports import TERMINAL_SERVER

DEFAULT_SERVER = "default"

BLOCKED = """\
macOS may block an agent muxtower's background service starts here.
A project elsewhere in your home folder, such as ~/projects, normally needs no permission.
Start the agent from this terminal instead, with the terminal's own access:

  {command}
"""
ADOPTED = (
    "muxtower then finds it by itself: its state is read from the screen only, without hooks or muxtower's tools.\n"
)
NOT_ADOPTED = 'muxtower would not find it there: "default" is not in `adopt_sockets` of its config.\n'
ASK = "Start it that way [Enter], in muxtower anyway [m], or not at all [q]: "
ASK_NOT_ADOPTED = "Start it in muxtower anyway [m], or not at all [Enter]: "
ASK_DAEMON = "muxtower is not running. Start it? [Y/n]: "


class CannotWork(Exception):
    """The terminal's server is no way here; its words, if any, say why."""


def ready(daemon: LocalDaemon) -> bool:
    """The daemon runs: already, or started now that the owner said yes."""
    if not daemon.running():
        try:
            said = input(ASK_DAEMON).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return False
        if said not in ("", "y", "yes"):
            return False
    daemon.ensure_running()
    return True


def can_work(daemon: LocalDaemon) -> bool:
    """What can be known with nothing started. A server started inside Claude Code would keep its sandbox."""
    if STARTED_INSIDE_CLAUDE or not TmuxCli().can_keep_from_starting():
        return False
    return not daemon.running() or same_version(daemon)


def same_version(daemon: LocalDaemon) -> bool:
    """Another version may not know `terminal_server`, and refuses a request with a field it does not know."""
    return bool(daemon.request("GET", "/v1/health").get("version") == __version__)


def start_in_terminal_server(daemon: LocalDaemon, body: dict[str, Any]) -> Any:
    """The session as the daemon started it in the server this terminal starts, which closes with its last session.
    CannotWork: refused. Never sent again without the field here: it would start where macOS may block it."""
    if not same_version(daemon):
        raise CannotWork
    tmux = TmuxCli()
    try:
        tmux.hold_open(TERMINAL_SERVER)
    except TmuxError as exc:
        raise CannotWork(str(exc)) from exc
    try:
        return daemon.request("POST", "/v1/sessions", body | {"terminal_server": True})
    except DaemonError as exc:
        if exc.status == 422 or exc.code == ConflictCode.TERMINAL_SERVER_MISSING:
            raise CannotWork(str(exc)) from exc
        raise
    finally:
        tmux.let_go(TERMINAL_SERVER)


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
    """In place of this process, on the default tmux server, from inside another tmux too. Nothing of a muxtower
    session this runs in goes along: a server it starts would keep it (`OF_A_SESSION`)."""
    env = {key: value for key, value in os.environ.items() if not matches(key, ("TMUX", *OF_A_SESSION))}
    os.execve(shutil.which("tmux") or "tmux", command, env)  # noqa: S606 - no shell
