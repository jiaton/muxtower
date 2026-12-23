"""Codex's dialogs as it draws them (`codex_captures`): each is known at every size, under the owner's message too."""

import pytest
from fastapi import FastAPI

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import codex_captures as captures
from tests.fakes import FakeTmux
from tests.test_codex_quoted_approval import Auto

CODEX = load_runtimes(None)["codex"]
READS = {
    "COMMAND": (AgentState.NEEDS_PERMISSION, "command-approval"),
    "LONG_COMMAND": (AgentState.NEEDS_PERMISSION, "command-approval"),
    "EDIT": (AgentState.NEEDS_PERMISSION, "edit-approval"),
    "MCP": (AgentState.NEEDS_PERMISSION, "mcp-approval"),
    "QUESTION": (AgentState.NEEDS_ANSWER, "question"),
    "PLAN": (AgentState.PLAN_REVIEW, "plan-review"),
    "TRUST": (AgentState.NEEDS_TRUST, "workspace-trust"),
}
DIALOGS = {name: text for name, text in vars(captures).items() if name.isupper()}
SAID = "› Do the made-up thing\n  and tell me when it is done\n\n"
APPROVED = [name for name in DIALOGS if READS[name.rpartition("_")[0]][0] == AgentState.NEEDS_PERMISSION]


def width(name: str) -> int:
    return int(name.rpartition("_")[2].partition("X")[0])


@pytest.mark.parametrize("above", ["", SAID, "• Said something\n\n", "• Said something\n\n" + SAID])
@pytest.mark.parametrize("name", DIALOGS)
def test_a_dialog_is_known_at_every_size(name: str, above: str) -> None:
    found = CODEX.classify(above + DIALOGS[name], width=width(name))
    assert (found.state, found.rule) == READS[name.rpartition("_")[0]]
    assert len(found.options) >= 2


@pytest.mark.parametrize("above", ["", SAID], ids=["", "message"])
@pytest.mark.parametrize("name", DIALOGS)
def test_auto_approve_answers_the_permissions_alone(app: FastAPI, tmux: FakeTmux, name: str, above: str) -> None:
    auto = Auto(app, tmux)
    auto.pane.width = width(name)
    assert auto.look(above + DIALOGS[name]) == ([("key", "Enter")] if name in APPROVED else [])


@pytest.mark.parametrize(
    ("was", "now"),
    [
        ("Run the tool and continue", "Run it"),
        ("enter to submit | esc to cancel", "enter to go"),
        ("1. Allow ", "1. Sure "),
    ],
    ids=["choice", "footer", "label"],
)
def test_a_tool_approval_worded_otherwise_is_the_owners(app: FastAPI, tmux: FakeTmux, was: str, now: str) -> None:
    screen = captures.MCP_100X45.replace(was, now)
    assert screen != captures.MCP_100X45 and Auto(app, tmux).look(screen) == []
    assert CODEX.classify(screen).state == AgentState.NEEDS_ANSWER


@pytest.mark.parametrize("name", DIALOGS)
def test_a_draft_that_quotes_a_dialog_is_still_a_draft(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    quoted = "".join(f"  {line}".rstrip() + "\n" for line in DIALOGS[name].splitlines())
    auto = Auto(app, tmux)
    for end in ("\n  default\n", "\n  made-up-model default · ~/demo\n  ? for shortcuts\n"):
        draft = "› What does this ask?\n" + quoted + end
        assert CODEX.classify(draft, width=width(name)).state == AgentState.IDLE
        assert auto.look(draft) == []
