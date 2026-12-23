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
ASKED = "   Would you like to proceed?\n"
QUOTED_SHORT = "   Do you want to proceed?\n   ❯ 1. Yes\n     2. No\n"
FAR = "   A step of the plan\n" * 30


def tail(screen: str, rows: int = 13) -> str:
    """What a pane of so few rows shows of it."""
    return "\n".join(screen.rstrip("\n").split("\n")[-rows:]) + "\n"


PLANS = {
    "older, quotes a permission near": f"{RULE}\n Here is the plan: the dialog says\n{QUOTED}\n{PLAN_CHOICES}",
    "older, quotes one far above": f"{RULE}\n The dialog says\n{QUOTED}" + " A step of the plan\n" * 30 + PLAN_CHOICES,
}
for columns, plan in (("100", screens.PLAN_READY_WIDE), ("45", screens.PLAN_READY_NARROW)):
    near = plan.replace(ASKED, QUOTED_SHORT + ASKED)
    PLANS |= {
        f"{columns} columns": plan,
        f"{columns} columns, short pane": tail(plan),
        f"{columns} columns, quotes a permission near": near,
        f"{columns} columns, quotes a permission near, short pane": tail(near),
        f"{columns} columns, quotes one far above": plan.replace(ASKED, QUOTED_SHORT + FAR + ASKED),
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


@pytest.mark.parametrize("hooks", ["none", "before it is drawn", "after it is drawn"])
@pytest.mark.parametrize("name", PLANS)
def test_a_plan_is_the_owners_to_review(app: FastAPI, tmux: FakeTmux, name: str, hooks: str) -> None:
    auto = Auto(app, tmux)
    if hooks == "after it is drawn":
        auto.look(PLANS[name])
    if hooks != "none":
        auto.hook("PostToolUse", "Read")
    state, pane = auto.look(PLANS[name])
    assert pane.sent == []
    assert state == (AgentState.BUSY if hooks == "after it is drawn" else AgentState.PLAN_REVIEW)
    found = app.state.sessions.runtimes["claude-code"].classify(PLANS[name])
    assert (found.state, found.rule) == (AgentState.PLAN_REVIEW, "plan-review")
    assert [o.key for o in found.options] == ["1", "2", "3"]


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


@pytest.mark.parametrize("quoted", ["", QUOTED_SHORT], ids=["plain", "quotes a permission"])
def test_a_plan_whose_question_is_far_from_the_bottom_is_not_approved(
    app: FastAPI, tmux: FakeTmux, quoted: str
) -> None:
    """Choices that wrap more push it past what the plan's rule reads: then it is a dialog, still the owner's."""
    long = screens.PLAN_READY_NARROW.replace(ASKED, quoted + ASKED).replace(
        "edits\n", "edits\n        one by one, each with\n        its own made-up reason\n        to read first\n"
    )
    state, pane = Auto(app, tmux).look(long)
    assert (state, pane.sent) == (AgentState.NEEDS_ANSWER, [])


@pytest.mark.parametrize("hook", [False, True], ids=["no hook", "its hook"])
@pytest.mark.parametrize(
    "screen", [screens.PLAN, screens.PLAN_READY_WIDE, screens.PLAN_READY_NARROW], ids=["older", "100", "45"]
)
def test_approve_on_a_plan_picks_its_first_yes(app: FastAPI, tmux: FakeTmux, screen: str, hook: bool) -> None:
    auto = Auto(app, tmux)
    if hook:
        auto.hook("PermissionRequest", "ExitPlanMode")
    assert auto.look(screen)[1].sent == []
    assert app.state.approvals.approve(auto.sid, None).option == "1"
    assert auto.pane.sent == [("key", "Enter")]


def test_a_permission_whose_command_asks_as_a_plan_does_waits_for_the_owner(app: FastAPI, tmux: FakeTmux) -> None:
    """The price of never approving a plan: only where its own rejection choice does not tell the permission."""
    asks = 'echo "Would you like to proceed?"'
    generic = GENERIC.replace("Edit file\n", f"Bash command\n\n   {asks}\n")
    auto = Auto(app, tmux)
    state, pane = auto.look(generic)
    assert (state, pane.sent) == (AgentState.PLAN_REVIEW, [])
    assert auto.look(screens.PERMISSION.replace("rm -rf build/", asks))[1].sent == [("key", "Down"), ("key", "Enter")]
