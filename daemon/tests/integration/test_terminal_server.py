"""The server a terminal starts for the daemon, on a real tmux whose sockets are in a folder of the test's own: nothing
the daemon runs there starts it, and it closes with its last session."""

import argparse
import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from muxtower.app import create_app
from muxtower.cli import mac_folders
from muxtower.cli import main as cli_main
from muxtower.cli.client import DaemonError, LocalDaemon
from muxtower.config import load_settings
from muxtower.infra import tmux as tmux_module
from muxtower.infra.tmux import NoTerminalServer, TmuxCli
from muxtower.terminal.ports import TERMINAL_SERVER, PaneRef

TMUX = TmuxCli()
pytestmark = pytest.mark.skipif(not TMUX.installed(), reason="tmux not installed")


@pytest.fixture
def sockets(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="mxt-") as folder:  # short enough for a socket's path
        root = Path(folder).resolve()
        monkeypatch.setitem(tmux_module._ENV, "TMUX_TMPDIR", str(root))
        monkeypatch.setitem(tmux_module._ENV, "HOME", str(root))  # nor the owner's tmux.conf
        yield root
        for socket in root.glob("tmux-*/*"):
            subprocess.run([TMUX.binary, "-S", str(socket), "kill-server"], capture_output=True)  # noqa: S603


def _start(cwd: Path, name: str = "mxt-a") -> PaneRef:
    return TMUX.new_session(TERMINAL_SERVER, name, str(cwd), ["sleep", "30"], {}, 80, 24)


def _gone() -> bool:
    deadline = time.monotonic() + 3
    while TMUX.server_id(TERMINAL_SERVER) is not None:
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


def test_nothing_the_daemon_runs_there_starts_it(sockets: Path) -> None:
    assert TMUX.can_keep_from_starting()
    with pytest.raises(NoTerminalServer):
        _start(sockets)
    TMUX._run(TERMINAL_SERVER, "attach", check=False)
    TMUX._run(TERMINAL_SERVER, "start-server", check=False)
    assert TMUX.list_panes(TERMINAL_SERVER) == [] and TMUX.server_id(TERMINAL_SERVER) is None
    assert list(sockets.glob("tmux-*/*")) == []


def test_empty_it_waits_and_then_closes_with_its_last_session(sockets: Path) -> None:
    TMUX.hold_open(TERMINAL_SERVER)
    time.sleep(0.3)
    server = TMUX.server_id(TERMINAL_SERVER)
    assert server is not None and TMUX.finds(TERMINAL_SERVER, "sleep")
    TMUX.hold_open(TERMINAL_SERVER)  # a second run: the same server
    pane = _start(sockets)
    TMUX.let_go(TERMINAL_SERVER)
    assert TMUX.server_id(TERMINAL_SERVER) == server
    assert [p.pane_id for p in TMUX.list_panes(TERMINAL_SERVER)] == [pane.pane_id]
    TMUX._run(TERMINAL_SERVER, "kill-session", "-t", "=mxt-a")
    assert _gone()


def test_empty_and_let_go_of_it_closes_at_once(sockets: Path) -> None:
    TMUX.hold_open(TERMINAL_SERVER)
    TMUX.let_go(TERMINAL_SERVER)
    assert _gone()
    TMUX.let_go(TERMINAL_SERVER)  # nothing there: nothing said, nothing started
    assert list(sockets.glob("tmux-*/*")) == [] or TMUX.server_id(TERMINAL_SERVER) is None


