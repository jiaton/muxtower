"""The only code that runs tmux. Plain subprocess calls (argv lists, never a shell) with a timeout."""

import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterable, Mapping
from contextlib import suppress
from fnmatch import fnmatchcase
from pathlib import Path
from typing import NamedTuple

from muxtower.infra import secret_env
from muxtower.infra.requirements import NOT_FOUND, install_hint
from muxtower.terminal.ports import TERMINAL_SERVER, LaunchMarks, PaneInfo, PaneRef

logger = logging.getLogger("muxtower.tmux")

DEFAULT_SOCKET = "default"
SECRET_ENV = Path(secret_env.__file__)  # the launch wrapper, run by path with -I -S
TIMEOUT_SECONDS = 3.0
_FIELDS = (
    "#{pane_id}\t#{session_name}\t#{pane_current_command}\t#{pane_current_path}\t#{pane_pid}\t#{socket_path}"
    "\t#{window_activity}\t#{alternate_on}\t#{session_attached}\t#{pane_dead}\t#{pane_dead_status}\t#{pane_dead_signal}"
    "\t#{pid}:#{start_time}\t#{MUXTOWER_SESSION_ID}\t#{remain-on-exit}"
)
# What marks a process as running inside a Claude Code session (its id, its Remote Control bridge, "child
# session"). A daemon started from one inherits it, and so would a tmux server it starts: an agent launched
# there would take itself for that session's child (no transcript kept, the wrong bridge). Only these, not
# the owner's own settings (CLAUDE_CODE_USE_BEDROCK, CLAUDE_CONFIG_DIR…).
INSIDE_CLAUDE = frozenset({
    "CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_EXECPATH", "CLAUDE_CODE_VERSION",
    "CLAUDE_CODE_ENVIRONMENT_KIND", "CLAUDE_CODE_WORKER_EPOCH",
})  # fmt: skip
INSIDE_CLAUDE_PREFIXES = ("CLAUDE_CODE_BRIDGE_", "CLAUDE_CODE_MESSAGING_")


def inside_claude(name: str) -> bool:
    return name in INSIDE_CLAUDE or name.startswith(INSIDE_CLAUDE_PREFIXES)


def without_inside_claude(argv: list[str], names: set[str], given: Iterable[str] = ()) -> list[str]:
    """`argv` run with those of `names` that mark another Claude Code session unset, and the provider settings it
    passed on when this daemon was started inside one (`drop_provider_env`), but for those the launch `given`."""
    kept = set(given)
    unset = [
        arg
        for name in sorted(names)
        if inside_claude(name) or name == STARTED_INSIDE_MARK or (_dropped(name) and name not in kept)
        for arg in ("-u", name)
    ]
    return ["env", *unset, *argv] if unset else argv


def started_inside_claude(env: Mapping[str, str]) -> bool:
    """Whether `env` is a Claude Code session's own: only what it sets for the commands it runs, never what an
    editor's terminal has (CLAUDE_CODE_SSE_PORT, ENABLE_IDE_INTEGRATION) or a stray CLAUDE_PID. `INSIDE_CLAUDE`,
    wider, is what is unset."""
    return env.get("CLAUDECODE") == "1" or "CLAUDE_CODE_ENTRYPOINT" in env


# Whether this daemon was started inside a Claude Code session: its own environment, before anything is taken out
# of it. Such a daemon (and the tmux server it starts) also carries that session's sandbox, if it had one, which
# nothing here can undo: `muxtower serve` says so (`cli/serve.py`).
STARTED_INSIDE_CLAUDE = started_inside_claude(os.environ)
# Set in the global environment of a tmux server such a daemon starts, as the markers are not: a later daemon,
# started cleanly, may then take that session's provider settings out of it (`tidy_server`). Never in a pane.
STARTED_INSIDE_MARK = "MUXTOWER_STARTED_INSIDE_CLAUDE"

