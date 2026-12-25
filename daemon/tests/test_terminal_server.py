"""Sessions in the tmux server the owner's terminal started (`muxtower-term`), for folders macOS may block to an agent
muxtower's background service starts: asked for by `muxtower run`, never started by the daemon."""

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.cli import main as cli_main
from muxtower.config import load_settings
from muxtower.infra.tmux import NoTerminalServer
from muxtower.sessions.models import CreateSession
from muxtower.terminal.ports import TERMINAL_SERVER
from tests.fakes import FakeTmux

pytestmark = pytest.mark.usefixtures("signed_in")

MAIN = "muxtower"
AGENT = "4f1c2e8a-1b2c-4d3e-8f90-123456789abc"


def _client(app: FastAPI) -> tuple[TestClient, dict[str, str]]:
    _, token = app.state.tokens.create(f"made-up {uuid.uuid4().hex}")
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def _post(app: FastAPI, folder: Path, **more: Any) -> Any:
    client, auth = _client(app)
    body = {"runtime": "claude", "cwd": str(folder), "terminal_server": True} | more
    return client.post("/v1/sessions", json=body, headers=auth)


def _sockets(tmux: FakeTmux) -> list[str]:
    return [socket for socket, _ in tmux.panes]


@pytest.fixture
def mac_documents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A folder in Documents, on a Mac."""
    monkeypatch.setattr("muxtower.infra.mac_folders.own_homes", lambda: [str(tmp_path)])
    monkeypatch.setattr("muxtower.infra.mac_folders.is_mac", lambda: True)
    folder = tmp_path / "Documents" / "made-up"
    folder.mkdir(parents=True)
    return folder


def test_it_starts_there_and_asks_that_server_everything(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make_app()
    tmux.servers[TERMINAL_SERVER] = "7:70"
    asked: set[str] = set()
    for name in ("finds", "launch_env_matches", "inherited", "server_id"):
        real = getattr(tmux, name)
        monkeypatch.setattr(tmux, name, lambda socket, *a, real=real: (asked.add(socket), real(socket, *a))[1])
    started = _post(app, tmp_path)
    assert started.status_code in (200, 201), started.text
    assert started.json()["tmux_socket"] == TERMINAL_SERVER and _sockets(tmux) == [TERMINAL_SERVER]
    assert asked == {TERMINAL_SERVER}
    assert app.state.sessions.repo.get(started.json()["id"]).server_id == "7:70"
    assert started.json()["may_be_blocked"] is False


@pytest.mark.parametrize("ends", ["before", "as it starts"])
def test_without_that_server_nothing_starts_and_it_says_why(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ends: str
) -> None:
    app = make_app()
    if ends == "before":
        tmux.servers[TERMINAL_SERVER] = None
    else:
        monkeypatch.setattr(tmux, "new_session", _no_server)
    refused = _post(app, tmp_path)
    assert refused.status_code == 409 and refused.json()["code"] == "terminal_server_missing"
    assert "TMUX_TMPDIR" in refused.json()["detail"]
    assert tmux.panes == {} and app.state.sessions.repo.list() == []
    assert list((tmp_path / "state").rglob("*.launch*")) == []


def _no_server(*_: Any, **__: Any) -> Any:
    raise NoTerminalServer("no server running")


@pytest.mark.parametrize(
    "more", [{"node": "laptop"}, {"headless": True}, {"create_cwd": True}, {"cwd": None}, {"cwd": "made/up"}]
)
def test_what_does_not_go_with_it_is_refused(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, more: dict[str, Any]
) -> None:
    assert _post(make_app(), tmp_path, **more).status_code == 422
    assert tmux.panes == {}


def test_a_folder_the_daemon_cannot_see_is_not_taken_as_missing(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    """macOS may refuse the daemon that look; `muxtower run` is in the folder."""
    folder = tmp_path / "unseen"
    assert _post(make_app(), folder).status_code in (200, 201)
    assert [p.info.cwd for p in tmux.panes.values()] == [str(folder)] and not folder.exists()


def _interrupted(make_app: Callable[..., FastAPI], tmux: FakeTmux, folder: Path) -> tuple[FastAPI, str]:
    """A session that ran there, after the server and the daemon ended."""
    session_id = _post(make_app(), folder).json()["id"]
    tmux.panes.clear()
    tmux.servers[TERMINAL_SERVER] = None
    app = make_app()
    app.state.monitor.tick()
    assert app.state.sessions.repo.get(session_id).interrupted_at is not None
    return app, session_id


def _recover(app: FastAPI, session_id: str) -> Any:
    client, auth = _client(app)
    (session,) = client.post("/v1/recovery", json={"session_ids": [session_id]}, headers=auth).json()
    return session


def test_started_again_it_goes_back_to_that_server_when_one_is_up(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, mac_documents: Path
) -> None:
    app, session_id = _interrupted(make_app, tmux, mac_documents)
    tmux.servers[TERMINAL_SERVER] = "8:80"
    session = _recover(app, session_id)
    assert (session["tmux_socket"], session["may_be_blocked"]) == (TERMINAL_SERVER, False)


@pytest.mark.parametrize("ends", ["before", "as it starts"])
def test_started_again_without_it_it_runs_on_the_main_server_and_says_so(
    make_app: Callable[..., FastAPI],
    tmux: FakeTmux,
    mac_documents: Path,
    monkeypatch: pytest.MonkeyPatch,
    ends: str,
) -> None:
    app, session_id = _interrupted(make_app, tmux, mac_documents)
    if ends == "as it starts":
        tmux.servers[TERMINAL_SERVER] = "8:80"
        real = tmux.new_session
        monkeypatch.setattr(
            tmux, "new_session", lambda s, *a, **k: _no_server() if s == TERMINAL_SERVER else real(s, *a, **k)
        )
    session = _recover(app, session_id)
    assert (session["tmux_socket"], session["may_be_blocked"]) == (MAIN, True)
    assert _sockets(tmux) == [MAIN]
    client, auth = _client(app)
    assert client.get(f"/v1/sessions/{session_id}", headers=auth).json()["may_be_blocked"] is True


def test_it_still_says_so_when_it_is_started_again_a_second_time(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, mac_documents: Path
) -> None:
    """By then it ran on the main server, and what was said of the first start is gone with that daemon."""
    app, session_id = _interrupted(make_app, tmux, mac_documents)
    assert _recover(app, session_id)["may_be_blocked"] is True
    tmux.panes.clear()
    tmux.servers[MAIN] = "9:90"
    app = make_app()
    app.state.monitor.tick()
    assert app.state.sessions.repo.get(session_id).interrupted_at is not None
    session = _recover(app, session_id)
    assert (session["tmux_socket"], session["may_be_blocked"]) == (MAIN, True)


def test_in_another_folder_there_is_nothing_to_say(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, mac_documents: Path, tmp_path: Path
) -> None:
    app, session_id = _interrupted(make_app, tmux, tmp_path)
    session = _recover(app, session_id)
    assert (session["tmux_socket"], session["may_be_blocked"]) == (MAIN, False)


def test_archived_and_resumed_it_goes_back_to_that_server(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "claude" / "projects" / "-srv-api"
    project.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    (project / f"{AGENT}.jsonl").write_text('{"type":"user","message":{"role":"user","content":"hi"}}\n')
    app = make_app()
    sessions = app.state.sessions
    session_id = _post(app, tmp_path).json()["id"]
    record = sessions.repo.get(session_id)
    record.agent_id = AGENT
    sessions.repo.upsert(record)
    app.state.archiver.archive(session_id)
    client, auth = _client(app)
    again = client.post(f"/v1/sessions/{session_id}/resume", headers=auth)
    assert again.status_code == 200, again.text
    assert again.json()["tmux_socket"] == TERMINAL_SERVER


def test_a_conversation_continued_in_such_a_folder_says_so(
    make_app: Callable[..., FastAPI], mac_documents: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions = make_app().state.sessions
    made = CreateSession(runtime="claude", cwd=str(mac_documents))
    assert sessions.create(made).may_be_blocked is False  # started from the app: as it always was
    monkeypatch.setattr("muxtower.sessions.service.check_login", lambda *_: None)
    assert sessions.create(made, continuation_source="dev@example.com").may_be_blocked is True


@pytest.mark.parametrize("mark", [True, False], ids=["muxtower's", "the owner's own"])
def test_that_server_is_always_scanned(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, mark: bool
) -> None:
    app = make_app(adopt_sockets=[])
    sessions = app.state.sessions
    session_id = _post(app, tmp_path).json()["id"]
    if mark:
        sessions.repo.delete(session_id)  # its record lost: its pane still says whose it is
    else:
        app.state.archiver.archive(session_id)
        tmux.panes.clear()
        tmux.add_pane(TERMINAL_SERVER, "mine", "claude")
    app.state.monitor.tick()
    (found,) = (s for s in app.state.sessions.list() if s.interrupted_at is None)
    assert found.tmux_socket == TERMINAL_SERVER and (found.id == session_id) is mark
    assert found.source == ("launched" if mark else "adopted")


def test_it_cannot_be_the_daemon_s_own_server(tmp_path: Path) -> None:
    """Never started by the daemon, it would leave it with no server at all."""
    with pytest.raises(ValueError, match='tmux_socket cannot be "muxtower-term": .* choose another name'):
        load_settings(config_file=tmp_path / "none.toml", env={"MUXTOWER_TMUX_SOCKET": TERMINAL_SERVER})


@pytest.mark.parametrize("command", [["serve"], ["attach"]])
def test_that_is_said_in_one_line_not_a_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path, command: list[str]
) -> None:
    monkeypatch.setenv("MUXTOWER_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.setenv("MUXTOWER_TMUX_SOCKET", TERMINAL_SERVER)
    with pytest.raises(SystemExit) as ended:
        cli_main.main(command)
    said = capsys.readouterr().err
    assert ended.value.code == 1 and said.count("\n") == 1 and "choose another name" in said
