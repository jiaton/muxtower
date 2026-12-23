"""Codex's auto-approve answers its permissions, never a plan or a question that quotes one."""

import asyncio
import hashlib

import pytest
from fastapi import FastAPI

from muxtower.approval.auto import AutoApprover
from muxtower.hooks.events import HookEvent
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.models import UpdateSession
from tests import screens
from tests.fakes import FakeTmux

CODEX = load_runtimes(None)["codex"]
ASKS = "Would you like to run the following command?"
WHOLE = screens.CODEX_COMMAND.strip("\n")
QUOTES = {
    "its words": f'  When it asks "{ASKS}", say yes.',
    "the whole dialog": "\n".join(f"  {line}" for line in WHOLE.splitlines()),
}
STEPS = "".join(f"  Then made-up step {n}\n" for n in range(1, 31))
YES_NO = screens.CODEX_QUESTION.replace("Option 1", "Yes").replace("Option 2", "No").replace("Option 3", "Later")
RATE = screens.CODEX_RATE_LIMIT
NETWORK = (
    screens.CODEX_COMMAND.replace(ASKS, 'Do you want to approve network access to "example.com"?')
    .replace("  $ echo hello world\n\n", "")
    .replace("Yes, proceed (y)", "Yes, just this once (y)")
    .replace("don't ask again for commands that start with `echo hello world` (p)", "allow this host in the future (p)")
)
ALLOW = screens.CODEX_APP_TOOL.replace("Run the tool and", "Allow this request and")


def owners(kind: str, quote: str, far: bool) -> str:
    said = QUOTES[quote] + "\n\n" + (STEPS + "\n" if far else "")
    if kind == "plan":
        return screens.CODEX_PLAN.replace("  ## Summary\n", said + "  ## Summary\n")
    if kind == "question":
        return YES_NO.replace("  Choose an option.\n", said + "  Choose an option.\n")
    return RATE.replace("  Switch to a model", said + "  Switch to a model")


STATE = {"plan": AgentState.PLAN_REVIEW, "question": AgentState.NEEDS_ANSWER, "rate limit": AgentState.NEEDS_ANSWER}


class Auto:
    """An adopted Codex session with auto-approve on, its hooks and its auto-approver."""

    def __init__(self, app: FastAPI, tmux: FakeTmux) -> None:
        self.app, self.pane = app, tmux.add_pane("default", "work", "codex")
        self.pane.screen = screens.CODEX_IDLE
        app.state.monitor.tick()
        [record] = app.state.sessions.repo.list()
        assert record.runtime == "codex"
        self.sid = record.id
        app.state.directory.local.update(record.id, UpdateSession(auto_approve=True))
        with app.state.sessions.repo.db.connect() as conn:
            conn.execute("UPDATE sessions SET hook_token_hash = ?", (hashlib.sha256(b"t").hexdigest(),))
        self.approver = AutoApprover(app.state.approvals, app.state.mcp.session_tools.audit)

    def hook(self, name: str, tool: str) -> None:
        self.app.state.sessions.apply_hook(self.sid, "t", HookEvent(hook_event_name=name, tool_name=tool))

    def look(self, screen: str) -> list[tuple[str, str]]:
        self.pane.screen = screen
        self.app.state.monitor.tick()
        asyncio.run(self.approver._try(self.sid))
        return self.pane.sent


@pytest.mark.parametrize("hooked", [False, True], ids=["no hooks", "after another tool"])
@pytest.mark.parametrize("far", [False, True], ids=["near", "far"])
@pytest.mark.parametrize("quote", QUOTES)
@pytest.mark.parametrize("kind", STATE)
def test_nothing_is_pressed_on_what_quotes_a_permission(
    app: FastAPI, tmux: FakeTmux, kind: str, quote: str, far: bool, hooked: bool
) -> None:
    auto, screen = Auto(app, tmux), owners(kind, quote, far)
    if hooked:
        auto.hook("PostToolUse", "Bash")
    assert auto.look(screen) == []
    assert CODEX.classify(screen).state == STATE[kind]


@pytest.mark.parametrize(
    "screen",
    [screens.CODEX_COMMAND, screens.CODEX_EDITS, screens.CODEX_PERMISSIONS, screens.CODEX_APP_TOOL, NETWORK, ALLOW],
    ids=["command", "edits", "permissions", "tool", "network", "request"],
)
@pytest.mark.parametrize(
    "above", ["", "• Approaching rate limits. Implement this plan? Not yet.\n\n"], ids=["", "talk"]
)
def test_a_permission_is_approved_with_the_same_key(app: FastAPI, tmux: FakeTmux, screen: str, above: str) -> None:
    assert Auto(app, tmux).look(above + screen) == [("key", "Enter")]


def test_a_permission_whose_first_choice_is_not_known_waits_for_the_owner(app: FastAPI, tmux: FakeTmux) -> None:
    screen = screens.CODEX_COMMAND.replace("Yes, proceed (y)", "Yes, a choice not seen before")
    assert Auto(app, tmux).look(screen) == []
    found = CODEX.classify(screen)
    assert (found.state, len(found.options)) == (AgentState.NEEDS_ANSWER, 3)
