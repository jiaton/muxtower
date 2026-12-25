"""A trust prompt and a sign-in screen are the owner's to answer: an agent's MCP approve and send_message are refused
while one shows, as last read or as the screen reads now (any runtime's `needs_trust` rule, or one with `login`).
Other prompts are theirs to answer as before. Made-up data."""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from muxtower.errors import Conflict
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import RuleConfig, Step
from muxtower.terminal.models import SendInput
from tests import screens
from tests.fakes import FakeTmux
from tests.screen_proof import redrawn
from tests.test_codex_trust import codex_trust
from tests.test_inbox_mcp import _rpc
from tests.test_trust_dialog import trust_screen

TRUST = {"claude": trust_screen(120), "codex": codex_trust(120), "agy": screens.AGY_TRUST}
ASKS = {"claude": screens.PERMISSION, "codex": screens.CODEX_PERMISSIONS, "agy": screens.AGY_EDIT}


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


NARROW = {"folder": (screens.TRUST, "workspace-trust"), "MCP server": (screens.MCP_TRUST, "mcp-server-trust")}


@pytest.mark.parametrize("width", [30, 32, 34])
@pytest.mark.parametrize("what", NARROW)
@pytest.mark.parametrize("read_now", [False, True])
@pytest.mark.parametrize("margin", [0, 2])
def test_nor_in_a_pane_so_narrow_that_its_footer_wraps(
    app: FastAPI, client: TestClient, tmux: FakeTmux, what: str, width: int, read_now: bool, margin: int
) -> None:
    """`margin`: cells its words leave free on the right."""
    _, token = app.state.tokens.create("phone")
    screen, rule = NARROW[what]
    narrow = redrawn(screen, width - margin).replace("─" * (width - margin), "─" * width)  # its rule is as wide as ever
    assert "to cancel" not in narrow.rstrip().split("\n")[-1] or (width, margin) == (34, 0)  # wrapped up to 32
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen, pane.width = (screens.PERMISSION, None) if read_now else (narrow, width)
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    if not read_now:
        assert (session.state, session.matched_rule) == (AgentState.NEEDS_TRUST, rule)
    pane.screen, pane.width = narrow, width
    said: tuple[tuple[str, dict[str, str]], ...] = (
        ("approve", {}),
        ("approve", {"option": "2"}),
        ("send_message", {"text": "2"}),
    )
    for tool, arguments in said:
        refused = call(client, token, tool, session_id=session.id, **arguments)
        assert refused["isError"] and "the owner's to answer" in refused["content"][0]["text"], refused
    assert pane.sent == []


@pytest.mark.parametrize("width", [30, 32, 48])
def test_words_right_under_a_wrapped_footer_are_not_joined_to_it(app: FastAPI, width: int) -> None:
    """The row that ends a footer says only "to cancel": its hint ends there all the same, and what follows is none."""
    claude = app.state.sessions.runtimes["claude-code"]
    footer = [" Enter to confirm · Esc", " to cancel"]
    said = " Say yes"
    assert claude.interaction.joined([*footer, said], lambda _: False) == [*footer, said]
    assert claude.interaction.joined(["─" * width, *footer], lambda _: False)[1:] == [
        " Enter to confirm · Esc to cancel"
    ]


@pytest.mark.parametrize("command", TRUST)
def test_other_prompts_are_still_theirs_to_answer(
    app: FastAPI, client: TestClient, tmux: FakeTmux, command: str
) -> None:
    _, token = app.state.tokens.create("phone")
    pane = tmux.add_pane("default", "work", command)
    pane.screen = ASKS[command]
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    option = {"option": "1"} if command == "agy" else {}  # which recommends none
    assert not call(client, token, "approve", session_id=session.id, **option)["isError"]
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


@pytest.mark.parametrize("restarted", [False, True])
def test_nothing_from_an_agent_goes_into_a_login_terminal(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, restarted: bool
) -> None:
    """`claude auth login` in a terminal of its own: no agent, no dialog, and its screen reads as idle."""
    app = make_app()
    _, token = app.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {token}"}
    sid = TestClient(app).post("/v1/claude-login", headers=auth).json()["session"]["id"]
    if restarted:
        app = make_app()
    client = TestClient(app)
    [pane] = tmux.panes.values()
    pane.screen = "Opening browser to sign in…\nPaste code here if prompted > "
    app.state.monitor.tick()
    assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["login_terminal"] is True
    said: tuple[tuple[str, dict[str, str]], ...] = (
        ("approve", {}),
        ("approve", {"option": "1"}),
        ("send_message", {"text": "1"}),
        ("send_message", {"text": "/compact"}),
    )
    for tool, arguments in said:
        refused = call(client, token, tool, session_id=sid, **arguments)
        assert refused["isError"], refused
        assert "a sign-in screen is the owner's to answer" in refused["content"][0]["text"], refused
    for tool in ("deny", "interrupt"):
        call(client, token, tool, session_id=sid)
        assert pane.sent == [], tool
    directory = app.state.directory
    assert directory.send_if_no_dialog(sid, SendInput(text="an event", enter=True)) is False
    with pytest.raises(Conflict, match="only the owner types there"):  # a task, an event, a fresh start's handover
        directory.refuse_unowned_text(directory.get(sid), "a task")
    assert pane.sent == []
    code = {"text": "made-up-code#state", "enter": True}
    assert client.post(f"/v1/sessions/{sid}/input", headers=auth, json=code).status_code == 204
    assert pane.sent == [("text", "made-up-code#state"), ("key", "Enter")]


def test_a_task_to_a_login_terminal_is_refused_to_its_sender(app: FastAPI, client: TestClient, auth: dict[str, str],
                                                            tmux: FakeTmux) -> None:  # fmt: skip
    sid = client.post("/v1/claude-login", headers=auth).json()["session"]["id"]
    worker = tmux.add_pane("default", "work", "claude")
    worker.screen = screens.IDLE_BOX
    app.state.monitor.tick()
    [sender] = [s.id for s in app.state.directory.list() if s.id != sid]
    with pytest.raises(Conflict, match="only the owner types there"):
        app.state.team_tasks.send(sender, "agent", sid, "do this")
    assert all(pane.sent == [] for pane in tmux.panes.values())