# A daemon started from inside tmux inherits $TMUX, which would make plain `tmux` (the "default" socket)
# talk to that server instead of the user's default one.
_ENV = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE") and not inside_claude(k)}
_DROPPED: tuple[str, ...] = ()  # the provider names not passed on (`drop_provider_env`): patterns


# What muxtower gives one session's agent: in a server's own environment, any pane there would pass for that session.
OF_A_SESSION = (
    "MUXTOWER_SESSION_ID", "MUXTOWER_MCP_TOKEN", "MUXTOWER_HOOK_TOKEN", "MUXTOWER_EVENT_DIR", "MUXTOWER_AGY_*",
)  # fmt: skip


def matches(name: str, patterns: Iterable[str]) -> bool:
    return any(fnmatchcase(name, pattern) for pattern in patterns)


def _dropped(name: str) -> bool:
    return matches(name, _DROPPED)


def drop_provider_env(patterns: Iterable[str], inside: bool | None = None) -> list[str]:
    """Started inside Claude Code: the provider and auth settings it passes to its children (the runtimes'
    `inherited_provider_env`) go neither to the tmux server this daemon starts nor to any agent it launches. Never
    otherwise: the owner's own (a company's Bedrock) are theirs. The names dropped, sorted."""
    global _DROPPED
    if not (STARTED_INSIDE_CLAUDE if inside is None else inside):
        return []
    _DROPPED = tuple(patterns)
    gone = sorted(name for name in _ENV if _dropped(name))
    for name in gone:
        del _ENV[name]
    _ENV[STARTED_INSIDE_MARK] = "1"
    return gone


class Tidied(NamedTuple):
    """What `tidy_server` found in a running server's environment."""

    unset: list[str]  # provider names it had and this daemon would not give it, unset there
    held: list[str]  # such names left as they are: the server isn't known to come from a Claude Code session
    marked: bool  # it was started inside one (its mark, or that session's own markers)


class TmuxError(Exception):
    pass


class TmuxTimeout(TmuxError):
    """No answer in time: what was asked may still happen."""


class NoTerminalServer(TmuxError):
    """The server the owner's terminal starts (`TERMINAL_SERVER`) is not there, and is not started here."""


# Where the cursor is and whether it shows, the pane's size, and which of its two screens it is on: six numbers.
PLACE = "#{cursor_x} #{cursor_y} #{cursor_flag} #{pane_width} #{pane_height} #{alternate_on}"
PLACED = re.compile(r"[0-9]+(?: [0-9]+){5}")
PRESSED, HELD = "pressed", "held"  # what `press_enter_at` has tmux say


def literal(arg: str) -> str:
    """An argument as tmux passes it on: tmux ends a command at any argument ending in ";" (dropping the ";"),
    and takes "\\;" there for a plain ";". So a prompt or typed text ending in ";" keeps it."""
    return arg[:-1] + "\\;" if arg.endswith(";") else arg


def plain(text: str) -> str:
    """A folder or a name for an option tmux expands as a format (`new-session -c`, `-n`, `-s`), taken as it is: in one,
    "#{…}" is a value and "#(…)" a command tmux runs. "##" is a plain "#" there, but not before "[", where tmux leaves
    every "#" alone."""
    return literal(re.sub(r"#+(?![#\[])", lambda run: run[0] * 2, text))


def own_scope(cgroup: Path = Path("/proc/self/cgroup")) -> list[str]:
    """What starts a command in a systemd scope of its own, when this daemon runs as a user service; else nothing.
    A tmux server it starts would live in the service's cgroup, and end with every session in it when the service
    stops or restarts."""
    try:
        groups = [line.split(":", 2)[-1] for line in cgroup.read_text().splitlines()]
    except OSError:  # no /proc: macOS
        return []
    if not any("/user@" in group and group.endswith(".service") for group in groups):
        return []
    found = shutil.which("systemd-run", path=_ENV.get("PATH"))
    said = "--description=tmux server of muxtower's sessions"  # else the whole command, its token too
    return [found, "--user", "--scope", "--quiet", "--collect", said, "--"] if found else []


STARTUP_SECONDS = 1.5  # an agent that exits within this of starting failed to start (`started`)


