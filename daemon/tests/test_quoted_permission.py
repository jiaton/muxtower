"""What a dialog quotes is not what it asks: with auto-approve on, nothing is pressed on a plan or a question that holds
a permission's words, or asks "Do you want to …?" itself."""

import asyncio
import hashlib
import textwrap
from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.approval.auto import AutoApprover
from muxtower.hooks.events import HookEvent
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.models import UpdateSession
from tests import dialog_captures as captures
from tests import screens
from tests.fakes import FakePane, FakeTmux, drawn_width
from tests.screen_proof import redrawn, variants

CLAUDE = load_runtimes(None)["claude-code"]
PERMISSION = "Do you want to proceed?\n1. Yes\n2. No"
STEPS = "\n".join(f" - Then step {n}" for n in range(1, 21))


def plan(quoted: str, between: str = "", indent: str = " ") -> str:
    said = "\n".join((indent + line).rstrip() for line in quoted.splitlines())
    return (
        f"● Here is the plan.\n\n{'─' * 80}\n Ready to code?\n\n The tool will ask:\n\n{said}\n\n"
        f"{between}\n How would you like to proceed?\n\n ❯ 1. Yes, and use auto mode\n"
        "   2. Yes, manually approve edits\n   3. No, keep planning\n"
    )


def question(quoted: str, between: str = "") -> str:
    said = "\n".join(f"  {line}" for line in quoted.splitlines())
    return (
        f"● One question.\n\n{'─' * 80}\n  Ask · Pick\n\n  The tool will ask:\n\n{said}\n\n{between}\n  Which one?\n\n"
        "  ❯ 1. Yes, the first\n    2. The second\n\n  ↑/↓ to navigate · enter to select · esc to cancel\n"
    )


CURSOR = PERMISSION.replace("1. Yes", "❯ 1. Yes").replace("2. No", "  2. No\n\nEsc to cancel · Tab to amend")
REPORT = "to report unwanted prompt"


def reported(screen: str, keys: str = "ctrl+x r", esc: bool = True) -> str:
    """With the hint Claude Code 2.1.355 and later draws in some permissions' footer, wrapped as the pane is wide."""
    foot = f"tab to amend · {keys} {REPORT}{' · esc to cancel' if esc else ''}"
    wrapped = textwrap.wrap(foot, drawn_width(screen) - 2, break_on_hyphens=False)
    return screen.replace(" tab to amend · esc to cancel", "\n".join(f" {line}" for line in wrapped))


CURSOR_REPORT = CURSOR.replace("Tab to amend", f"Tab to amend · ctrl+x r {REPORT}")
QUOTING = {
    "plan near, with that hint": plan(CURSOR_REPORT),
    "plan far, with that hint": plan(CURSOR_REPORT, STEPS),
    "question near, with that hint": question(CURSOR_REPORT),
    "question far, with that hint": question(CURSOR_REPORT, STEPS),
    "plan near": plan(PERMISSION),
    "plan far": plan(PERMISSION, STEPS),
    "plan near, with its cursor": plan(CURSOR),
    "plan far, with its cursor": plan(CURSOR, STEPS),
    "plan right above its question": plan(PERMISSION).replace("2. No\n\n\n How", "2. No\n How"),
    "question near": question(PERMISSION),
    "question far": question(PERMISSION, STEPS),
    "question near, with its cursor": question(CURSOR),
    "question far, with its cursor": question(CURSOR, STEPS),
    "question quoting, captured": captures.ASK_QUOTING,
    "plan, captured": captures.PLAN,
    "plan, captured, phone": captures.PLAN_PHONE,
    "plan quoting, captured": captures.PLAN_QUOTING,
    "plan quoting, captured, phone": captures.PLAN_QUOTING_PHONE,
    "plan quoting far, captured": captures.PLAN_QUOTING_FAR,
    "a yes or no question": captures.ASK_YES,
    "a yes or no question, phone": captures.ASK_YES_PHONE,
    "a yes or no question, on its free-text row": captures.ASK_YES.replace("enter to select", "enter to submit"),
    "a yes or no question, before 2.1.357": captures.ASK_YES.replace(
        "↑/↓ to navigate · enter to select · esc to cancel", "Enter to select · ↑/↓ to navigate · Esc to cancel"
    ),
}
WORKING = [HookEvent(hook_event_name="PreToolUse", tool_name="Bash")]


