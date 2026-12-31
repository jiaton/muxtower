"""A helper's (subagent's) words are not the agent's own reply, whichever agent runs it: its links open nothing
(`SessionDirectory.main_thread`, `ConversationItem.helper`). Fakes and made-up files only."""

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI

from muxtower.app import create_app
from muxtower.config import load_settings
from muxtower.errors import NotFound
from muxtower.sessions.claude_processes import ClaudeProcess
from muxtower.sessions.models import ConversationItemKind as Kind
from muxtower.sessions.ports import SessionSource
from muxtower.sources import linked as linked_registry
from muxtower.sources.codex.ports import Message
from muxtower.sources.linked import LinkedProtocol
from muxtower.sources.opencode.actions import OpenCodeActions
from muxtower.sources.opencode.ports import Event
from muxtower.sources.opencode.state import OpenCodeTracker
from muxtower.sources.remote_control.service import RemoteControlSource
from tests import rc_fakes
from tests.fakes import FakeTmux
from tests.media_fakes import phone
from tests.test_codex_shared import HELPER, TUI, FakeShared
from tests.test_codex_shared import _client as shared_client
from tests.test_linked_answers import Server, _up
from tests.test_linked_archive import make_db
from tests.test_linked_conversation import assistant, part, user
from tests.test_linked_state import RUNTIME, _resync_server, created, status

LINK = "[a](a.txt)"
NOT_YET = "muxtower can't tell yet whether this reply is the agent's own"


# --- OpenCode: a helper's session is a session like any other ---------------------------------------------------------


def talks(sid: str) -> list[Event]:
    """The owner's message and the agent's reply in `sid`."""
    return [
        Event("message.updated", {"info": user(f"u_{sid}", sid)}),
        Event("message.updated", {"info": assistant(f"a_{sid}", sid)}),
        Event("message.part.updated", {"part": part(f"p_{sid}", f"a_{sid}", "text", sid=sid, text=LINK)}),
    ]


def updated(sid: str, parent: str | None = None) -> Event:
    return Event("session.updated", {"info": {"id": sid, "parentID": parent}})


def test_the_tracker_says_which_session_has_no_parent_once_it_was_told() -> None:
    t = OpenCodeTracker()
    assert t.top_level() is None
    t.event(status("ses_x", "busy"))  # never announced
    assert (t.current, t.top_level()) == ("ses_x", None)
    t.event(updated("ses_x"))
    assert t.top_level() == "ses_x"
    t.event(created("ses_kid", "ses_x"))
    t.event(status("ses_kid", "busy"))
    assert t.top_level() == "ses_x"


def test_a_session_opencode_does_not_know_when_asked_is_not_said_to_have_no_parent() -> None:
    t = OpenCodeTracker()

    class Without(type(_resync_server())):  # type: ignore[misc]
        def request(self, method: str, path: str, *args: Any, **kwargs: Any) -> Any:
            if path == "/session/ses_x":
                raise NotFound("gone")
            return {"/session/status": {"ses_x": {"type": "busy"}}}.get(path, [])

    t.resync(Without({}))
    assert (t.current, t.top_level()) == ("ses_x", None)


