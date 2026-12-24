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

from muxtower.cli import mac_folders
from muxtower.cli import main as cli_main
from muxtower.config import load_settings
from tests.test_cli_sessions import session

HOME = "/Users/acme"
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
    assert mac_folders.may_be_blocked(folder, [HOME, "/Volumes/Disk/acme"]) is expected


def test_a_linked_home_counts_as_both(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real, link = tmp_path / "disk", tmp_path / "home"
    real.mkdir()
    link.symlink_to(real)
    monkeypatch.setenv("HOME", str(link))
    assert mac_folders.own_homes() == [str(link), str(real.resolve())]


class Daemon:
    url = "http://127.0.0.1:1"

    def __init__(self, adopt: str = "default") -> None:
        config = Path("/nonexistent/muxtower.toml")
        self.settings = load_settings(config_file=config, env={"MUXTOWER_ADOPT_SOCKETS": adopt})
        self.bodies: list[Any] = []
        self.started = 0

    def ensure_running(self) -> None:
        self.started += 1

    def request(self, method: str, path: str, body: Any = None) -> Any:
        self.bodies.append(body)
        return session("s1", "made-up").model_dump(mode="json")


class Terminal:
    """A Mac's terminal in DOCUMENTS, answering `said`; what replaced the process (`ran`), nothing really run."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, said: str | type[BaseException]) -> None:
        self.ran: list[str] = []
        self.env: dict[str, str] = {}
        self.asked = 0
        self.said = said
        monkeypatch.setattr("sys.platform", "darwin")
        monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
        monkeypatch.setattr("os.getcwd", lambda: DOCUMENTS)
        monkeypatch.setenv("HOME", HOME)
        monkeypatch.setenv("TMUX", "/tmp/made-up,1,0")  # noqa: S108
        monkeypatch.setattr("builtins.input", self._input)
        monkeypatch.setattr("os.execve", self._execve)
        monkeypatch.setattr(cli_main, "_attach", lambda session: 0)

    def _input(self, prompt: str) -> str:
        self.asked += 1
        if isinstance(self.said, str):
            return self.said
        raise self.said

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
    assert (daemon.bodies, daemon.started) == ([], 1)  # running, so that it finds the session
    out = capsys.readouterr().out
    assert f"\n  {shlex.join(terminal.ran)}\n" in out  # what is shown is what runs
    assert "without hooks" in out
    assert "python" not in out.lower()  # allowing Python in the Mac's settings does not help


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
    terminal, daemon = Terminal(monkeypatch, ""), Daemon()
    if other == "linux":
        monkeypatch.setattr("sys.platform", "linux")
    elif other == "no terminal":
        monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    elif other == "another folder":
        monkeypatch.setattr("os.getcwd", lambda: f"{HOME}/work")
    assert run(daemon, agent="made-up" if other == "an agent it does not know" else "claude") == 0
    assert (terminal.asked, terminal.ran, len(daemon.bodies)) == (0, [], 1)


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
