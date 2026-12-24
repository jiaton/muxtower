"""A trust prompt and a sign-in screen are the owner's to answer: an agent's MCP approve and send_message are refused
while one shows, as last read or as the screen reads now (any runtime's `needs_trust` rule, or one with `login`).
Other prompts are theirs to answer as before. Made-up data."""

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import RuleConfig, Step
from muxtower.terminal.models import SendInput
from tests import screens
from tests.fakes import FakeTmux
from tests.test_codex_trust import codex_trust
from tests.test_inbox_mcp import _rpc
from tests.test_trust_dialog import trust_screen

TRUST = {"claude": trust_screen(120), "codex": codex_trust(120)}
ASKS = {"claude": screens.PERMISSION, "codex": screens.CODEX_PERMISSIONS}


def call(client: TestClient, token: str, name: str, **arguments: Any) -> dict[str, Any]:
    return _rpc(client, token, "tools/call", {"name": name, "arguments": arguments}).json()["result"]  # type: ignore[no-any-return]


@pytest.mark.parametrize("command", TRUST)
@pytest.mark.parametrize("read_now", [False, True])
def test_an_agent_can_neither_approve_nor_type_into_a_trust_prompt(
    app: FastAPI, client: TestClient, tmux: FakeTmux, command: str, read_now: bool
) -> None:
    _, token = app.state.tokens.create("phone")
    pane = tmux.add_pane("default", "work", command)
    pane.screen = ASKS[command] if read_now else TRUST[command]
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    if read_now:  # it came up since the last look: its screen says so
        assert session.state == AgentState.NEEDS_PERMISSION
        pane.screen = TRUST[command]
    for tool, arguments in (("approve", {}), ("send_message", {"text": "yes"})):
        refused = call(client, token, tool, session_id=session.id, **arguments)
        assert refused["isError"] and "the owner's to answer" in refused["content"][0]["text"], refused
    assert pane.sent == []


SIGN_IN = [
    ("claude", screens.LOGIN_SELECT),
    ("claude", screens.FIRST_LOGIN),
    ("claude", screens.LOGIN_CODE),
    ("codex", screens.CODEX_FIRST_SIGN_IN),
    ("agy", screens.AGY_SIGN_IN),
]


@pytest.mark.parametrize(("command", "sign_in"), SIGN_IN)
@pytest.mark.parametrize("read_now", [False, True])
def test_an_agent_can_neither_approve_nor_type_into_a_sign_in_screen(
    app: FastAPI, client: TestClient, tmux: FakeTmux, command: str, sign_in: str, read_now: bool
) -> None:
    _, token = app.state.tokens.create("phone")
    pane = tmux.add_pane("default", "work", command)
    before = {"claude": screens.PERMISSION, "codex": screens.CODEX_PERMISSIONS, "agy": ""}
    pane.screen = before[command] if read_now else sign_in
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    pane.screen = sign_in
    said: tuple[tuple[str, dict[str, str]], ...] = (
        ("approve", {}),
        ("approve", {"option": "1"}),
        ("send_message", {"text": "1"}),
    )
    for tool, arguments in said:
        refused = call(client, token, tool, session_id=session.id, **arguments)
        assert refused["isError"], refused
        assert "a sign-in screen is the owner's to answer" in refused["content"][0]["text"], refused
    # A task, a trigger's event and a watch's go in only where no dialog shows.
    assert app.state.directory.send_if_no_dialog(session.id, SendInput(text="1", enter=True)) is False
    assert pane.sent == []
    if sign_in != screens.LOGIN_CODE and command != "agy":  # the owner still picks (agy's: in its terminal)
        url = f"/v1/sessions/{session.id}/approve"
        picked = client.post(url, headers={"Authorization": f"Bearer {token}"}, json={"option": "1"})
        assert picked.status_code == 200
        assert pane.sent


@pytest.mark.parametrize("command", TRUST)
def test_other_prompts_are_still_theirs_to_answer(
    app: FastAPI, client: TestClient, tmux: FakeTmux, command: str
) -> None:
    _, token = app.state.tokens.create("phone")
    pane = tmux.add_pane("default", "work", command)
    pane.screen = ASKS[command]
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    assert not call(client, token, "approve", session_id=session.id)["isError"]
    assert pane.sent
    pane.sent.clear()
    assert not call(client, token, "send_message", session_id=session.id, text="use the staging bucket")["isError"]
    assert pane.sent


def test_deny_and_hold_input_are_for_dialogs_only() -> None:
    with pytest.raises(ValidationError):
        RuleConfig(name="quits", state=AgentState.IDLE, pattern="x", deny=[Step(key="C-c")])
    with pytest.raises(ValidationError):
        RuleConfig(name="holds", state=AgentState.BUSY, pattern="x", hold_input=True)
    RuleConfig(name="trust", state=AgentState.NEEDS_TRUST, pattern="x", deny=[Step(key="C-c")], hold_input=True)


def test_a_runtime_that_lists_no_choices_for_trust_recommends_none() -> None:
    from muxtower.runtimes.spec import load_runtimes
    from muxtower.sessions.models import Option

    options = [Option(key="1", label="No, exit"), Option(key="2", label="Yes, I trust this folder")]
    for rt in load_runtimes(None).values():  # every shipped runtime, those without a needs_trust entry too
        assert rt.choose_option(AgentState.NEEDS_TRUST, options) is None, rt.name
    rt = load_runtimes(None)["claude-code"]
    rt.prefer.pop(AgentState.NEEDS_TRUST)  # no entry: still none (no fall back to [approve].default "^Yes")
    assert rt.choose_option(AgentState.NEEDS_TRUST, options) is None
    assert rt.choose_option(AgentState.NEEDS_PERMISSION, options) == "2"  # other states fall back as before