@pytest.fixture
def linked_app(make_app: Callable[..., FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    server = Server()
    protocol = LinkedProtocol("opencode", "--hostname", server.client, OpenCodeTracker, OpenCodeActions)  # type: ignore[arg-type]
    monkeypatch.setitem(linked_registry.LINKED_PROTOCOLS, "opencode", protocol)
    data = tmp_path / "data" / "opencode"
    data.mkdir(parents=True)
    make_db(data / "opencode.db")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    (tmp_path / "config" / "runtimes").mkdir(parents=True)
    (tmp_path / "config" / "runtimes" / "linked.toml").write_text(
        'transcript = "opencode-db"\nresume = ["--session"]\n' + RUNTIME
    )
    (tmp_path / "a.txt").write_text("a")
    return make_app()


def ask(app: FastAPI, sid: str) -> tuple[int, str | None]:
    client = phone(app, f"phone {uuid4()}")
    items = client.get(f"/v1/sessions/{sid}/conversation").json()["items"]
    seq = next(i["seq"] for i in items if i["kind"] == Kind.REPLY and LINK in i["text"])
    answer = client.post(f"/v1/sessions/{sid}/items/{seq}/file", json={"link": "a.txt"})
    return answer.status_code, answer.json().get("detail")


def test_a_known_root_s_link_opens(linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    sid, _ = _up(linked_app, tmux, tmp_path, created("ses_a"), *talks("ses_a"))
    assert ask(linked_app, sid) == (200, None)


def test_a_helper_never_heard_of_is_refused(linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    sid, link = _up(linked_app, tmux, tmp_path, created("ses_a"), *talks("ses_kid"))
    assert ask(linked_app, sid) == (409, NOT_YET)
    link.on_event(updated("ses_kid", "ses_a"))
    assert ask(linked_app, sid) == (409, NOT_YET)


def test_a_root_opens_as_soon_as_it_is_said_to_be_one(linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    sid, link = _up(linked_app, tmux, tmp_path, *talks("ses_old"))
    assert ask(linked_app, sid) == (409, NOT_YET)
    link.on_event(updated("ses_old"))
    assert ask(linked_app, sid) == (200, None)  # nothing read again


@pytest.mark.parametrize("parent", [None, "ses_b"])
def test_an_archived_one_is_asked_of_its_store(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, parent: str | None
) -> None:
    db = tmp_path / "data" / "opencode" / "opencode.db"
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE part SET data = ? WHERE id = 'prt_3'", (f'{{"type": "text", "text": "{LINK}"}}',))
        conn.execute("UPDATE session SET parent_id = ? WHERE id = 'ses_a'", (parent,))
    conn.close()
    sid, _ = _up(linked_app, tmux, tmp_path, created("ses_a"))
    linked_app.state.archiver.archive(sid)
    assert ask(linked_app, sid) == ((200, None) if parent is None else (409, NOT_YET))
    db.unlink()


# --- Codex: a helper's thread is not joined ---------------------------------------------------------------------------


def test_a_codex_helper_s_words_are_no_session_s_reply(tmp_path: Path) -> None:
    client, source, auth = shared_client(tmp_path, FakeShared())
    assert source._connect() and source.refresh()
    message = {"type": "agentMessage", "id": "a9", "text": "from the helper"}
    source.apply(Message("item/completed", {"threadId": HELPER, "turnId": "t9", "item": message}))
    source.apply(Message("item/completed", {"threadId": TUI, "turnId": "t9", "item": {**message, "text": "own"}}))
    listed = [s["id"] for s in client.get("/v1/sessions", headers=auth).json()]
    assert TUI in listed and HELPER not in listed
    said = [
        item["text"]
        for sid in listed
        for item in client.get(f"/v1/sessions/{sid}/conversation", headers=auth).json()["items"]
        if item["kind"] == Kind.REPLY
    ]
    assert "own" in said and "from the helper" not in said


# --- Claude Code over Remote Control: marked on the item --------------------------------------------------------------


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[FastAPI, RemoteControlSource]:
    port = rc_fakes.FakeRemoteControl()
    port.sessions = [rc_fakes.session("cse_1")]
    helper = rc_fakes.assistant(2, {"type": "text", "text": LINK})
    helper.payload["parent_tool_use_id"] = "tu_1"
    port.events = {"cse_1": [rc_fakes.user(1, "go"), helper, rc_fakes.assistant(3, {"type": "text", "text": LINK})]}
    source = RemoteControlSource(port, {})
    source.tick()
    settings = load_settings(
        config_file=tmp_path / "none.toml", env={},
        overrides={"name": "nas", "state_dir": tmp_path / "s", "config_dir": tmp_path / "c", "serve_ui": False},
    )  # fmt: skip
    app = create_app(settings, tmux=FakeTmux(), run_loops=False, remote_control=source)
    (tmp_path / "a.txt").write_text("a")
    running = {"cse_1": ClaudeProcess(pid=7, cwd=str(tmp_path), entrypoint="cli")}
    monkeypatch.setattr(app.state.directory.processes, "running", lambda: running)
    return app, source


def test_over_remote_control_only_the_agent_s_own_reply_s_link_opens(
    remote: tuple[FastAPI, RemoteControlSource],
) -> None:
    client = phone(remote[0])
    assert client.get("/v1/sessions/cse_1").json()["capabilities"]["linked_files"] is True
    items = client.get("/v1/sessions/cse_1/conversation").json()["items"]
    answers = {
        i["helper"]: client.post(f"/v1/sessions/cse_1/items/{i['seq']}/file", json={"link": "a.txt"}).status_code
        for i in items
        if i["kind"] == Kind.REPLY
    }
    assert answers == {True: 404, False: 200}


def test_a_remote_control_session_with_no_process_here_opens_none(
    remote: tuple[FastAPI, RemoteControlSource], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _ = remote
    monkeypatch.setattr(app.state.directory.processes, "running", dict)
    assert phone(app).get("/v1/sessions/cse_1").json()["capabilities"]["linked_files"] is False
    assert ask(app, "cse_1")[0] == 409


def test_an_archived_one_kept_as_items_opens_none(
    remote: tuple[FastAPI, RemoteControlSource], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Items kept before `helper` was told have none to tell by, wherever its folder is."""
    app, _ = remote
    with monkeypatch.context() as ended:
        ended.setattr(app.state.directory.processes, "running", dict)
        ended.setattr("muxtower.sessions.archiving.ends_when_archived", lambda _: True)
        app.state.archiver.archive("cse_1")
    archived = app.state.directory.get("cse_1")
    assert archived.archived_at and archived.capabilities.conversation and not archived.capabilities.linked_files
    here = archived.model_copy(update={"on_host": True})
    assert not app.state.directory.opens_links(here)
    assert app.state.directory.opens_links(here.model_copy(update={"source": SessionSource.CODEX}))
    assert ask(app, "cse_1")[0] == 409
