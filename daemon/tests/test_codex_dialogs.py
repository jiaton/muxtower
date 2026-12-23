"""Codex's dialogs as it draws them (`codex_captures`): each is known at every size, under the owner's message too, and
a message sent then waits instead of answering it."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import codex_captures as captures
from tests.fakes import FakeTmux
from tests.test_codex_quoted_approval import Auto
from tests.test_held_persisted import _client
from tests.test_task_box import team
from tests.test_teams import _tool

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
IDLE = "› \x1b[2mAsk Codex to do anything\x1b[0m\n\n  gpt-5.5 default · ~/projects/web\n"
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
def test_a_message_sent_at_a_dialog_is_not_typed(app: FastAPI, tmux: FakeTmux, name: str, above: str) -> None:
    client, auth = _client(app)
    pane = tmux.add_pane("default", "work", "codex")
    pane.screen, pane.width = above + DIALOGS[name], width(name)
    app.state.monitor.tick()
    [session] = client.get("/v1/sessions", headers=auth).json()
    url = f"/v1/sessions/{session['id']}"
    assert client.post(f"{url}/input", headers=auth, json={"text": "Hi", "enter": True}).status_code == 202
    for _ in range(3):
        app.state.monitor.tick()
        app.state.directory.deliver_held()
    assert pane.sent == []
    [held] = client.get(url, headers=auth).json()["held_inputs"]
    pane.screen = pane.ansi = IDLE
    for _ in range(3):
        app.state.monitor.tick()
        app.state.directory.deliver_held()
    if name in APPROVED:  # goes in by itself, as after a permission of Claude Code's
        assert pane.sent == [("text", "Hi"), ("key", "Enter")]
    else:  # after a question, a plan or trust it stays the owner's
        assert pane.sent == [] and held["delivery"] == "owner"


@pytest.mark.parametrize("name", DIALOGS)
def test_a_teammates_task_waits_through_a_dialog(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path, name: str
) -> None:
    token, _, _ = team(app, client, tmux, tmp_path)
    pane = tmux.add_pane("default", "work", "codex")
    pane.screen, pane.width = SAID + DIALOGS[name], width(name)
    app.state.monitor.tick()
    [worker] = [s for s in app.state.directory.list() if s.runtime == "codex"]
    _tool(client, token, "send_task", to=worker.id, text="Made-up work")
    for _ in range(3):
        app.state.monitor.tick()
        app.state.team_tasks.deliver()
    assert pane.sent == []
    pane.screen = pane.ansi = IDLE
    for _ in range(3):
        app.state.monitor.tick()
        app.state.team_tasks.deliver()
    assert [text.split("] ", 1)[1] for kind, text in pane.sent if kind != "key"] == ["Made-up work"]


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
