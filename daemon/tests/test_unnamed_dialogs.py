"""A dialog that muxtower cannot name (a rule's `unnamed`: its title is off a short pane, or it is not known) may be a
trust prompt or a sign-in: no agent answers it. One it can name is theirs to answer as before. Made-up data."""

import hashlib
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from muxtower.hooks.events import HookEvent
from muxtower.runtimes.models import AgentState, PendingQuestion
from muxtower.runtimes.spec import INTERACTION_RULE, RuleConfig, load_runtimes
from muxtower.sessions.models import PendingAction, StateSource
from tests import screens
from tests.fakes import FakePane, FakeTmux
from tests.test_codex_177 import sign_in
from tests.test_codex_trust import codex_trust
from tests.test_trust_owner_only import call

SAID = "muxtower can't tell what this dialog is; the owner answers it"


def below(screen: str, title: str) -> str:
    """What a pane too short for the row that holds `title` still shows."""
    rows = screen.split("\n")
    [at] = [n for n, row in enumerate(rows) if title in row]
    return "\n".join(rows[at + 1 :])


CODEX_CUT = {
    "trust": below(codex_trust(120), "Trust this folder?"),
    "sign-in": below(sign_in(""), "Choose how you want"),
}
CLAUDE_CUT = {
    "login": below(screens.LOGIN_SELECT, "Select login method:"),
    "first login": below(screens.FIRST_LOGIN, "Select login method:"),
}
# Told by its key hints alone, over the status bar: no rule of the runtime's file matches it.
HINTS_ONLY = f"""\
● Working on it.

{"─" * 100}
 Made-up panel

   Some words here

 Ctrl+A to show all projects · Esc to close
  ⏵⏵ auto mode on (shift+tab to cycle)
"""
# Told by its cursor on a choice, its list indented with no-break spaces: the choices are read, its rules miss it.
MENU = "Made-up menu\n\n❯ 1. One\n\u00a0\u00a02. Two\n"
BY_HINTS = [
    MENU,
    HINTS_ONLY,
    screens.UNKNOWN_DIALOG_STATUS,
    "\n".join(screens.ASK_TABS_TALL_STATUS.split("\n")[3:]),
    screens.TRUST + "  ⏵⏵ auto mode on (shift+tab to cycle)\n",
]
AGY = {"edit": screens.AGY_EDIT, "tool": screens.AGY_TOOL, "command": screens.AGY_COMMAND}
AGY_NOT_READ = [
    screen
    for name, whole in AGY.items()
    for cut in [below(whole, {"edit": "Accept", "tool": "Allow", "command": "Run this"}[name])]
    for screen in (
        cut, cut.split("\n", 1)[1], whole.replace("\n  2.", "\n> 2.").replace("\n> 4.", "\n> 3."),
        screens.AGY_QUEUED + "\n" + whole, screens.AGY_QUEUED + "\n" + cut,
    )
]  # fmt: skip
AGY_ASKED_QUEUED = [screens.AGY_QUEUED + "\n" + s for s in (screens.AGY_QUESTION, screens.AGY_QUESTION_FORM)]
QUOTA_HALF_DRAWN = screens.AGY_QUOTA_DIALOG.replace("> Upgrade", "  Upgrade")
UNNAMED = [
    *[("agy", screen) for screen in [*AGY_NOT_READ, *AGY_ASKED_QUEUED, QUOTA_HALF_DRAWN]],
    *[("codex", screen) for screen in CODEX_CUT.values()],
    ("codex", screens.CODEX_QUOTED_CHOICES),
    *[("claude", screen) for screen in CLAUDE_CUT.values()],
    ("claude", screens.DIALOG_RESUME),
    ("claude", screens.DIALOG_MENU_ONLY),
    ("claude", screens.DIALOG_CHECKBOXES),
    *[("claude", screen) for screen in BY_HINTS],
]
BEFORE = {"claude": screens.PERMISSION, "codex": screens.CODEX_PERMISSIONS, "agy": screens.AGY_EDIT}
CALLS: tuple[tuple[str, dict[str, str]], ...] = (
    ("approve", {}),
    ("approve", {"option": "1"}),
    ("send_message", {"text": "1"}),
    ("send_message", {"text": "/compact"}),
)


def started(app: FastAPI, tmux: FakeTmux, command: str, screen: str) -> tuple[str, FakePane, str]:
    _, token = app.state.tokens.create("phone")
    pane = tmux.add_pane("default", "work", command)
    pane.screen = screen
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    return token, pane, session.id


def refused(client: TestClient, token: str, sid: str, why: str = SAID) -> None:
    for tool, arguments in CALLS:
        answer = call(client, token, tool, session_id=sid, **arguments)
        assert answer["isError"] and why in answer["content"][0]["text"], (tool, arguments, answer)


@pytest.mark.parametrize(("command", "screen"), UNNAMED)
@pytest.mark.parametrize("read_now", [False, True])
def test_no_agent_answers_a_dialog_that_cannot_be_named(
    app: FastAPI, client: TestClient, tmux: FakeTmux, command: str, screen: str, read_now: bool
) -> None:
    token, pane, sid = started(app, tmux, command, BEFORE[command] if read_now else screen)
    pane.screen = screen  # `read_now`: it came up since the last look
    refused(client, token, sid)
    assert pane.sent == []


@pytest.mark.parametrize("screen", CODEX_CUT.values(), ids=list(CODEX_CUT))
def test_the_owner_still_answers_it(app: FastAPI, client: TestClient, tmux: FakeTmux, screen: str) -> None:
    token, pane, sid = started(app, tmux, "codex", screen)
    auth = {"Authorization": f"Bearer {token}"}
    picked = client.post(f"/v1/sessions/{sid}/approve", headers=auth, json={"option": "1"})
    assert picked.status_code == 200 and pane.sent == [("key", "Enter")]


