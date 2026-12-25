"""`muxtower run` in Documents and the like on a Mac offers to start the agent from the terminal."""

import argparse
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from muxtower import __version__
from muxtower.cli import mac_folders
from muxtower.cli import main as cli_main
from muxtower.cli.client import DaemonError
from muxtower.config import load_settings
from muxtower.infra.mac_folders import may_be_blocked, own_homes
from muxtower.infra.tmux import TmuxCli
from muxtower.terminal.ports import TERMINAL_SERVER
from tests.test_cli_sessions import session

HOME = "/Users/acme"
MISSING = "terminal_server_missing"
DOCUMENTS = f"{HOME}/Documents/made-up"


@pytest.mark.parametrize(
    ("folder", "expected"),
    [
        (f"{HOME}/Documents", True),
        (DOCUMENTS, True),
        (f"{HOME}/documents/made-up", True),
        (f"{HOME}/Desktop/a/b", True),
        (f"{HOME}/Downloads", True),
        (f"{HOME}/Library/Mobile Documents/com~apple~CloudDocs/x", True),
        ("/Volumes/Disk/acme/Documents/x", True),
        (HOME, False),
        (f"{HOME}/Documents2", False),
        (f"{HOME}/work/Documents", False),
        (f"{HOME}/Library", False),
        ("/Users/other/Documents", False),
    ],
)
def test_the_folders_are_told_by_their_path(folder: str, expected: bool) -> None:
    assert may_be_blocked(folder, [HOME, "/Volumes/Disk/acme"]) is expected


def test_a_linked_home_counts_as_both(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real, link = tmp_path / "disk", tmp_path / "home"
    real.mkdir()
    link.symlink_to(real)
    monkeypatch.setenv("HOME", str(link))
    assert own_homes() == [str(link), str(real.resolve())]


class Daemon:
    url = "http://127.0.0.1:1"

    def __init__(self, adopt: str = "default", up: bool = True, version: str = __version__) -> None:
        self.up, self.version = up, version
        self.fails: DaemonError | None = None  # what it answers a start in the terminal's server
        config = Path("/nonexistent/muxtower.toml")
        self.settings = load_settings(config_file=config, env={"MUXTOWER_ADOPT_SOCKETS": adopt})
        self.bodies: list[Any] = []
        self.started = 0

    def running(self) -> bool:
        return self.up

    def ensure_running(self) -> None:
        self.started += not self.up
        self.up = True

    def request(self, method: str, path: str, body: Any = None) -> Any:
        if path == "/v1/health":
            return {"status": "ok", "version": self.version}
        self.bodies.append(body)
        if self.fails and body.get("terminal_server"):
            raise self.fails
        return session("s1", "made-up").model_dump(mode="json")


class Terminal:
    """A Mac's terminal in DOCUMENTS, answering `said`; what replaced the process (`ran`), nothing really run."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, *said: str | type[BaseException], old_tmux: bool = True
    ) -> None:
        self.server: list[str] = []  # what was done to the server this terminal starts
        self.ran: list[str] = []
        self.env: dict[str, str] = {}
        self.asked: list[str] = []
        self.said = list(said)
        monkeypatch.setattr("sys.platform", "darwin")
        monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
        monkeypatch.setattr("os.getcwd", lambda: DOCUMENTS)
        monkeypatch.setenv("HOME", HOME)
        monkeypatch.setenv("TMUX", "/tmp/made-up,1,0")  # noqa: S108
        monkeypatch.setattr("builtins.input", self._input)
        monkeypatch.setattr("os.execve", self._execve)
        monkeypatch.setattr(cli_main, "_attach", lambda session: self.server.append("attach") or 0)
        monkeypatch.setattr(mac_folders, "STARTED_INSIDE_CLAUDE", False)
        monkeypatch.setattr(TmuxCli, "can_keep_from_starting", lambda _: not old_tmux)
        monkeypatch.setattr(TmuxCli, "hold_open", lambda _, socket: self.server.append(f"open {socket}"))
        monkeypatch.setattr(TmuxCli, "let_go", lambda _, socket: self.server.append(f"let go {socket}"))

    def _input(self, prompt: str) -> str:
        self.asked.append(prompt)
        said = self.said.pop(0)
        if isinstance(said, str):
            return said
        raise said

    def _execve(self, path: str, argv: list[str], env: dict[str, str]) -> None:
        self.ran, self.env = argv, env
        raise SystemExit(0)  # a real one never returns


def run(daemon: Daemon, agent: str = "claude", args: list[str] | None = None, **options: Any) -> int:
    given = {"name": None, "detach": False} | options
    return cli_main.cmd_run(argparse.Namespace(agent=agent, args=args or [], **given), daemon)  # type: ignore[arg-type]


def test_enter_starts_it_from_the_terminal(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    terminal, daemon = Terminal(monkeypatch, ""), Daemon()
    with pytest.raises(SystemExit):
        run(daemon, args=["--model", "made up", "say;"], name="notes", detach=True)
    options = ["-d", "-s", "notes"]
    assert terminal.ran == ["tmux", "new", *options, "claude", "--model", "made up", "say\\;"]
    assert "TMUX" not in terminal.env  # from inside another tmux too
    assert daemon.bodies == []
    out = capsys.readouterr().out
    assert f"\n  {shlex.join(terminal.ran)}\n" in out  # what is shown is what runs
    assert "without hooks" in out
    assert "elsewhere in your home folder, such as ~/projects, normally needs no permission" in out
    assert "python" not in out.lower()  # allowing Python in the Mac's settings does not help


def test_from_a_session_s_own_shell_nothing_of_that_session_goes_along(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tmux server it may start would keep them: a pane there would pass for that session, and hold its tokens."""
    terminal = Terminal(monkeypatch, "")
    of_it = {f"MUXTOWER_{name}" for name in ("SESSION_ID", "MCP_TOKEN", "HOOK_TOKEN", "EVENT_DIR", "AGY_HOOK_URL")}
    for name in of_it:
        monkeypatch.setenv(name, "made-up")
    monkeypatch.setenv("MUXTOWER_CONFIG", "/made-up/config.toml")  # the owner's own: kept
    with pytest.raises(SystemExit):
        run(Daemon())
    # Only these names: a failure prints what it compares, and the rest is the machine's own environment.
    kept = {name: terminal.env[name] for name in (*of_it, "TMUX", "MUXTOWER_CONFIG", "HOME") if name in terminal.env}
    assert kept == {"MUXTOWER_CONFIG": "/made-up/config.toml", "HOME": HOME}


def test_a_runtime_s_name_starts_its_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    terminal = Terminal(monkeypatch, "")
    with pytest.raises(SystemExit):
        run(Daemon(), agent="antigravity")
    assert terminal.ran == ["tmux", "new", "agy"]


def test_m_starts_it_in_muxtower(monkeypatch: pytest.MonkeyPatch) -> None:
    terminal, daemon = Terminal(monkeypatch, "M "), Daemon()
    assert run(daemon) == 0
    assert terminal.ran == []
    assert daemon.bodies == [{"runtime": "claude", "cwd": DOCUMENTS, "name": None, "args": []}]


@pytest.mark.parametrize("said", ["q", "what?", EOFError, KeyboardInterrupt])
def test_anything_else_starts_nothing(monkeypatch: pytest.MonkeyPatch, said: str | type[BaseException]) -> None:
    terminal, daemon = Terminal(monkeypatch, said), Daemon()
    assert run(daemon) == 1
    assert (terminal.ran, daemon.bodies, daemon.started) == ([], [], 0)


@pytest.mark.parametrize(("said", "started"), [("", 0), ("m", 1)])
def test_a_server_muxtower_does_not_adopt_is_only_told_of(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], said: str, started: int
) -> None:
    terminal, daemon = Terminal(monkeypatch, said), Daemon(adopt="work")
    run(daemon)
    assert (terminal.ran, len(daemon.bodies)) == ([], started)
    out = capsys.readouterr().out
    assert "adopt_sockets" in out and "\n  tmux new claude\n" in out


