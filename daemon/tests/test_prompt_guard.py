"""A prompt can change between a tool's first look and the keys. Only made-up panes."""

import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Unavailable
from muxtower.runtimes.models import AgentState
from muxtower.sessions.live import HookState
from tests import screens
from tests.fakes import FakeTmux
from tests.test_trust_owner_only import ASKS, TRUST, call


@pytest.mark.parametrize("tool", ["approve", "send_message"])
@pytest.mark.parametrize("unreadable", [False, True])
@pytest.mark.parametrize("new", [TRUST["claude"], screens.LOGIN_SELECT], ids=["trust", "login"])
def test_the_capture_that_decides_the_keys_must_still_allow_them(
    app: FastAPI,
    client: TestClient,
    tmux: FakeTmux,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    unreadable: bool,
    new: str,
) -> None:
    _, token = app.state.tokens.create("phone")  # an MCP call even with a device token
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = ASKS["claude"]
    app.state.monitor.tick()
    directory = app.state.directory
    [session] = directory.list()
    screen = directory.screen

    def before(sid: str, history: int):
        old = screen(sid, history)
        pane.screen = new
        app.state.sessions.live_of(sid).hook = HookState(AgentState.NEEDS_PERMISSION, time.monotonic(), "Bash")
        if unreadable:
            raise Unavailable("screen unavailable")
        return old

    monkeypatch.setattr(directory, "screen", before)
    args = {"text": "1"} if tool == "send_message" else {"option": "1"}
    result = call(client, token, tool, session_id=session.id, **args)
    assert not pane.sent
    assert result["isError"] and "the owner's to answer" in result["content"][0]["text"]


def test_a_paste_followed_by_trust_never_gets_its_enter(
    app: FastAPI, client: TestClient, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = app.state.tokens.create("phone")
    pane = tmux.add_pane("default", "work", "claude")
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    paste = tmux.paste

    def change(ref, text):
        paste(ref, text)
        pane.screen = TRUST["claude"]

    monkeypatch.setattr(tmux, "paste", change)
    result = call(client, token, "send_message", session_id=session.id, text="two\nlines")
    assert len(pane.sent) == 1 and pane.sent[0][0] != "key"
    assert result["isError"]
    app.state.terminal.submits.check()
    assert len(pane.sent) == 1


@pytest.mark.parametrize("tool", ["approve", "send_message"])
def test_a_failed_final_capture_does_not_forward(
    app: FastAPI, client: TestClient, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    from muxtower.errors import NotFound

    _, token = app.state.tokens.create("phone")
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = ASKS["claude"]
    app.state.monitor.tick()
    [session] = app.state.directory.list()

    def gone(ref):
        raise NotFound("pane gone")

    monkeypatch.setattr(tmux, "capture_sized", gone)
    args = {"text": "1"} if tool == "send_message" else {"option": "1"}
    result = call(client, token, tool, session_id=session.id, **args)
    assert result["isError"] and not pane.sent
    assert "cannot verify" in result["content"][0]["text"] or "target disappeared" in result["content"][0]["text"]


@pytest.mark.parametrize("extra", [{"dialog_rule": "permission"}, {"box_unseen_ok": True}, {}])
def test_no_message_override_can_authorize_trust(app: FastAPI, tmux: FakeTmux, extra: dict[str, object]) -> None:
    from muxtower.errors import Conflict
    from muxtower.terminal.models import SendInput

    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = ASKS["claude"]
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    pane.screen = TRUST["claude"]
    with pytest.raises(Conflict):
        app.state.directory.send_input(
            session.id,
            SendInput.model_validate({"text": "1", "enter": True, **extra}),
            into_dialog=True,
            restricted=True,
        )
    assert not pane.sent