# No sign of its own on the screen: which dialog it is cannot be told, so the owner answers.
FOOT = "↑/↓ to navigate · enter to select · esc to cancel"
UNSIGNED = {
    "only esc left": captures.ASK_YES_PHONE.replace("enter to select · esc", "esc"),
    "a new key wording": captures.ASK_YES.replace(FOOT, "↑/↓ to navigate · ⏎ to select · esc to cancel"),
    "its footer not drawn yet": captures.ASK_YES.replace(FOOT, ""),
    "an option that names the key": captures.ASK_YES.replace(FOOT, "esc to cancel").replace(
        "Publish it now", "Press tab to amend · later"
    ),
    "a permission without its footer": captures.BASH.replace(" tab to amend · esc to cancel", " esc to cancel"),
}


def asked(name: str) -> list[HookEvent]:
    tool = "ExitPlanMode" if name.startswith("plan") else "AskUserQuestion"
    return [HookEvent(hook_event_name="PreToolUse", tool_name=tool)]


def pressed(
    app: FastAPI, tmux: FakeTmux, screen: str, hooks: list[HookEvent], width: int | None = None
) -> tuple[FakePane, AgentState]:
    pane = tmux.add_pane("default", "work", "claude")
    pane.width = width
    pane.screen = screens.IDLE
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    app.state.directory.local.update(record.id, UpdateSession(auto_approve=True))
    with app.state.sessions.repo.db.connect() as conn:
        token = hashlib.sha256(b"t").hexdigest()
        conn.execute("UPDATE sessions SET hook_token_hash = ? WHERE id = ?", (token, record.id))
    for event in hooks:
        app.state.sessions.apply_hook(record.id, "t", event)
    pane.screen = screen
    app.state.monitor.tick()
    auto = AutoApprover(app.state.approvals, app.state.mcp.session_tools.audit)
    asyncio.run(auto._try(record.id))
    return pane, app.state.sessions.get(record.id).state


@pytest.fixture(autouse=True)
def no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("muxtower.approval.auto.RETRY_SECONDS", 0.01)
    monkeypatch.setattr("muxtower.approval.auto.RETRY_FOR_SECONDS", 0.02)


@pytest.mark.parametrize("name", QUOTING)
@pytest.mark.parametrize("hooked", ["no hooks", "its own hook", "then a tool's"])
def test_nothing_is_pressed_on_a_plan_or_a_question(app: FastAPI, tmux: FakeTmux, name: str, hooked: str) -> None:
    hooks = {"no hooks": [], "its own hook": asked(name), "then a tool's": asked(name) + WORKING}[hooked]
    pane, state = pressed(app, tmux, QUOTING[name], hooks)
    assert pane.sent == [] and state != AgentState.NEEDS_PERMISSION


