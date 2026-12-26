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


@pytest.mark.parametrize("form", [False, True])
def test_an_arrow_does_not_authorize_confirmation(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, form: bool
) -> None:
    from muxtower.errors import KeysSent
    from tests.test_answers import SIZE, ClaudeCodeDialog

    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = ClaudeCodeDialog([SIZE]).screen() if form else screens.PERMISSION
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    if form:
        app.state.sessions.live_of(session.id).hook = HookState(
            AgentState.NEEDS_ANSWER, time.monotonic(), questions=[SIZE]
        )
    send = tmux.send_key

    def change(ref, key):
        send(ref, key)
        pane.screen = TRUST["claude"]

    monkeypatch.setattr(tmux, "send_key", change)
    with pytest.raises(KeysSent, match="owner's"):
        app.state.directory.approve(session.id, None if form else "2", [["Large"]] if form else None, restricted=True)
    assert pane.sent == [("key", "Down")]


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("unreadable", [False, True])
def test_automatic_enter_needs_more_than_an_exact_box_match(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, restart: bool, unreadable: bool
) -> None:
    from muxtower.terminal.models import SendInput
    from tests.test_submit import Clock, box

    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = box("")
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    submits = app.state.terminal.submits
    clock = Clock()
    submits.clock = clock
    app.state.directory.send_input(session.id, SendInput(text="hello", enter=True))
    pane.screen = box("hello")
    if restart:
        submits._typed.clear()
        submits.read_back(submits.store)
    assert session.id in submits._typed
    with monkeypatch.context() as patch:
        shown = None if unreadable else (TRUST["claude"], 100, None)
        patch.setattr(tmux, "capture_sized", lambda ref: shown)
        clock.now += 10
        submits.check()
        record = app.state.sessions.record(session.id)
        assert not submits.push(record, app.state.sessions.runtime_of(record))
        assert submits._typed[session.id].pushes == 0
        assert pane.sent == [("text", "hello"), ("key", "Enter")]
    unsent = submits.unsent(session.id)
    assert unsent is not None
    app.state.directory.resolve_unsent(session.id, unsent.id, send=True)
    assert pane.sent[2:] == [("key", "Enter")]


@pytest.mark.parametrize("fail_typing", [True, False])
def test_no_replay_record_before_enter_is_allowed(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, fail_typing: bool
) -> None:
    from muxtower.errors import Conflict
    from muxtower.terminal.models import SendInput
    from tests.test_submit import Clock, box

    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = box("")
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    submits = app.state.terminal.submits
    clock = Clock()
    submits.clock = clock
    send = tmux.send_text
    persisted = []

    def interrupted(ref, text):
        send(ref, text)
        pane.ansi = box(text)
        persisted.extend(submits.store.load())
        if fail_typing:
            raise Unavailable("typing interrupted")
        pane.screen = TRUST["claude"]

    monkeypatch.setattr(tmux, "send_text", interrupted)
    monkeypatch.setattr(submits.store, "drop", lambda sid: None)
    with pytest.raises((Unavailable, Conflict)):
        app.state.directory.send_input(session.id, SendInput(text="hello", enter=True), restricted=True)
    assert not persisted
    pane.screen = box("hello")
    clock.now += 10
    submits.check()
    submits._typed.clear()
    submits.read_back(submits.store)
    clock.now += 10
    submits.check()
    assert pane.sent == [("text", "hello")]


def test_a_checked_message_can_still_retry_a_lost_enter_after_restart(app: FastAPI, tmux: FakeTmux) -> None:
    from muxtower.terminal.models import SendInput
    from tests.test_submit import Clock, box

    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = box("")
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    submits = app.state.terminal.submits
    clock = Clock()
    submits.clock = clock
    app.state.directory.send_input(session.id, SendInput(text="hello", enter=True), restricted=True)
    pane.screen = box("hello")
    submits._typed.clear()
    submits.read_back(submits.store)
    clock.now += 10
    submits.check()
    assert pane.sent == [("text", "hello"), ("key", "Enter"), ("key", "Enter")]


@pytest.mark.parametrize("delivered", [True, False])
def test_a_save_failure_after_enter_keeps_the_delivery_check_in_memory(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, delivered: bool
) -> None:
    import sqlite3

    from muxtower.terminal.models import SendInput
    from tests.test_submit import Clock, box

    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = box("")
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    submits = app.state.terminal.submits
    clock = Clock()
    submits.clock = clock
    calls = []

    def unavailable(row):
        calls.append(list(pane.sent))
        raise sqlite3.OperationalError("sensitive storage detail")

    monkeypatch.setattr(submits.store, "save", unavailable)
    app.state.directory.send_input(session.id, SendInput(text="hello", enter=True), restricted=True)
    assert calls == [[("text", "hello"), ("key", "Enter")]]
    assert "restart" in caplog.text and "sensitive storage detail" not in caplog.text
    typed = submits._typed[session.id]
    assert typed.since == clock.now
    pane.screen = box("" if delivered else "hello")
    for _ in range(3):
        clock.now += 10
        submits.check()
    assert typed.told.is_set() and typed.went is delivered
    assert (submits.unsent(session.id) is None) is delivered
    assert pane.sent.count(("key", "Enter")) == (1 if delivered else 3)