@pytest.mark.parametrize("other", ["linux", "no terminal", "another folder", "an agent it does not know"])
def test_elsewhere_nothing_is_asked(monkeypatch: pytest.MonkeyPatch, other: str) -> None:
    terminal, daemon = Terminal(monkeypatch, old_tmux=False), Daemon()
    if other == "linux":
        monkeypatch.setattr("sys.platform", "linux")
    elif other == "no terminal":
        monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    elif other == "another folder":
        monkeypatch.setattr("os.getcwd", lambda: f"{HOME}/work")
    assert run(daemon, agent="made-up" if other == "an agent it does not know" else "claude") == 0
    assert (terminal.asked, terminal.server, terminal.ran) == ([], ["attach"] if other != "no terminal" else [], [])
    assert ["terminal_server" in body for body in daemon.bodies] == [False]


OPENED, LET_GO = f"open {TERMINAL_SERVER}", f"let go {TERMINAL_SERVER}"


def test_it_starts_in_the_server_this_terminal_started_with_nothing_asked(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    terminal, daemon = Terminal(monkeypatch, old_tmux=False), Daemon()
    assert run(daemon, args=["--model", "made up"], name="notes") == 0
    body = {"runtime": "claude", "cwd": DOCUMENTS, "name": "notes", "args": ["--model", "made up"]}
    assert daemon.bodies == [body | {"terminal_server": True}]
    assert terminal.server == [OPENED, LET_GO, "attach"] and terminal.asked == [] and terminal.ran == []
    out = capsys.readouterr().out
    assert TERMINAL_SERVER in out and out.count("\n") == 1  # one line, where it runs


@pytest.mark.parametrize("old_tmux", [False, True])
@pytest.mark.parametrize("said", ["n", "what?", EOFError, KeyboardInterrupt])
def test_a_daemon_that_does_not_run_is_started_only_after_a_yes(
    monkeypatch: pytest.MonkeyPatch, said: str | type[BaseException], old_tmux: bool
) -> None:
    before = ["m"] if old_tmux else []  # what it offers there comes first
    terminal, daemon = Terminal(monkeypatch, *before, said, old_tmux=old_tmux), Daemon(up=False)
    assert run(daemon) == 1
    assert (daemon.started, daemon.bodies, terminal.server, terminal.ran) == (0, [], [], [])


def test_after_that_yes_it_goes_on(monkeypatch: pytest.MonkeyPatch) -> None:
    terminal, daemon = Terminal(monkeypatch, "y", old_tmux=False), Daemon(up=False)
    assert run(daemon) == 0
    assert (daemon.started, len(terminal.asked), terminal.server) == (1, 1, [OPENED, LET_GO, "attach"])


@pytest.mark.parametrize("why", ["old tmux", "another version", "another version, just started", "inside Claude Code"])
def test_where_it_cannot_work_it_offers_the_terminal_and_never_sends_the_field(
    monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    starts = why.endswith("started")
    terminal = Terminal(monkeypatch, *(["y"] if starts else []), "m", old_tmux=why == "old tmux")
    monkeypatch.setattr(mac_folders, "STARTED_INSIDE_CLAUDE", why == "inside Claude Code")
    daemon = Daemon(up=not starts, version="0.0.1" if "version" in why else __version__)
    assert run(daemon) == 0
    assert terminal.server == ["attach"]
    assert [body.get("terminal_server") for body in daemon.bodies] == [None]


@pytest.mark.parametrize("said", ["", "m", "q"])
@pytest.mark.parametrize(
    "error", [DaemonError("made-up reason", 422), DaemonError("made-up reason", 409, code=MISSING)]
)
def test_refused_it_says_why_and_offers_the_terminal(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], error: DaemonError, said: str
) -> None:
    """It does not take the field, or does not see the server. Sent again without it only on the owner's m."""
    terminal, daemon = Terminal(monkeypatch, said, old_tmux=False), Daemon()
    daemon.fails = error
    if said == "":
        with pytest.raises(SystemExit):
            run(daemon)
    else:
        assert run(daemon) == (0 if said == "m" else 1)
    assert terminal.server[:2] == [OPENED, LET_GO]
    assert [body.get("terminal_server") for body in daemon.bodies] == [True, None][: 2 if said == "m" else 1]
    assert bool(terminal.ran) is (said == "") and "made-up reason" in capsys.readouterr().err


@pytest.mark.parametrize("error", [DaemonError("agent exited", 409), DaemonError("no answer", timed_out=True)])
def test_any_other_failure_is_only_said(monkeypatch: pytest.MonkeyPatch, error: DaemonError) -> None:
    """With no answer in time it may have started: nothing else is offered."""
    terminal, daemon = Terminal(monkeypatch, old_tmux=False), Daemon()
    daemon.fails = error
    with pytest.raises(DaemonError):
        run(daemon)
    assert terminal.server == [OPENED, LET_GO] and terminal.asked == []


@pytest.fixture
def scratch() -> Iterator[Path]:
    """Short enough for a socket's path: tmux's own folder and HOME are in it, so no server of this machine is used."""
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    with tempfile.TemporaryDirectory(prefix="mxt-") as folder:
        root = Path(folder).resolve()
        yield root
        for socket in root.glob("tmux-*/default"):
            subprocess.run(["tmux", "-S", str(socket), "kill-server"], capture_output=True)  # noqa: S603, S607


@pytest.mark.parametrize("how", ["run", "pasted"])
@pytest.mark.parametrize("folder", ["d#(touch $MXT_MARK)", "C#{pid}", "n ##S #S", "#[x", "a;"])
def test_a_folder_s_name_is_only_a_name(scratch: Path, folder: str, how: str) -> None:
    """A real tmux: the agent starts in the folder, with its arguments, and nothing in a name is run."""
    cwd, out = scratch / folder, scratch / "out"
    cwd.mkdir()
    script = 'pwd -P > "$0"; printf "%s\\n" "$1" >> "$0"; exec sleep 30'
    name = "s#(touch $MXT_MARK)"
    command = mac_folders.tmux_command("/bin/sh", ["-c", script, str(out), "say #{pid};"], name, detach=True)
    env = {k: v for k, v in os.environ.items() if k != "TMUX"}
    env |= {"TMUX_TMPDIR": str(scratch), "HOME": str(scratch), "MXT_MARK": str(scratch / "mark")}
    if how == "run":
        code = f"from muxtower.cli import mac_folders; mac_folders.start_in_terminal({command!r})"
        argv = [sys.executable, "-c", code]
    else:
        argv = ["/bin/sh", "-c", shlex.join(command)]
    env["PYTHONPATH"] = os.pathsep.join(sys.path)
    subprocess.run(argv, cwd=cwd, env=env, check=True, timeout=20)  # noqa: S603
    deadline = time.monotonic() + 5
    while not (out.exists() and out.read_text().count("\n") == 2):
        assert time.monotonic() < deadline, "it never started"
        time.sleep(0.02)
    assert out.read_text() == f"{cwd}\nsay #{{pid}};\n"
    time.sleep(0.3)  # a command tmux started would be done
    assert not (scratch / "mark").exists()
