"""Auto-approve answers permissions, never the agent's own question or plan, however much it reads like one."""

import asyncio
import hashlib

import pytest
from fastapi import FastAPI

from muxtower.approval.auto import AutoApprover
from muxtower.hooks.events import HookEvent
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import UpdateSession
from tests import screens
from tests.fakes import FakePane, FakeTmux

RULE = "─" * 70
QUOTED = "  Do you want to proceed?\n  ❯ 1. Yes\n    2. No, and tell Claude what to do differently (esc)\n"
CHOICES = "  ❯ 1. Yes, publish it\n       To the made-up registry\n    2. No, not yet\n    3. Type something else\n"
OLD = "Enter to select · ↑/↓ to navigate · Esc to cancel"


def question(footer: str, title: str = "  Ask · Release", quoted: str = "", choices: str = CHOICES) -> str:
    asked = f"{quoted}\n  Do you want to publish it?\n{choices}"
    return f"● The build is done.\n\n{RULE}\n{title}\n\n{asked}\n  {footer}\n"


# Told by the `question` rules: their footer or their tabs.
BY_ITS_FOOTER = {
    "one question": question(OLD, " ☐ Release"),
    "several": question("Tab/Arrow keys to move · Esc to cancel", "←  ☐ Release  ☐ Notes  ✔ Submit  →"),
    "no frame": f"Do you want to publish it?\n❯ 1. Yes, publish it\n  2. No\n{OLD}\n",
    "quotes a permission near": question(OLD, " ☐ Release", QUOTED),
    "quotes a permission far above": question(OLD, " ☐ Release", QUOTED + "  More of the question\n" * 30),
}
# As 2.1.353 and later draw it: the hints in another order, fewer in a narrow pane, others on the free-text row.
AS_DRAWN_NOW = {
    "captured, 45 columns": screens.ASK_LIKE_PERMISSION_NARROW,
    "captured, 100 columns": screens.ASK_LIKE_PERMISSION_WIDE,
    "one question, now": question("↑/↓ to navigate · enter to select · esc to cancel"),
    "several, now": question(
        "↑/↓ to navigate · ←/→ to switch · enter to select · esc to cancel", "  Ask  Release   Notes   Submit"
    ),
    "narrow": question("enter to select · esc to cancel"),
    "status bar under it": question("enter to select · esc to cancel") + "  ⏵⏵ auto mode on · 1 shell · ↓ to manage\n",
    "typing an answer": question(
        "enter to submit · ctrl+g to edit in nano · esc to cancel",
        choices=CHOICES.replace("❯ 1.", "  1.").replace("  3. Type something else", "❯ 3. after the review"),
    ),
    "quotes a permission near, now": question("enter to select · esc to cancel", quoted=QUOTED),
}
QUESTIONS = BY_ITS_FOOTER | AS_DRAWN_NOW

PLAN_CHOICES = screens.PLAN.split("\n", 1)[1]
PLANS = {
    "quotes a permission near": f"{RULE}\n Here is the plan: the dialog says\n{QUOTED}\n{PLAN_CHOICES}",
    "quotes a permission far above": f"{RULE}\n The dialog says\n{QUOTED}"
    + " A step of the plan\n" * 30
    + PLAN_CHOICES,
}

GENERIC = f"""\
● Update(notes.md)
{RULE}
 Edit file

 Do you want to make this edit to notes.md?
 ❯ 1. Yes
   2. Yes, allow all edits during this session (shift+tab)
   3. No

 Esc to cancel · Tab to amend
"""


class Auto:
    """One adopted session with auto-approve on, its hooks and its auto-approver."""

    def __init__(self, app: FastAPI, tmux: FakeTmux) -> None:
        self.app, self.pane = app, tmux.add_pane("default", "work", "claude")
        self.pane.screen = screens.IDLE_BOX
        app.state.monitor.tick()
        [record] = app.state.sessions.repo.list()
        self.sid = record.id
        app.state.directory.local.update(record.id, UpdateSession(auto_approve=True))
        with app.state.sessions.repo.db.connect() as conn:
            conn.execute("UPDATE sessions SET hook_token_hash = ?", (hashlib.sha256(b"t").hexdigest(),))
        self.approver = AutoApprover(app.state.approvals, app.state.mcp.session_tools.audit)

    def hook(self, name: str, tool: str) -> None:
        self.app.state.sessions.apply_hook(self.sid, "t", HookEvent(hook_event_name=name, tool_name=tool))

    def look(self, screen: str) -> tuple[AgentState, FakePane]:
        self.pane.screen = screen
        self.app.state.monitor.tick()
        asyncio.run(self.approver._try(self.sid))
        record = self.app.state.sessions.repo.get(self.sid)
        return self.app.state.sessions.effective(record).state, self.pane


@pytest.mark.parametrize("hooks", ["none", "before it is drawn", "after it is drawn"])
@pytest.mark.parametrize("name", QUESTIONS)
def test_a_question_is_never_answered_for_the_owner(app: FastAPI, tmux: FakeTmux, name: str, hooks: str) -> None:
    """`hooks`: its own, and then the one of a tool that ran beside it, which says it works."""
    auto = Auto(app, tmux)
    if hooks != "none":
        auto.hook("PreToolUse", "AskUserQuestion")
        if hooks == "after it is drawn":
            auto.look(QUESTIONS[name])
        auto.hook("PostToolUse", "Read")
    state, pane = auto.look(QUESTIONS[name])
    assert pane.sent == []
    found = app.state.sessions.runtimes["claude-code"].classify(QUESTIONS[name])
    assert found.state == AgentState.NEEDS_ANSWER and len(found.options) >= 2  # the owner's to pick from
    assert state == (AgentState.BUSY if hooks == "after it is drawn" else AgentState.NEEDS_ANSWER)


@pytest.mark.parametrize("name", PLANS)
def test_a_plan_that_quotes_a_permission_is_the_owners(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    state, pane = Auto(app, tmux).look(PLANS[name])
    assert (state, pane.sent) == (AgentState.PLAN_REVIEW, [])


@pytest.mark.parametrize(
    ("screen", "sent"),
    [
        (screens.PERMISSION, [("key", "Down"), ("key", "Enter")]),
        (GENERIC, [("key", "Down"), ("key", "Enter")]),
        ("Do you want to sign in?\n ❯ 1. Yes\n   2. No\n", [("key", "Enter")]),
    ],
    ids=["its own rejection choice", "an edit", "yes or no"],
)
def test_a_permission_is_still_approved(app: FastAPI, tmux: FakeTmux, screen: str, sent: list[tuple[str, str]]) -> None:
    assert Auto(app, tmux).look(screen)[1].sent == sent
