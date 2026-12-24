"""A draft too long for Claude Code's input box scrolls inside it: "↑ 40 more" in the rule over it, and no "❯" there.
It is a box that holds text, whatever the draft quotes: nothing is answered in it, and nothing typed."""

import asyncio

import pytest
from fastapi import FastAPI

from muxtower.approval.auto import AutoApprover
from muxtower.errors import Conflict
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.runtimes.spec import BoxState, load_runtimes
from muxtower.sessions.models import UpdateSession
from tests import dialog_captures, screens, scrolled_captures
from tests.fakes import FakeTmux, drawn_width

CLAUDE = load_runtimes(None)["claude-code"]
SCROLLED = {k: v for k, v in vars(scrolled_captures).items() if k.isupper()}
DIALOGS = {
    k: v
    for k, v in vars(dialog_captures).items()
    if k.isupper() and isinstance(v, str) and CLAUDE.classify(v, width=drawn_width(v)).state in APPROVABLE_STATES
}
# Under the box: nothing, its status bar, or a hint of keys, which looks like a dialog's footer.
BARS = [
    "",
    "\n  ⏵⏵ auto mode on (shift+tab to cycle)",
    "\n  ctrl+g to edit in Vim",
    "\n  Esc to clear again",
    "\n  Enter to send · Esc to clear",
    "\n  Esc to cancel",
    "\n  Enter to confirm · Esc to cancel",
]


def quoted(dialog: str, bar: str) -> str:
    """`dialog` at the end of a draft of which 40 lines are above what the box shows."""
    width = drawn_width(dialog) + 2
    lines = "\n".join(f"  {line}" if line else line for line in dialog.rstrip().splitlines())
    return f"● Done.\n\n─── ↑ 40 more {'─' * (width - 14)}\n{lines}\n{'─' * width}{bar}\n"


@pytest.mark.parametrize("name", SCROLLED)
def test_a_scrolled_draft_is_a_box_that_holds_text(name: str) -> None:
    screen = SCROLLED[name]
    found = CLAUDE.classify(screen, width=drawn_width(screen))
    assert (found.state, found.options, found.box_shown) == (AgentState.IDLE, [], True)
    assert CLAUDE.box_at(screen.rstrip().splitlines()) == 2
    assert CLAUDE.parse_menu(screen) is None
    holds = BoxState.SHELL if name.startswith("SHELL") else BoxState.TAKEN
    assert CLAUDE.box_state((screen, None)) == CLAUDE.box_state((screen, None), message=False) == holds
    assert not CLAUDE.composer_empty(screen)


@pytest.mark.parametrize("name", SCROLLED)
def test_what_shows_of_a_scrolled_draft_is_not_taken_for_all_of_it(name: str) -> None:
    assert CLAUDE.typed_in(SCROLLED[name]) is None and CLAUDE.typed_text(SCROLLED[name]) is None


@pytest.mark.parametrize("bar", BARS, ids=[bar.strip() or "nothing" for bar in BARS])
@pytest.mark.parametrize("name", DIALOGS)
def test_a_dialog_quoted_in_a_scrolled_draft_is_none(name: str, bar: str) -> None:
    screen = quoted(DIALOGS[name], bar)
    for text in (screen, screen[: screen.rindex("\n─")]):  # and with its lower edge not drawn yet
        found = CLAUDE.classify(text, width=drawn_width(screen))
        assert found.state not in APPROVABLE_STATES and not found.options
    assert CLAUDE.classify(screen, width=drawn_width(screen)).box_shown
    assert CLAUDE.box_state((screen, None)) == BoxState.TAKEN


@pytest.mark.parametrize("name", SCROLLED)
def test_a_hint_of_keys_under_a_scrolled_box_makes_it_no_dialog(name: str) -> None:
    """Also with its lower rule scrolled ("↓ 12 more"), and in shell mode."""
    box = SCROLLED[name].rstrip()
    box = box if box.rsplit("\n", 1)[-1].startswith("─") else box.rsplit("\n", 1)[0]
    for bar in BARS:
        found = CLAUDE.classify(box + bar + "\n", width=drawn_width(box))
        assert (found.state, found.options, found.box_shown) == (AgentState.IDLE, [], True), bar


@pytest.mark.parametrize("count", ["7", "40", "1204", "1,204", "1.2k", "12k"])
def test_the_count_in_a_scrolled_box_s_rule_is_any_number(count: str) -> None:
    width = drawn_width(dialog_captures.BASH) + 2
    for drawn in (
        quoted(dialog_captures.BASH, "").replace("↑ 40 more", f"↑ {count} more"),
        f"● Done.\n\n{'─' * width}\n❯ see this:\n  more words\n─── ↓ {count} more {'─' * 40}\n",
    ):
        found = CLAUDE.classify(drawn, width=width)
        assert (found.state, found.box_shown) == (AgentState.IDLE, True)