def _is_launched(pane: PaneRef, now: PaneInfo) -> bool:
    """Whether a pane is still the one just started. tmux 3.8 gives no pid for a dead one: known by the rest."""
    if pane.launch_identity is None:
        return False
    server, pid, session = pane.launch_identity
    return (server, session) == (now.server_id, now.session_id) and (pid == now.pid or (now.dead and not now.pid))


def _pane_info(socket: str, line: str) -> PaneInfo | None:
    parts = line.split("\t")
    if len(parts) != 15:
        return None
    dead = parts[9] == "1"
    return PaneInfo(
        socket, parts[0], parts[1], parts[2], parts[3],
        pid=int(parts[4]) if parts[4].isdecimal() else 0,
        server=parts[5], activity=int(parts[6]) if parts[6].isdecimal() else 0,
        alternate=parts[7] == "1", attached=parts[8] not in ("", "0"),
        dead=dead, dead_status=int(parts[10]) if dead and parts[10].isdecimal() else None,
        dead_signal=int(parts[11]) if dead and parts[11].isdecimal() else None,
        server_id=parts[12], session_id=parts[13], remain=parts[14],
    )  # fmt: skip


class TmuxCli:
    def __init__(self, binary: str = "tmux") -> None:
        self.binary = binary

    def _base(self, socket: str) -> list[str]:
        """`-N` on the terminal's server: whatever is run there, tmux never starts it. A look first is not enough: it
        can end in between, and tmux would start it anew with this daemon's access."""
        if socket == TERMINAL_SERVER:
            return [self.binary, "-N", "-L", socket]
        return [self.binary] if socket == DEFAULT_SOCKET else [self.binary, "-L", socket]

    # --- what only `muxtower run` does, in the owner's terminal

    def can_keep_from_starting(self) -> bool:
        """Whether this tmux is there and takes `-N`."""
        try:
            return self._run(TERMINAL_SERVER, "-V", check=False).returncode == 0
        except TmuxError:
            return False

    def hold_open(self, socket: str) -> None:
        """Starts that server unless it is up; empty, it waits, until `let_go`. It keeps this terminal's environment,
        but for what is a session's own, when this runs in one (`OF_A_SESSION`)."""
        env = {name: value for name, value in _ENV.items() if not matches(name, OF_A_SESSION)}
        start = ("start-server", ";", "set-option", "-s", "exit-empty", "off")
        self._run(DEFAULT_SOCKET, "-L", socket, *start, env=env)

    def let_go(self, socket: str) -> None:
        """That server ends with its last session again; at once when it has none."""
        self._run(socket, "set-option", "-s", "exit-empty", "on", check=False)

    def _run(
        self,
        socket: str,
        *args: str,
        check: bool = True,
        stdin: str | None = None,
        within: list[str] | None = None,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        try:
            result = subprocess.run(  # noqa: S603 - argv list, no shell
                [*(within or []), *self._base(socket), *args], capture_output=True, text=True,
                timeout=TIMEOUT_SECONDS, env=_ENV if env is None else env, input=stdin,
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            # Never its own text, nor chained: it holds the whole command, a session's token and prompt in it, and
            # this one is answered to clients and logged.
            raise TmuxTimeout(f"tmux {args[0]}: no answer in {TIMEOUT_SECONDS:g} s") from None
        except OSError as exc:
            if isinstance(exc, FileNotFoundError) and not self.installed():
                raise TmuxError(f"{NOT_FOUND}. Install it: {install_hint()}") from exc
            raise TmuxError(f"tmux {args[0]}: {exc}") from exc
        if check and result.returncode != 0:
            raise TmuxError(result.stderr.strip() or f"tmux {args[0]} failed")
        return result

    def new_session(
        self,
        socket: str,
        name: str,
        cwd: str,
        argv: list[str],
        env: dict[str, str],
        cols: int,
        rows: int,
        launch_file: Path | None = None,
    ) -> PaneRef:
        env_args = [arg for key, value in env.items() for arg in ("-e", f"{key}={value}")]
        # A server already running keeps the environment it started with: whatever it has is unset too.
        shown = self._run(socket, "show-environment", "-g", check=False).stdout
        names = {line.lstrip("-").split("=", 1)[0] for line in shown.splitlines()} | set(os.environ)
        # Several command arguments make tmux exec them directly, without a shell. Its pane stays when what
        # runs in it ends, till `started` has seen it start (or read why not). The secrets come through the
        # wrapper, which execs the rest in `cwd`: never on this command line, and never elsewhere (`-c` alone starts
        # it in the home folder when `cwd` is gone).
        command = without_inside_claude(argv, names, env)
        if launch_file is not None:
            command = [sys.executable, "-I", "-S", str(SECRET_ENV), str(launch_file), cwd, "--", *command]
        command = [literal(arg) for arg in command]
        new = [
            "new-session", "-d", "-s", plain(name), "-c", plain(cwd), "-x", str(cols), "-y", str(rows),
            *[literal(arg) for arg in env_args], "-P", "-F", "#{pane_id}\t#{pid}:#{start_time}\t#{pane_pid}",
            "--", *command,
            ";", "set-option", "-w", "-t", f"={name}:", "remain-on-exit", "on",
        ]  # fmt: skip
        if socket == TERMINAL_SERVER:
            result = self._in_terminal_server(new)
        elif self.server_id(socket) is None:
            result = self._start_server(socket, new)
        else:
            result = self._run(socket, *new)
        fields = result.stdout.splitlines()[0].split("\t")
        identity = None
        if len(fields) == 3 and fields[2].isdecimal():
            identity = (fields[1], int(fields[2]), env.get("MUXTOWER_SESSION_ID", ""))
        return PaneRef(socket, fields[0], identity)

    def _in_terminal_server(self, new: list[str]) -> subprocess.CompletedProcess[str]:
        try:
            return self._run(TERMINAL_SERVER, *new)
        except TmuxTimeout:
            raise  # it may yet start
        except TmuxError as exc:
            if self.server_id(TERMINAL_SERVER) is None:
                raise NoTerminalServer(str(exc)) from exc
            raise

    def _start_server(self, socket: str, new: list[str]) -> subprocess.CompletedProcess[str]:
        """A new session that starts its tmux server too: outside this daemon's service where systemd can."""
        if scope := own_scope():
            try:
                return self._run(socket, *new, within=scope)
            except TmuxTimeout:
                raise  # it may yet start: a second one would leave an agent running that no session knows
            except TmuxError as exc:
                if self.server_id(socket) is not None:
                    raise  # the server is up: tmux itself refused
                logger.warning("no systemd scope for the tmux server, it may end with this service: %s", exc)
        return self._run(socket, *new)

    def started(self, pane: PaneRef, seconds: float = STARTUP_SECONDS) -> str | None:
        """None once what runs in a new pane has run for `seconds`; else its last lines (what it said as it
        exited), and the pane is closed."""
        deadline = time.monotonic() + seconds
        configured = False
        while True:
            current = self.pane_info(pane)
            if not current or not _is_launched(pane, current):
                return "its pane disappeared or changed"
            if current.dead:
                break
            if configured:
                return None
            if time.monotonic() >= deadline:
                # Leave the startup window option off even on older tmux without "failed".
                self.keep_failed(current)
                self._if_same(current, f"set-option -w -t {pane.pane_id} remain-on-exit off")
                configured = True
            else:
                time.sleep(0.1)
        said = self._if_same(current, f"capture-pane -p -S -200 -t {pane.pane_id}")
        self.discard_dead(current)
        lines = [line.rstrip() for line in said.splitlines() if line.strip() and not line.startswith("Pane is dead")]
        return "\n".join(lines[-8:]) or "it said nothing"

    def server_id(self, socket: str) -> str | None:
        shown = self._run(socket, "display-message", "-p", "#{pid}:#{start_time}", check=False)
        told = shown.stdout.strip() if shown.returncode == 0 else ""
        return told if ":" in told and told.split(":")[0].isdigit() else None

    def tidy_server(self, socket: str, patterns: Iterable[str], inside: bool) -> Tidied:
        """At start, a server that already runs: the provider names (`patterns`) its global environment has and this
        daemon would not give it. Unset there (new panes no longer get them) only when they came from a Claude Code
        session: this daemon is `inside` one, or the server was started inside one. Else they are the owner's (a
        server first started from a terminal with their Bedrock, the daemon now from a service without it): kept."""
        try:
            if self.server_id(socket) is None:
                return Tidied([], [], False)
            shown = self._run(socket, "show-environment", "-g", check=False).stdout
        except TmuxError:  # no tmux here, or it doesn't answer: nothing to tidy
            return Tidied([], [], False)
        env = dict(line.split("=", 1) for line in shown.splitlines() if "=" in line and not line.startswith("-"))
        marked = env.get(STARTED_INSIDE_MARK) == "1" or started_inside_claude(env)
        stale = sorted(name for name in env if matches(name, patterns) and name not in _ENV)
        if not (inside or marked):
            return Tidied([], stale, False)
        for name in stale:
            self._run(socket, "set-environment", "-gu", name, check=False)
        return Tidied(stale, [], marked)

    def installed(self) -> bool:
        return shutil.which(self.binary, path=_ENV.get("PATH")) is not None

    def finds(self, socket: str, binary: str) -> str | None:
        """The `binary` a new session of that server would run, None when it finds none: tmux runs it on the PATH of
        the server's environment (the one this daemon starts it with, when no server runs yet)."""
        shown = self._run(socket, "show-environment", "-g", "PATH", check=False)
        path = shown.stdout.strip().partition("=")[2] if shown.returncode == 0 else _ENV.get("PATH")
        return shutil.which(binary, path=path or None)

    def inherited(self, socket: str, name: str) -> str | None:
        if self.server_id(socket) is None:
            return _ENV.get(name)  # a new server starts with this daemon's environment
        shown = self._run(socket, "show-environment", "-g", name, check=False)
        if shown.returncode != 0:
            return None  # not in the server's environment
        found, sep, value = shown.stdout.rstrip("\n").partition("=")
        return value if sep and found == name else None  # "-NAME": removed from the server's environment

    def launch_env_matches(self, socket: str, expected: Mapping[str, str | None]) -> bool:
        # A new server inherits the client environment. An existing server can supply
        # its own values or take them from the client through update-environment.
        if any(_ENV.get(name) != value for name, value in expected.items()):
            return False
        try:
            shown = self._run(socket, "show-environment", "-g", check=False)
        except TmuxError:
            return False
        if shown.returncode != 0:
            return "no server running" in shown.stderr or "No such file or directory" in shown.stderr
        inherited = {}
        for line in shown.stdout.splitlines():
            name, sep, value = line.partition("=")
            if sep and name in expected:
                inherited[name] = value
        return all(inherited.get(name) == value for name, value in expected.items())

    def list_panes(self, socket: str) -> list[PaneInfo]:
        result = self._run(socket, "list-panes", "-a", "-F", _FIELDS, check=False)
        if result.returncode != 0:
            return []  # no server running on this socket
        return [pane for line in result.stdout.splitlines() if (pane := _pane_info(socket, line))]

    def pane_info(self, pane: PaneRef) -> PaneInfo | None:
        shown = self._run(pane.socket, "display-message", "-p", "-t", pane.pane_id, _FIELDS, check=False)
        info = _pane_info(pane.socket, shown.stdout.rstrip("\n")) if shown.returncode == 0 else None
        return info if info and info.pane_id == pane.pane_id else None

    def launch_marks(self, pane: PaneRef) -> LaunchMarks | None:
        shown = self._run(
            pane.socket, "display-message", "-p", "-t", pane.pane_id,
            "#{pane_id}\t#{pane_dead}\t#{session_created}\t#{session_name}\t#{pane_start_command}", check=False,
        )  # fmt: skip
        parts = shown.stdout.rstrip("\n").split("\t", 4) if shown.returncode == 0 else []
        if len(parts) != 5 or parts[0] != pane.pane_id or parts[1] == "1":
            return None  # gone (tmux answers for another pane when the one asked for is not there)
        env = self._run(pane.socket, "show-environment", "-t", f"={parts[3]}", check=False)
        found = {}
        for line in env.stdout.splitlines() if env.returncode == 0 else []:
            name, eq, value = line.partition("=")
            if eq and name.startswith("MUXTOWER_"):
                found[name] = value
        created = float(parts[2]) if parts[2].isdigit() else 0.0
        return LaunchMarks(session_name=parts[3], start_command=parts[4], env=found, created=created)

    def agent_env(self, pane: PaneRef, names: tuple[str, ...]) -> dict[str, str]:
        fields = "#{pane_id}\t#{pane_pid}"
        shown = self._run(pane.socket, "display-message", "-p", "-t", pane.pane_id, fields, check=False)
        parts = shown.stdout.strip().split("\t") if shown.returncode == 0 else []
        if len(parts) != 2 or parts[0] != pane.pane_id or not parts[1].isdigit():
            return {}
        try:  # the wrapper and `env` exec what they run: the pane's process is the agent, its pid unchanged
            raw = Path(f"/proc/{parts[1]}/environ").read_bytes()
        except OSError:
            return {}
        wanted = {name.encode() for name in names}
        found = {}
        for entry in raw.split(b"\0"):
            key, eq, value = entry.partition(b"=")
            if eq and key in wanted:
                found[key.decode()] = value.decode(errors="replace")
        return found

    def capture(self, pane: PaneRef, ansi: bool = False, history: int = 0) -> str | None:
        """The pane's text (`ansi`: with its colors, for showing it). Plain text joins wrapped lines (-J),
        so screen rules see a sentence whole; shown text does not, since a pane made narrower (a phone
        fitting it) rewraps its history, and joined back those lines are wider than the pane."""
        args = ["capture-pane", "-p", "-t", pane.pane_id]
        args.append("-e" if ansi else "-J")
        if history:
            args += ["-S", f"-{history}"]
        result = self._run(pane.socket, *args, check=False)
        if result.returncode != 0:
            return None  # pane is gone
        return result.stdout.rstrip("\n")

    def capture_sized(self, pane: PaneRef) -> tuple[str, int | None, bool | None] | None:
        result = self._run(
            pane.socket, "capture-pane", "-p", "-J", "-t", pane.pane_id,
            ";", "display-message", "-p", "-t", pane.pane_id, "#{pane_width} #{cursor_flag}",
            check=False,
        )  # fmt: skip
        if result.returncode != 0:
            return None  # pane is gone
        screen, _, said = result.stdout.rstrip("\n").rpartition("\n")
        width, _, cursor = said.partition(" ")
        shown = {"1": True, "0": False}.get(cursor.strip())
        return screen.rstrip("\n"), int(width) if width.isdigit() else None, shown

    def capture_rows(self, pane: PaneRef) -> tuple[str, str, int | None, bool | None] | None:
        result = self._run(
            pane.socket, "display-message", "-p", "-t", pane.pane_id, "#{pane_width} #{cursor_flag} #{pane_height}",
            ";", "capture-pane", "-p", "-t", pane.pane_id,
            ";", "capture-pane", "-p", "-J", "-t", pane.pane_id,
            check=False,
        )  # fmt: skip
        if result.returncode != 0:
            return None  # pane is gone
        # Told apart by number, not by a mark, which the screen could hold too: unjoined, it is as many lines as the
        # pane is high (tmux 2.6 to 3.5a). The joined one last: up to 3.0a its last row may come without a line end.
        said, *lines = result.stdout.removesuffix("\n").split("\n")
        width, cursor, height = (*said.split(" "), "", "", "")[:3]
        high = int(height) if height.isdecimal() else 0
        rows, joined = lines[:high], lines[high:]
        if not 0 < len(joined) <= high:
            sized = self.capture_sized(pane)  # another way of saying it: as it was read before
            return (sized[0], *sized) if sized is not None else None
        shown = {"1": True, "0": False}.get(cursor)
        text, plain_text = ("\n".join(part).rstrip("\n") for part in (joined, rows))
        return text, plain_text, int(width) if width.isdecimal() else None, shown

    def capture_box(self, pane: PaneRef) -> tuple[str, tuple[int, int] | None] | None:
        captured = self.capture_box_sized(pane)
        return captured[:2] if captured is not None else None

    def capture_box_sized(self, pane: PaneRef) -> tuple[str, tuple[int, int] | None, int | None, str | None] | None:
        result = self._run(
            pane.socket, "capture-pane", "-p", "-e", "-t", pane.pane_id,
            ";", "display-message", "-p", "-t", pane.pane_id, PLACE,
            check=False,
        )  # fmt: skip
        if result.returncode != 0:
            return None  # pane is gone
        screen, _, said = result.stdout.rstrip("\n").rpartition("\n")
        x, y, _, width = (*said.split(" "), "", "", "", "")[:4]
        cursor = (int(x), int(y)) if x.isdigit() and y.isdigit() else None
        place = said if PLACED.fullmatch(said) else None
        return screen.rstrip("\n"), cursor, int(width) if width.isdigit() else None, place

    def press_enter_at(self, pane: PaneRef, place: str) -> bool:
        if PLACED.fullmatch(place) is None:  # it goes into a format, where more than numbers could run a command
            raise ValueError("no place of a pane")
        # `if-shell -F` puts the command it chooses right behind itself in tmux's queue, which runs to its end before
        # anything more is read from a pane or a client (read in tmux 2.6 to 3.5a): nothing comes in between.
        target = f"-t {pane.pane_id}"
        result = self._run(
            pane.socket, "if-shell", "-F", "-t", pane.pane_id, f"#{{==:{PLACE} #{{pane_in_mode}},{place} 0}}",
            f"send-keys {target} Enter ; display-message -p {target} {PRESSED}",
            f"display-message -p {target} {HELD}", check=False,
        )  # fmt: skip
        said = result.stdout.strip()  # before its exit code: pressed is pressed, whatever failed after it
        if said not in (PRESSED, HELD):
            raise TmuxError(result.stderr.strip() or "tmux if-shell: it did not say whether Enter was pressed")
        return said == PRESSED

    def scrolled(self, pane: PaneRef) -> bool | None:
        result = self._run(
            pane.socket, "display-message", "-p", "-t", pane.pane_id, "#{pane_id} #{pane_in_mode}", check=False
        )
        named, _, modes = result.stdout.strip().partition(" ")
        if result.returncode != 0 or named != pane.pane_id:
            return None  # pane is gone
        return modes != "0"

    def send_text(self, pane: PaneRef, text: str) -> None:
        self._run(pane.socket, "send-keys", "-t", pane.pane_id, "-l", "--", literal(text))

    def paste(self, pane: PaneRef, text: str) -> None:
        """As a paste (bracketed, when the app asked for it): Claude Code takes a pasted image path for the
        image itself. The caller has taken out what could end the paste early (`terminal/as_sent.py`)."""
        buffer = f"mxt-{pane.pane_id.lstrip('%')}"
        self._run(pane.socket, "load-buffer", "-b", buffer, "-", stdin=text)
        self._run(pane.socket, "paste-buffer", "-p", "-d", "-b", buffer, "-t", pane.pane_id)

    def send_key(self, pane: PaneRef, key: str) -> None:
        self._run(pane.socket, "send-keys", "-t", pane.pane_id, key)

    def resize(self, pane: PaneRef, cols: int, rows: int) -> None:
        """Size the *pane* to cols x rows. tmux sizes windows: the window gets the pane's size plus the
        room its other panes (a split) take, then the pane itself is set, since tmux spreads a window
        resize over all its panes."""
        sizes = self._run(
            pane.socket, "display-message", "-p", "-t", pane.pane_id,
            "#{window_width} #{window_height} #{pane_width} #{pane_height}",
        ).stdout.split()  # fmt: skip
        extra_cols, extra_rows = 0, 0
        if len(sizes) == 4 and all(v.isdigit() for v in sizes):
            window_w, window_h, pane_w, pane_h = map(int, sizes)
            if (pane_w, pane_h) == (cols, rows):
                return  # already: a resize-window would only make the agent draw it all again
            extra_cols, extra_rows = window_w - pane_w, window_h - pane_h
        width, height = str(cols + extra_cols), str(rows + extra_rows)
        self._run(pane.socket, "resize-window", "-t", pane.pane_id, "-x", width, "-y", height)
        if extra_cols or extra_rows:
            self._run(pane.socket, "resize-pane", "-t", pane.pane_id, "-x", str(cols), "-y", str(rows), check=False)

    def release_size(self, pane: PaneRef) -> None:
        """Undo resize(): `resize-window -x/-y` pins the window to a manual size, which would keep a
        laptop that attaches later at the phone's width. Fit the attached clients again, then unset it:
        in that order, since resize-window itself sets window-size to manual. With no client attached
        there is nothing to fit: tmux would fall back to its default 80x24 and the agent redraw that
        narrow for the next viewer. The last size stays, and the first client to attach gets its own."""
        attached = self._run(
            pane.socket, "display-message", "-p", "-t", pane.pane_id, "#{session_attached}", check=False
        ).stdout.strip()
        if attached not in ("", "0"):
            self._run(pane.socket, "resize-window", "-A", "-t", pane.pane_id, check=False)
        self._run(pane.socket, "set-option", "-w", "-u", "-t", pane.pane_id, "window-size", check=False)

    def keep_failed(self, pane: PaneInfo) -> None:
        self._if_same(pane, f"set-option -p -t {pane.pane_id} remain-on-exit failed")

    def catch_up(self, pane: PaneInfo) -> None:
        # tmux 3.4 can miss the SIGCHLD of a pane's process: a zombie, until the next one. Harmless to anything
        # else that has the server's pid by now: SIGCHLD is ignored unless asked for.
        pid = pane.server_id.partition(":")[0]
        if pid.isdecimal() and int(pid) > 1:
            with suppress(ProcessLookupError, PermissionError):
                os.kill(int(pid), signal.SIGCHLD)

    def discard_dead(self, pane: PaneInfo) -> None:
        if pane.dead:
            self._if_same(pane, f"kill-pane -t {pane.pane_id}")

    def _if_same(self, pane: PaneInfo, command: str) -> str:
        # A socket or pane number can have been reused, or the pane respawned. Check inside tmux.
        # Only validated identifiers enter the format and the tmux command, never arbitrary pane text.
        server, _, started = pane.server_id.partition(":")
        if not (
            server.isdecimal()
            and started.isdecimal()
            and (pane.pid or pane.dead)  # tmux 3.8 gives none for a dead pane: then none is expected
            and pane.session_id.isalnum()
            and pane.pane_id.startswith("%")
            and pane.pane_id[1:].isdecimal()
        ):
            return ""
        actual = "#{pid}:#{start_time}/#{pane_id}/#{pane_pid}/#{pane_dead}/#{MUXTOWER_SESSION_ID}"
        expected = f"{pane.server_id}/{pane.pane_id}/{pane.pid or ''}/{int(pane.dead)}/{pane.session_id}"
        return self._run(
            pane.socket,
            "if-shell",
            "-F",
            "-t",
            pane.pane_id,
            "#{==:" + actual + "," + expected + "}",
            command,
            check=False,
        ).stdout

    def kill_session(self, socket: str, name: str) -> None:
        self._run(socket, "kill-session", "-t", f"={name}", check=False)

    def kill_pane(self, pane: PaneRef) -> None:
        """Ends what runs in the pane (it gets a hangup) and closes it; an emptied window closes too."""
        self._run(pane.socket, "kill-pane", "-t", pane.pane_id, check=False)
