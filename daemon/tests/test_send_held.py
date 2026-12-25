"""The owner's Send of a message held for a dialog that is gone: an ordinary message, never typed into a dialog, never
sent by itself, and still held, in its place, whenever it cannot go."""

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.nodes.api import NodeApi
from muxtower.nodes.hub import NodeLink
from muxtower.nodes.protocol import Hello
from muxtower.sessions.directory import PREVIEW_CHARS
from muxtower.sessions.held import HeldInput, HeldMessage
from muxtower.terminal.models import ImageInput
from tests import screens
from tests.fakes import FakePane, FakeTmux
from tests.test_first_message import EMPTY_BOX
from tests.test_linked_answers import Server, _held_two, linked_app, server, status  # noqa: F401 - two are fixtures

DIALOGS = {
    "claude, a plan": ("claude", screens.PLAN),
    "codex, a question": ("codex", screens.CODEX_QUESTION),
    "codex, a plan": ("codex", screens.CODEX_PLAN),
}
# Codex's box as it is read with nothing in it: its placeholder is told from typed text by the cursor and colours.
BOX = {"claude": (screens.IDLE_BOX, None), "codex": (EMPTY_BOX["codex"], (2, 0))}
SENT = [("text", "also do X"), ("key", "Enter")]


class Held:
    """A session with "also do X" sent while a dialog showed, over the API."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, command: str = "claude", dialog: str = screens.PLAN) -> None:
        self.app, self.command = app, command
        _, token = app.state.tokens.create("phone")
        self.client, self.auth = TestClient(app), {"Authorization": f"Bearer {token}"}
        self.pane: FakePane = tmux.add_pane("default", "work", command)
        self.shows(dialog)
        self.id: str = self.client.get("/v1/sessions", headers=self.auth).json()[0]["id"]
        self.url = f"/v1/sessions/{self.id}"
        self.hold("also do X")

    def hold(self, text: str) -> None:
        sent = self.client.post(f"{self.url}/input", headers=self.auth, json={"text": text, "enter": True})
        assert sent.status_code == 202

    def shows(self, screen: str, cursor: tuple[int, int] | None = None) -> None:
        self.pane.screen, self.pane.cursor = screen, cursor
        self.app.state.monitor.tick()

    def held(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = self.client.get(self.url, headers=self.auth).json()["held_inputs"]
        return found

    def send(self, at: int = 0) -> tuple[int, str]:
        said = self.client.post(f"{self.url}/held-inputs/{self.held()[at]['id']}/send", headers=self.auth)
        return said.status_code, said.json()["detail"] if said.content else ""


@pytest.mark.parametrize("name", DIALOGS)
def test_once_its_dialog_is_gone_the_owner_sends_it_and_nothing_else_does(
    app: FastAPI, tmux: FakeTmux, name: str
) -> None:
    s = Held(app, tmux, *DIALOGS[name])
    [held] = s.held()
    assert (held["delivery"], held["kind"], held["text"]) == ("owner", "dialog", "also do X")
    for _ in range(3):
        s.shows(*BOX[s.command])
    assert s.pane.sent == [] and s.held() == [held]  # never by itself
    assert s.send() == (204, "")
    assert s.pane.sent == SENT and s.held() == []
    again = s.client.post(f"{s.url}/held-inputs/{held['id']}/send", headers=s.auth)
    assert again.status_code == 404 and s.pane.sent == SENT


@pytest.mark.parametrize("name", DIALOGS)
def test_never_into_a_dialog_that_came_up_since_the_last_look(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    s = Held(app, tmux, *DIALOGS[name])
    held = s.held()
    assert s.send()[0] == 409  # the one it was held for still shows
    s.shows(*BOX[s.command])
    s.pane.screen = DIALOGS[name][1]  # no tick yet
    code, why = s.send()
    assert (code, why) == (409, "it shows a dialog: answer that first")
    assert s.pane.sent == [] and s.held() == held


def test_not_while_the_last_look_still_has_the_dialog(app: FastAPI, tmux: FakeTmux) -> None:
    s = Held(app, tmux)
    s.pane.screen = screens.IDLE_BOX
    assert s.send()[0] == 409 and s.pane.sent == [] and len(s.held()) == 1


def test_text_in_the_input_box_keeps_it_held_in_its_place(app: FastAPI, tmux: FakeTmux) -> None:
    s = Held(app, tmux)
    s.hold("and Y")
    s.hold("and Z")
    rule = "─" * 60
    s.shows(f"{rule}\n❯ half a thought\n{rule}\n  ? for shortcuts\n")
    held = s.held()
    code, why = s.send(1)
    assert code == 409 and "already holds text" in why
    assert s.held() == held and s.pane.sent == []
    s.shows(screens.IDLE_BOX)
    assert s.send(1)[0] == 204
    assert s.pane.sent[0] == ("text", "and Y") and [h["text"] for h in s.held()] == ["also do X", "and Z"]


def test_an_input_box_that_is_not_seen_keeps_it_until_the_owner_sends_it_anyway(app: FastAPI, tmux: FakeTmux) -> None:
    """It is the owner's own message: refused with the reason, and sent all the same on their word."""
    s = Held(app, tmux)
    s.hold("and Y")
    s.shows(screens.TRANSCRIPT_VIEW)
    before = s.held()
    where = f"{s.url}/held-inputs/{before[1]['id']}/send"
    refused = s.client.post(where, headers=s.auth)
    assert refused.status_code == 409 and refused.json()["code"] == "input_box_not_known"
    assert s.held() == before and s.pane.sent == []  # in its place, and nothing typed
    assert s.client.post(where, params={"box_unseen_ok": True}, headers=s.auth).status_code == 204
    assert s.pane.sent == [("text", "and Y"), ("key", "Enter")] and s.held() == before[:1]