@pytest.mark.parametrize("screen", CLAUDE_CUT.values(), ids=list(CLAUDE_CUT))
def test_the_owner_still_answers_one_whose_choices_are_not_all_read(
    app: FastAPI, client: TestClient, tmux: FakeTmux, screen: str
) -> None:
    """Their keys go in as they press them."""
    token, pane, sid = started(app, tmux, "claude", screen)
    auth = {"Authorization": f"Bearer {token}"}
    for key in ("Down", "Enter"):
        assert client.post(f"/v1/sessions/{sid}/input", headers=auth, json={"key": key}).status_code == 204
    assert pane.sent == [("key", "Down"), ("key", "Enter")]


@pytest.mark.parametrize(("command", "screen"), [("claude", screens.QUESTION), ("codex", screens.CODEX_QUESTION)])
def test_an_agent_still_answers_a_question_known_by_name(
    app: FastAPI, client: TestClient, tmux: FakeTmux, command: str, screen: str
) -> None:
    token, pane, sid = started(app, tmux, command, screen)
    assert not call(client, token, "approve", session_id=sid, option="1")["isError"]
    assert pane.sent


def hooked(app: FastAPI, tmux: FakeTmux, tool: str, tool_input: dict[str, Any]) -> tuple[str, FakePane, str]:
    """Its hook reports the prompt, whose screen alone reads as a dialog not known."""
    token, pane, sid = started(app, tmux, "claude", screens.IDLE_BOX)
    with app.state.sessions.repo.db.connect() as conn:
        conn.execute("UPDATE sessions SET hook_token_hash = ?", (hashlib.sha256(b"t").hexdigest(),))
    event = "PreToolUse" if tool == "AskUserQuestion" else "PermissionRequest"
    app.state.sessions.apply_hook(sid, "t", HookEvent(hook_event_name=event, tool_name=tool, tool_input=tool_input))
    pane.screen = screens.MULTISELECT_WRAPPED
    app.state.monitor.tick()
    assert load_runtimes(None)["claude-code"].cannot_name(app.state.directory.get(sid).matched_rule)
    return token, pane, sid


def test_an_agent_still_answers_a_question_its_hook_told(app: FastAPI, client: TestClient, tmux: FakeTmux) -> None:
    choices = [{"label": label, "description": ""} for label in ("Made-up one", "Made-up two")]
    asked = {"questions": [{"question": "Which ones?", "header": "Pick", "options": choices}]}
    token, pane, sid = hooked(app, tmux, "AskUserQuestion", asked)
    assert app.state.directory.get(sid).pending.questions
    said = call(client, token, "send_message", session_id=sid, text="the first one")
    assert SAID not in said["content"][0]["text"]
    assert not said["isError"] and pane.sent


def test_a_permission_its_hook_told_is_the_owners_over_a_dialog_not_known(
    app: FastAPI, client: TestClient, tmux: FakeTmux
) -> None:
    token, pane, sid = hooked(app, tmux, "Bash", {"command": "make-up"})
    assert app.state.directory.get(sid).state == AgentState.NEEDS_PERMISSION
    refused(client, token, sid)
    assert pane.sent == []


@pytest.mark.parametrize(("state", "why"), [
    (AgentState.NEEDS_ANSWER, None), (AgentState.NEEDS_PERMISSION, SAID), (AgentState.PLAN_REVIEW, SAID),
])  # fmt: skip
def test_only_a_question_the_agents_server_reports_is_an_agents_to_answer(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, state: AgentState, why: str | None
) -> None:
    _, _, sid = started(app, tmux, "codex", CODEX_CUT["sign-in"])
    questions = [PendingQuestion(question="Which?", options=[])] if state == AgentState.NEEDS_ANSWER else []
    shown = app.state.directory.get(sid).model_copy(
        update={"state": state, "state_source": StateSource.REMOTE, "matched_rule": None,
                "pending": PendingAction(state=state, request_id="q1", questions=questions)}
    )  # fmt: skip
    monkeypatch.setattr(app.state.directory, "get", lambda _: shown)
    assert app.state.directory.owners_prompt(sid) == why


@pytest.mark.parametrize("screen", BY_HINTS)
def test_what_only_the_interaction_area_tells_has_no_name(screen: str) -> None:
    claude = load_runtimes(None)["claude-code"]
    found = claude.classify(screen)
    assert (found.state, found.rule) == (AgentState.NEEDS_ANSWER, INTERACTION_RULE)
    assert claude.cannot_name(INTERACTION_RULE)


def test_a_menu_can_be_told_by_its_cursor_alone() -> None:
    assert [option.key for option in load_runtimes(None)["claude-code"].classify(MENU).options] == ["1", "2"]


def test_which_shipped_rules_name_no_dialog() -> None:
    """All in one place: a new catch-all is added here, with `unnamed = true` in its TOML."""
    found = {name: [r.name for r in rt.config.rules if r.unnamed] for name, rt in load_runtimes(None).items()}
    assert {name: rules for name, rules in found.items() if rules} == {
        "antigravity": ["permission-queued", "question-queued", "permission-form", "quota-form"],
        "claude-code": ["dialog-footer", "dialog-menu", "dialog-checkboxes"],
        "codex": ["approval-unclear", "approval-unknown", "dialog-unknown"],
    }


def test_only_a_dialogs_rule_can_be_unnamed() -> None:
    rule = {"name": "made-up", "pattern": "x", "unnamed": True}
    assert RuleConfig.model_validate({**rule, "state": AgentState.NEEDS_ANSWER}).unnamed
    with pytest.raises(ValidationError, match="are for a dialog"):
        RuleConfig.model_validate({**rule, "state": AgentState.IDLE})