def test_started_from_a_session_s_own_shell_it_takes_nothing_of_that_session(
    sockets: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Else a pane there with no id of its own would pass for that session, and hold its tokens."""
    names = ("SESSION_ID", "MCP_TOKEN", "HOOK_TOKEN", "EVENT_DIR", "AGY_HOOK_URL", "AGY_MCP_SESSION")
    of_a_session = {f"MUXTOWER_{name}" for name in names}
    for name in [*of_a_session, "MUXTOWER_CONFIG_DIR"]:
        monkeypatch.setitem(tmux_module._ENV, name, "made-up")
    TMUX.hold_open(TERMINAL_SERVER)
    shown = TMUX._run(TERMINAL_SERVER, "show-environment", "-g").stdout
    # Only the names set here: a failure prints what it compares, and the rest is the machine's own environment.
    kept = [name for name in [*of_a_session, "MUXTOWER_CONFIG_DIR"] if f"{name}=made-up" in shown.splitlines()]
    assert kept == ["MUXTOWER_CONFIG_DIR"]
    TMUX._run(TERMINAL_SERVER, "new-session", "-d", "-s", "mine", "sleep 30")
    assert [pane.session_id for pane in TMUX.list_panes(TERMINAL_SERVER)] == [""]


def test_a_folder_s_name_is_only_a_name_there(sockets: Path) -> None:
    folder = sockets / "d#(touch mark)"
    folder.mkdir()
    TMUX.hold_open(TERMINAL_SERVER)
    pane = _start(folder, "n#(touch mark)")
    time.sleep(0.3)
    found = TMUX.pane_info(pane)
    assert found is not None and found.cwd == str(folder)
    assert list(sockets.rglob("mark")) == []


class InProcess(LocalDaemon):
    """The command's daemon, asked without a socket."""

    def __init__(self, root: Path) -> None:
        (root / "config" / "runtimes").mkdir(parents=True)
        (root / "config" / "runtimes" / "shell.toml").write_text('name = "shell"\nbinary = "sh"\n')
        given = {"state_dir": root / "state", "config_dir": root / "config", "adopt_sockets": [], "serve_ui": False}
        super().__init__(load_settings(config_file=root / "none.toml", env={}, overrides=given))
        self.app = create_app(self.settings, run_loops=False)
        self.client = TestClient(self.app)
        self.token = self.app.state.tokens.create("made-up")[1]

    def running(self) -> bool:
        return True

    def ensure_running(self, inside: bool | None = None) -> None:
        pass

    def request(self, method: str, path: str, body: Any = None, *_: Any, **__: Any) -> Any:
        said = self.client.request(method, path, json=body, headers={"Authorization": f"Bearer {self.token}"})
        if said.is_error:
            raise DaemonError(str(said.json()["detail"]), said.status_code, code=said.json().get("code"))
        return said.json()


@pytest.mark.parametrize("seen", [True, False], ids=["seen", "another TMUX_TMPDIR"])
def test_muxtower_run_in_documents_from_end_to_end(
    sockets: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], seen: bool
) -> None:
    folder = sockets / "Documents" / "made-up"
    folder.mkdir(parents=True)
    daemon = InProcess(sockets)
    monkeypatch.setattr("muxtower.cli.main.blocked_here", lambda _: True)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr(mac_folders, "STARTED_INSIDE_CLAUDE", False)
    monkeypatch.setattr("builtins.input", lambda _: "q")
    monkeypatch.chdir(folder)
    if not seen:
        monkeypatch.setattr(daemon.app.state.sessions.tmux, "server_id", lambda _: None)
    code = cli_main.cmd_run(argparse.Namespace(agent="shell", args=[], name="notes", detach=True), daemon)
    if not seen:
        assert code == 1 and "TMUX_TMPDIR" in capsys.readouterr().err
        assert _gone() and daemon.app.state.sessions.list() == []
        return
    assert code == 0
    (session,) = daemon.app.state.sessions.list()
    (pane,) = TMUX.list_panes(TERMINAL_SERVER)
    assert (session.tmux_socket, session.tmux_pane, pane.cwd) == (TERMINAL_SERVER, pane.pane_id, str(folder))
    daemon.app.state.monitor.tick()
    assert [s.id for s in daemon.app.state.sessions.list()] == [session.id]
    daemon.app.state.archiver.archive(session.id)
    assert _gone()