def test_an_agent_that_has_ended_keeps_it(app: FastAPI, tmux: FakeTmux) -> None:
    s = Held(app, tmux)
    s.shows(screens.IDLE_BOX)
    held = app.state.directory.held_views(s.id)
    tmux.die_untold(app.state.sessions.record(s.id).pane)
    code, why = s.send()
    assert code == 409 and "ended" in why
    assert app.state.directory.held_views(s.id) == held and s.pane.sent == []


def test_a_send_that_breaks_keeps_it_for_the_owner_and_says_nothing_of_it(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    s = Held(app, tmux)
    s.shows(screens.IDLE_BOX)

    def broken(*_: object, **__: object) -> None:
        raise RuntimeError("could not type: also do X")

    monkeypatch.setattr(app.state.directory, "send_input", broken)
    code, why = s.send()
    assert code == 409 and "also do X" not in why
    assert [h["delivery"] for h in s.held()] == ["owner"]
    assert "also do X" not in caplog.text


def test_one_held_through_a_login_is_neither_sent_nor_shown_and_then_waits_for_the_owner(
    app: FastAPI, tmux: FakeTmux
) -> None:
    s = Held(app, tmux)
    s.shows(screens.LOGIN_SELECT)
    s.hold("example-code")
    assert [h["text"] for h in s.held()] == [None, None]
    assert s.send(1)[0] == 409
    s.pane.screen = screens.IDLE_BOX
    assert s.send(1)[0] == 409 and s.pane.sent == []  # the login ended, and no look has seen that yet
    s.shows(screens.IDLE_BOX)
    s.shows(screens.IDLE_BOX)
    assert [(h["text"], h["delivery"]) for h in s.held()] == [("also do X", "owner"), ("example-code", "owner")]
    assert s.pane.sent == []  # none by itself
    key = s.held()[1]["id"]
    assert s.client.delete(f"{s.url}/held-inputs/{key}", headers=s.auth).status_code == 204
    assert s.send(0)[0] == 204
    assert s.held() == [] and s.pane.sent == SENT


def test_its_notice_shows_its_first_line_only(app: FastAPI, tmux: FakeTmux) -> None:
    s = Held(app, tmux)
    s.hold("\n  Fix it.  \nThen say so.")
    s.hold("x" * 500)
    picture = ImageInput(media_type="image/png", data="aGk=")
    app.state.directory._held[s.id]["p"] = HeldInput(HeldMessage(text="", enter=True, copies=(picture,)), False)
    texts = [h["text"] for h in s.held()]
    assert texts[:2] == ["also do X", "Fix it."] and texts[3] is None
    assert len(texts[2]) == PREVIEW_CHARS and texts[2].endswith("x…")


def test_a_linked_pane_takes_it_between_turns(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server  # noqa: F811 - fixtures
) -> None:  # fmt: skip
    sid, link = _held_two(linked_app, tmux, tmp_path)
    directory = linked_app.state.directory
    directory._require_owner(sid)
    _, third = (view.id for view in directory.held_views(sid))
    link.on_event(status("ses_a", "busy"))
    with pytest.raises(Exception, match="at work"):
        directory.send_held(sid, third)
    link.on_event(status("ses_a", "idle"))
    directory.send_held(sid, third)
    assert server.posts()[-1][1] == {"parts": [{"type": "text", "text": "third"}]}
    assert [view.text for view in directory.held_views(sid)] == ["second"]


@pytest.mark.parametrize(("protocol", "unseen"), [(9, False), (10, False), (10, True)])
def test_a_node_sends_its_own_and_an_older_one_is_asked_nothing(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, protocol: int, unseen: bool
) -> None:
    node = make_app(state_dir=tmp_path / "node")
    s = Held(node, tmux)
    s.shows(screens.TRANSCRIPT_VIEW if unseen else screens.IDLE_BOX)
    params = {"box_unseen_ok": True} if unseen else {}  # the owner's word crosses the link
    api = NodeApi(node.state.directory, None, None, None, node.state.audit, None)  # type: ignore[arg-type]
    hub = make_app(state_dir=tmp_path / "hub")
    name, _ = hub.state.nodes.claim("build-box")
    hub.state.nodes.on_event(name, "sessions", api.sessions())
    _, token = hub.state.tokens.create("phone")
    url = f"/v1/sessions/{name}~{s.id}"
    asked: list[str] = []

    async def run() -> SimpleNamespace:
        async def send(frame: str) -> None:
            request = json.loads(frame)
            asked.append(request["method"])
            result = await asyncio.to_thread(api.handle, request["method"], request["params"])
            link.answered({"id": request["id"], "result": result})

        async def hangup(_: int) -> None:
            pass

        link = NodeLink(name, send, hangup)
        hub.state.nodes.take(name, link, Hello(protocol=protocol, oldest=1, name=name, version="1"))

        def ask() -> SimpleNamespace:
            client, auth = TestClient(hub), {"Authorization": f"Bearer {token}"}
            [held] = client.get(url, headers=auth).json()["held_inputs"]
            said = client.post(f"{url}/held-inputs/{held['id']}/send", params=params, headers=auth)
            return SimpleNamespace(code=said.status_code, body=said.text, text=held["text"])

        return await asyncio.to_thread(ask)

    said = asyncio.run(run())
    assert said.text == "also do X"
    if protocol == 9:
        assert said.code == 409 and "update muxtower there" in said.body
        assert (asked, s.pane.sent, len(s.held())) == ([], [], 1)
    else:
        assert said.code == 204 and asked == ["send_held_input"]
        assert s.pane.sent == SENT and s.held() == []


def test_one_kept_through_a_restart_of_its_machine_can_be_sent(app: FastAPI, tmux: FakeTmux) -> None:
    s = Held(app, tmux, "claude", screens.PERMISSION)
    assert [h["delivery"] for h in s.held()] == ["auto"]
    repo = app.state.sessions.repo
    record = repo.get(s.id)
    record.interrupted_at = datetime.now(UTC)
    repo.upsert(record)
    app.state.directory.input_ended(s.id)
    record.interrupted_at = None  # started again
    repo.upsert(record)
    s.shows(screens.IDLE_BOX)
    assert s.pane.sent == [] and [h["delivery"] for h in s.held()] == ["owner"]
    assert s.send()[0] == 204 and s.pane.sent == SENT