@pytest.mark.parametrize("name", UNSIGNED)
def test_nothing_is_pressed_without_a_permission_s_own_sign(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    pane, state = pressed(app, tmux, UNSIGNED[name], [])
    assert pane.sent == [] and state == AgentState.NEEDS_ANSWER


@pytest.mark.parametrize(
    "name",
    [f"{tool}{width}" for tool in ("BASH", "WRITE", "EDIT", "FETCH", "SEARCH", "MCP") for width in ("", "_PHONE")],
)
def test_a_permission_is_still_approved(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    """The same way of asking presses a key where it should, so the tests above would see one."""
    pane, _ = pressed(app, tmux, vars(captures)[name], [])
    assert pane.sent == [("key", "Enter")]


LONG = (
    """S=/tmp/made-up; grep -rnE "\\[one\\] '(two|three)'" $S/notes/*.txt | awk -F'[][]' '{print $2 "\\]" $3}'; """
    """for f in "$S"/one*.json; do awk '{ if ($1 ~ /^[0-9]+\\]/) print "1. " $0; else print "   2. " $2 }' $f; done; """
    """sed -E 's/^\\[([a-z]+)\\]/"\\1"/; s/\\]$//' $S/two.json | head -5; echo "Do you want to proceed?" """
)


def long_command(width: int) -> str:
    remove = "git worktree remove --force /tmp/made-up/tree && rm -f $S/[con].json"
    rows = textwrap.wrap(LONG, width - 6) + textwrap.wrap(remove, width - 6)
    return (
        f"● Tidying up.\n\n{'─' * width}\n Bash command\n\n"
        + "".join(f"   {row}\n" for row in rows)
        + "   Remove the made-up tree\n\n Do you want to proceed?\n ❯ 1. Yes\n"
        "   2. Yes, and don't ask for: git worktree *\n   3. No\n\n tab to amend · esc to cancel\n"
    )


@pytest.mark.parametrize("esc", [True, False], ids=["esc", "no esc"])
@pytest.mark.parametrize("keys", ["r", "ctrl+r", "shift+r", "ctrl+shift+r", "ctrl+x r", "ctrl+x ctrl+r", "⌃X R"])
@pytest.mark.parametrize("name", ["BASH", "BASH_PHONE", "BASH_TALL", "BASH_TALL_PHONE", "long command", "long, narrow"])
def test_a_permission_that_offers_to_report_it_keeps_its_choices(
    app: FastAPI, tmux: FakeTmux, name: str, keys: str, esc: bool
) -> None:
    plain = long_command(115 if name == "long command" else 45) if name.startswith("long") else vars(captures)[name]
    screen = reported(plain, keys, esc)
    width = drawn_width(plain)
    found, was = CLAUDE.classify(screen, width=width), CLAUDE.classify(plain, width=width)
    assert REPORT.split()[-1] in screen and found.options == was.options and len(found.options) >= 3
    assert (found.state, found.rule, found.detail) == (was.state, was.rule, was.detail)
    pane, state = pressed(app, tmux, screen, [HookEvent(hook_event_name="PermissionRequest", tool_name="Bash")])
    assert state == AgentState.NEEDS_PERMISSION and pane.sent == [("key", "Enter")]


@pytest.mark.parametrize("line", ["Then say yes.", f"Press ctrl+x r {REPORT}", f"ctrl+x r {REPORT} · then go on"])
def test_other_words_under_the_choices_still_make_them_a_quote(app: FastAPI, tmux: FakeTmux, line: str) -> None:
    screen = captures.BASH.replace(" tab to amend", f" {line}\n\n tab to amend")
    fresh = load_runtimes(None)["claude-code"]  # it logs a line once
    assert fresh.classify(screen, width=drawn_width(screen)).options == []
    assert pressed(app, tmux, screen, [])[0].sent == []


@pytest.mark.parametrize("first", ["No", "Maybe later", "Let me think: Yes"])
def test_with_that_hint_only_its_own_yes_is_pressed(app: FastAPI, tmux: FakeTmux, first: str) -> None:
    screen = reported(captures.BASH.replace(" ❯ 1. Yes\n", f" ❯ 1. {first}\n"))
    assert screen != reported(captures.BASH) and ("key", "Enter") not in pressed(app, tmux, screen, [])[0].sent


@pytest.mark.parametrize("esc", [True, False], ids=["esc", "no esc"])
@pytest.mark.parametrize("indent", ["", "  "])
def test_a_permission_quoted_with_that_hint_above_the_box_gives_no_choices(
    app: FastAPI, tmux: FakeTmux, indent: str, esc: bool
) -> None:
    quoted = reported(captures.BASH, esc=esc)
    quoted = "".join(f"{indent}{line}".rstrip() + "\n" for line in quoted[quoted.index("─" * 99) :].splitlines())
    rule = "─" * drawn_width(captures.BASH)
    screen = f"● It asks like this:\n\n{quoted}\n● Say yes to that one.\n\n{rule}\n❯ \n{rule}\n  ? for shortcuts\n"
    found = CLAUDE.classify(screen, width=len(rule))
    assert found.options == [] and found.state == AgentState.IDLE
    assert pressed(app, tmux, screen, [])[0].sent == []


FOOTER = " tab to amend · esc to cancel"
NEW_HINTS = {
    "one key": " tab to amend · f2 to see more · esc to cancel",
    "two keys": " tab to amend · ctrl+x q to do a new thing · esc to cancel",
    "ctrl and shift": " tab to amend · ctrl+shift+k to undo that · esc to cancel",
    "a symbol": " tab to amend · ⌥ m to try it · esc to cancel",
    "two of them": " tab to amend · ctrl+x q to do a new thing · f2 to see more · esc to cancel",
    "first": " ctrl+x q to do a new thing · tab to amend · esc to cancel",
    "last": " esc to cancel · tab to amend · ctrl+x q to do a new thing",
    "no esc": " tab to amend · ctrl+x q to do a new thing",
}


@pytest.mark.parametrize("foot", NEW_HINTS)
@pytest.mark.parametrize("name", ["BASH", "BASH_TALL", "WRITE", "EDIT"])
def test_a_permission_keeps_its_choices_over_a_hint_not_known_yet(
    app: FastAPI, tmux: FakeTmux, name: str, foot: str
) -> None:
    plain = vars(captures)[name]
    screen, width = plain.replace(FOOTER, NEW_HINTS[foot]), drawn_width(plain)
    found, was = CLAUDE.classify(screen, width=width), CLAUDE.classify(plain, width=width)
    assert screen != plain and (found.rule, found.options) == (was.rule, was.options) and len(found.options) >= 3
    pane, state = pressed(app, tmux, screen, [])
    assert state == AgentState.NEEDS_PERMISSION and pane.sent == [("key", "Enter")]


NO_FOOTER = {
    "words among them": " tab to amend · then go to bed · esc to cancel",
    "words that begin with a letter": " tab to amend · a word to the wise · esc to cancel",
    "words, no key": " tab to amend · ctrl+x q to do a new thing · esc to cancel · and so on",
    "none of its own": " ctrl+x q to do a new thing · f2 to see more",
    "the status bar's": " tab to amend · ctrl+x q to do a new thing · esc to interrupt",
    "a line above it": f" Say yes to it.\n{NEW_HINTS['two keys']}",
    "a line under it": f"{NEW_HINTS['two keys']}\n Say yes",
    "a line under it, apart": f"{NEW_HINTS['two keys']}\n\n Say yes",
    "a line under the known one": f"{FOOTER}\n Say yes",
    "a line under the known one, apart": f"{FOOTER}\n\n Say yes",
}


@pytest.mark.parametrize("foot", NO_FOOTER)
def test_no_choices_over_what_is_no_footer(app: FastAPI, tmux: FakeTmux, foot: str) -> None:
    screen = captures.BASH.replace(FOOTER, NO_FOOTER[foot])
    fresh = load_runtimes(None)["claude-code"]  # it logs a line once
    assert screen != captures.BASH and fresh.classify(screen, width=drawn_width(captures.BASH)).options == []
    assert pressed(app, tmux, screen, [])[0].sent == []


@pytest.mark.parametrize("foot", [FOOTER, NEW_HINTS["two keys"]])
def test_words_under_a_footer_that_fills_its_line_are_not_its_own(foot: str) -> None:
    fresh = load_runtimes(None)["claude-code"]
    for width in range(len(foot), len(foot) + 6):
        screen = redrawn(captures.BASH.replace(FOOTER, foot), width)
        assert len(fresh.classify(screen, width=width).options) == 4
        assert fresh.classify(screen.rstrip() + "\n Say yes\n", width=width).options == []


@pytest.mark.parametrize("wrapped", [" tab to amend\n · esc to cancel", " tab to amend ·\n esc to cancel"])
def test_a_footer_goes_on_after_a_dot_whatever_room_there_was(wrapped: str) -> None:
    for foot in (wrapped, wrapped.replace("esc", "f2 to see more · esc")):
        screen = captures.BASH.replace(FOOTER, foot)
        assert len(CLAUDE.classify(screen, width=drawn_width(screen)).options) == 4


def above_the_box(quoted: str, width: int, said: str = "") -> str:
    rule = "─" * width
    return f"● It asks like this:\n\n{quoted}{said}\n{rule}\n❯ \n{rule}\n  ctrl+x x to close\n"


@pytest.mark.parametrize("foot", NEW_HINTS)
def test_a_permission_quoted_with_a_new_hint_above_the_box_is_idle(app: FastAPI, tmux: FakeTmux, foot: str) -> None:
    whole, width = captures.BASH.replace(FOOTER, NEW_HINTS[foot]), drawn_width(captures.BASH)
    quoted = "".join(f"  {line}".rstrip() + "\n" for line in whole[whole.index("─" * 99) :].splitlines())
    for said in ("\n● Say yes to that one.\n", ""):
        screen = above_the_box(quoted, width, said)
        found = CLAUDE.classify(screen, width=width)
        assert (found.state, found.options) == (AgentState.IDLE, [])
    assert pressed(app, tmux, screen, [])[0].sent == []


def framed(kind: str, height: int) -> str:
    """A dialog from the line it opens with, `height` lines high."""
    asks = {
        "permission": [" Do you want to proceed?", " ❯ 1. Yes", "   2. No", "", " Esc to cancel · Tab to amend"],
        "new hint": [" Do you want to proceed?", " ❯ 1. Yes", "   2. No", "", NEW_HINTS["one key"]],
        "plan": [" Would you like to proceed?", "", " ❯ 1. Yes, and use auto mode", "   2. No, keep planning"],
        "question": ["Which one?", "", "❯ 1. The first", "  2. The second", "", OWN_KEYS],
        "trust": [
            " Quick safety check: is this yours?",
            "",
            " ❯ 1. Yes, I trust this folder",
            "   2. No, exit",
            "",
            CONFIRM,
        ],
        "server": [" New MCP server found here", "", " ❯ 1. Use it", "   2. Go on without it", "", CONFIRM],
    }[kind]
    body = [f"  word {n}" for n in range(height - len(asks) - 2)]
    return "\n".join(["─" * 100, *body, "", *asks]) + "\n"


OWN_KEYS = "Enter to select · ↑/↓ to navigate · Esc to cancel"
CONFIRM = " Enter to confirm · Esc to cancel"


@pytest.mark.parametrize("kind", ["permission", "new hint", "plan", "question", "trust", "server"])
@pytest.mark.parametrize("height", [12, 24, 28, 60])
def test_a_dialog_copied_whole_above_the_box_offers_nothing(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, height: int, kind: str
) -> None:
    """Line for line what a dialog framed there would be: it is told, and no key answers it."""
    dialog = framed(kind, height)
    assert len(dialog.splitlines()) == height
    live = CLAUDE.classify(dialog, width=100)  # with no box: the dialog itself
    assert len(live.options) == 2 and not CLAUDE.cannot_name(live.rule)
    screen = above_the_box(dialog, 100)
    found = CLAUDE.classify(screen, width=100)
    assert found.state == AgentState.NEEDS_ANSWER and CLAUDE.cannot_name(found.rule)
    assert found.options == [] and found.cut and CLAUDE.parse_menu(screen) is None
    hook = [HookEvent(hook_event_name="PermissionRequest", tool_name="Bash")]
    pane, _ = pressed(app, tmux, screen, hook)
    [record] = app.state.sessions.repo.list()
    assert client.post(f"/v1/sessions/{record.id}/approve", json={"option": "1"}, headers=auth).status_code == 409
    assert pane.sent == []


@pytest.mark.parametrize("foot", NEW_HINTS)
def test_a_captured_permission_copied_whole_above_the_box_offers_nothing(foot: str) -> None:
    whole, width = captures.BASH.replace(FOOTER, NEW_HINTS[foot]), drawn_width(captures.BASH)
    found = CLAUDE.classify(above_the_box(whole[whole.index("─" * 99) :], width), width=width)
    assert found.state == AgentState.NEEDS_ANSWER and CLAUDE.cannot_name(found.rule)
    assert found.options == [] and found.cut


@pytest.mark.parametrize("quoting", [plan, question])
@pytest.mark.parametrize("foot", NEW_HINTS)
def test_a_dialog_that_quotes_a_permission_with_a_new_hint_is_still_the_owners(
    app: FastAPI, tmux: FakeTmux, quoting: Callable[..., str], foot: str
) -> None:
    screen = quoting(CURSOR.replace("Esc to cancel · Tab to amend", NEW_HINTS[foot].strip()))
    pane, state = pressed(app, tmux, screen, [])
    assert pane.sent == [] and state != AgentState.NEEDS_PERMISSION


def test_a_new_hint_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    fresh = load_runtimes(None)["claude-code"]
    foot = " tab to amend · ctrl+x q to do a new thing · f2 to open Report7 · esc to cancel"
    screen = captures.BASH.replace(FOOTER, foot)
    for _ in range(2):
        assert len(fresh.classify(screen, width=drawn_width(screen)).options) == 4
    said = [r.getMessage() for r in caplog.records if "hint" in r.getMessage()]
    assert [s.partition("footer: ")[2] for s in said] == ["ctrl+x q to do a new thing", "f2 to open …"]


@pytest.mark.parametrize("name", QUOTING)
def test_it_is_told_by_its_own_words(name: str) -> None:
    screen = QUOTING[name]
    found = CLAUDE.classify(screen, width=drawn_width(screen))
    want = (AgentState.PLAN_REVIEW, "plan-review") if name.startswith("plan") else (AgentState.NEEDS_ANSWER, "question")
    assert (found.state, found.rule) == want and len(found.options) in (2, 3)


def test_a_new_line_under_a_permission_s_choices_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    screen = captures.BASH.replace(" tab to amend", " Saved in /home/user/demo/notes.md now\n\n tab to amend")
    for _ in range(2):
        assert CLAUDE.classify(screen, width=drawn_width(screen)).options == []
    [said] = [r.getMessage() for r in caplog.records if "under them" in r.getMessage()]
    assert "tool-permission-generic" in said and "Saved in … now" in said and "home" not in said


@pytest.mark.parametrize("name", ["BASH", "BASH_PHONE", "WRITE", "EDIT", "MCP", "PLAN"])
@pytest.mark.parametrize(
    "under", ["\n a hint not seen before", "\n\n a hint not seen before", "\n a hint not seen before\n and one more"]
)
def test_a_line_under_a_footer_that_takes_the_choices_away_is_logged(
    caplog: pytest.LogCaptureFixture, name: str, under: str
) -> None:
    """Right under it, apart from it or with more under itself: never silent."""
    fresh = load_runtimes(None)["claude-code"]
    screen = vars(captures)[name].rstrip()
    assert fresh.classify(screen).options and not caplog.records
    offered = fresh.classify(f"{screen}{under}\n").options
    said = [r.getMessage() for r in caplog.records if "under them: a hint not seen before" in r.getMessage()]
    assert len(said) == (0 if offered else 1)
    assert name == "PLAN" or not offered


def test_a_dialog_quoting_the_teach_dialog_is_not_that_one() -> None:
    quoted = "".join(f"   {line}\n" for line in screens.DIALOG_TEACH_AUTO_MODE.splitlines())
    ends = " Go on?\n\n ❯ 1. Yes\n   2. No\n\n Enter to confirm · Esc to cancel\n"
    found = CLAUDE.classify(f"● Working\n\n{'─' * 120}\n A made-up title\n\n{quoted}\n\n{ends}", width=120)
    assert found.rule == "dialog-footer" and not found.deliver_after


# A question in a pane of 13 rows, all but its footer drawn; an arrow is where a choice's indent was.
ASK_BEING_DRAWN = f"""\
● Working

{"─" * 60}
  Ask · Snack

  Do you want to add the snack to the menu?
  ❯ 1. Yes
  ↓ 2. No
  +2 more options
"""


@pytest.mark.parametrize(
    "screen",
    [ASK_BEING_DRAWN, screens.ASK_ONE_SHORT, screens.ASK_ONE_SHORT_ON_ROW],
    ids=["asks as a permission does", "first choice", "last choice"],
)
def test_a_question_that_scrolls_is_one_before_its_footer_is_drawn(screen: str) -> None:
    drawn = screen.rstrip().split("\n")
    if "esc to cancel" in drawn[-1]:
        drawn.pop()
    for lines in (drawn, drawn[:-1]):  # without its "+2 more options" too
        found = CLAUDE.classify("\n".join(lines) + "\n", width=60)
        assert found.state == AgentState.NEEDS_ANSWER, lines[-1]


DIALOGS = [name for name in vars(captures) if name.isupper() and not name.startswith("REPLY")]


@pytest.mark.parametrize("name", DIALOGS)
def test_a_dialog_never_reads_as_an_agent_with_nothing_to_ask(name: str) -> None:
    """In no size, nor with a line under its choices no rule knows, nor before its last line is drawn: what waits for
    idle would be typed into it."""
    screen = vars(captures)[name]
    ends = screen.rstrip().rpartition("\n")
    for text in (screen, f"{ends[0]}\n a hint not seen before\n{ends[2]}\n", ends[0].rstrip() + "\n"):
        for how, shown, width in variants(CLAUDE, text):
            # Not `classify`: the proof keeps what it reads, and makes these copies of each sample itself.
            lines = CLAUDE._plain_box(shown.rstrip().splitlines())
            assert CLAUDE._classified(shown, lines, None, width).state in APPROVABLE_STATES, how