def test_auto_approve_presses_nothing_in_a_scrolled_draft(app: FastAPI, tmux: FakeTmux) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.IDLE_BOX
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    app.state.directory.local.update(record.id, UpdateSession(auto_approve=True))
    auto = AutoApprover(app.state.approvals, app.state.mcp.session_tools.audit)
    for screen in [*SCROLLED.values(), *(quoted(dialog, bar) for dialog in DIALOGS.values() for bar in BARS)]:
        pane.screen = screen
        assert app.state.monitor.tick().attention == []
        asyncio.run(auto._try(record.id))
        with pytest.raises(Conflict):
            auto.approvals.approve(record.id, None, False)
        assert not pane.sent


@pytest.mark.parametrize("hint", ["ctrl+g to edit in Vim", "ctrl+g to edit in nano", "Ctrl+G to edit in VS Code"])
def test_the_editor_s_hint_under_a_draft_that_fits_its_box_makes_it_no_dialog(
    hint: str, app: FastAPI, tmux: FakeTmux
) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.IDLE_BOX
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    app.state.directory.local.update(record.id, UpdateSession(auto_approve=True))
    auto = AutoApprover(app.state.approvals, app.state.mcp.session_tools.audit)
    for name, dialog in DIALOGS.items():
        rule = "─" * (drawn_width(dialog) + 2)
        said = "\n".join(f"  {line}" if line else line for line in dialog.rstrip().splitlines())
        pane.screen = f"● Done.\n\n{rule}\n❯ see this:\n{said}\n{rule}\n  {hint}\n"
        found = CLAUDE.classify(pane.screen, width=len(rule))
        assert (found.state, found.options) == (AgentState.IDLE, []), name
        assert CLAUDE.box_state((pane.screen, None)) == BoxState.TAKEN, name
        assert app.state.monitor.tick().attention == []
        asyncio.run(auto._try(record.id))
        assert not pane.sent, name


def test_the_editor_s_hint_among_a_dialog_s_keys_is_its_footer() -> None:
    said = "ctrl+g to edit in nano"
    assert not CLAUDE.interaction.is_footer(said)
    for footer in (f"enter to submit · {said} · esc to cancel", f"{said} · esc to cancel"):
        assert CLAUDE.interaction.is_footer(footer), footer
    with_it = {name: dialog for name, dialog in DIALOGS.items() if said in dialog}
    assert with_it
    for name, dialog in with_it.items():
        assert CLAUDE.classify(dialog, width=drawn_width(dialog)).options, name


KEYS = "enter to submit ·", "· esc to cancel"
WRAPPED = {
    "a row of its own": [KEYS[0], "{}", KEYS[1]],
    "the dot stays above": [KEYS[0], "{} ·", "esc to cancel"],
    "the dots go below": ["enter to submit", "· {}", KEYS[1]],
    "it is the last": [KEYS[0], "esc to cancel ·", "{}"],
    "it is the first": ["{}", KEYS[1]],
}


@pytest.mark.parametrize("hint", ["ctrl+g to edit in nano", "ctrl+g to edit in VS Code"])
@pytest.mark.parametrize("rows", WRAPPED.values(), ids=WRAPPED)
def test_the_editor_s_hint_on_a_row_of_a_wrapped_footer_is_a_part_of_it(rows: list[str], hint: str) -> None:
    seen = 0
    for name, dialog in DIALOGS.items():
        lines = dialog.rstrip().splitlines()
        last = max(i for i, line in enumerate(lines) if line.strip() and not CLAUDE.interaction.is_chrome(line))
        before = CLAUDE.classify(dialog, width=drawn_width(dialog))
        if not before.options or not CLAUDE.interaction.is_footer(lines[last]) or before.rule == "tool-permission":
            continue
        seen += 1
        lines[last : last + 1] = [f"  {row.format(hint)}" for row in rows]
        found = CLAUDE.classify("\n".join(lines), width=drawn_width(dialog))
        assert [o.label for o in found.options] == [o.label for o in before.options], name
    assert seen > 5


def test_a_dialog_with_its_own_count_of_lines_above_is_still_one() -> None:
    counted = {k: v for k, v in DIALOGS.items() if "↑" in v and not k.startswith("THEME_")}
    assert counted
    for name, dialog in counted.items():
        assert CLAUDE.classify(dialog, width=drawn_width(dialog)).options, name


@pytest.mark.parametrize("line", ["  ─── ↑ 40 more ─────────", "↑ 40 more", "─── ↑ 40 more", "─── ↑ many more ─────"])
def test_only_the_box_s_own_rule_opens_a_scrolled_box(line: str) -> None:
    screen = f"● Done.\n\n{line}\n  more words\n{'─' * 40}\n"
    assert CLAUDE.box_at(screen.rstrip().splitlines()) is None
