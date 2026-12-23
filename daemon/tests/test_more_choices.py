"""A list of choices that goes on out of sight ("↓ 2 more" right under it): the choices it shows are offered and it is
said that there are others, but nobody picks for the owner. A count of a tall dialog's own lines is no such thing."""

import re
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from muxtower.approval.service import MORE_UNREAD, NOT_ALL_SHOWN, PICK_ONE
from muxtower.concierge.events import Event, render, tell
from muxtower.errors import Conflict, Unavailable
from muxtower.mcp.service import ReadArgs
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import dialog_captures as captures
from tests import named_captures, screens
from tests.fakes import FakePane, FakeTmux
from tests.test_quoted_permission import no_wait, pressed  # noqa: F401 - a fixture used by its name
from tests.test_team_trust import _adopt
from tests.test_trust_dialog import trust_screen

CLAUDE = load_runtimes(None)["claude-code"]
TALL = {
    "bash, phone": captures.BASH_PHONE,
    "bash, tall": captures.BASH_TALL,
    "bash, tall, phone": captures.BASH_TALL_PHONE,
    "write, phone": captures.WRITE_PHONE,
    "write, tall, phone": captures.WRITE_TALL_PHONE,
}
LINES = re.compile(r"(?m)^ ↑ \d+ more lines$")
MORE = [
    " ↓ 2 more", " ↓ 1 more lines", " ↑ 2 more", " +2 more options", " 3 more below",
    # Any other ending: what `not_choices` or `chrome` passes over must never leave the list a whole one.
    " ↓ 2 more options", " ↓ 2 more choices", " ↓ 1 more option", " ↓ 2 more items", " ↓ 2 more (scroll)",
    " ↓ 12 more · scroll", " ↑ 2 more options", " 3 more below (scroll)",
]  # fmt: skip


def on(app: FastAPI, tmux: FakeTmux, screen: str) -> tuple[str, FakePane]:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screen
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    return record.id, pane


@pytest.mark.parametrize("name", TALL)
def test_a_tall_permission_that_counts_its_lines_shows_every_choice(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    assert LINES.search(TALL[name])
    pane, state = pressed(app, tmux, TALL[name], [])
    [session] = app.state.directory.list()
    assert state == AgentState.NEEDS_PERMISSION
    assert session.pending.more_choices is None and session.pending.recommended == "1"
    assert session.pending.options[0].label == "Yes" and session.pending.options[-1].label == "No"
    assert pane.sent == [("key", "Enter")]


@pytest.mark.parametrize("line", MORE)
@pytest.mark.parametrize("name", TALL)
def test_the_same_permission_with_a_list_that_goes_on_is_the_owners(
    app: FastAPI, tmux: FakeTmux, name: str, line: str
) -> None:
    """All its rule asks for shows, and auto-approve is on: only the line under its choices is another."""
    screen = LINES.sub(line, TALL[name])
    assert CLAUDE.classify(screen).rule == CLAUDE.classify(TALL[name]).rule
    pane, state = pressed(app, tmux, screen, [])
    [session] = app.state.directory.list()
    assert state == AgentState.NEEDS_PERMISSION and pane.sent == []
    assert session.pending.more_choices is True and session.pending.recommended is None
    assert [o.key for o in session.pending.options] == [o.key for o in CLAUDE.classify(TALL[name]).options]
    for strict in (True, False):
        with pytest.raises(Conflict, match=re.escape(PICK_ONE)):
            app.state.approvals.approve(session.id, None, strict)
    assert pane.sent == []
    app.state.approvals.approve(session.id, "2")  # one it shows, picked by the owner
    assert pane.sent == [("key", "Down"), ("key", "Enter")]


def test_a_permission_whose_last_choice_is_out_of_sight(app: FastAPI, tmux: FakeTmux) -> None:
    shown = re.sub(r"(?m)^ *3\. No.*$", "   ↓ 1 more", screens.PERMISSION)
    assert shown != screens.PERMISSION
    pane, state = pressed(app, tmux, shown, [])
    [session] = app.state.directory.list()
    assert state in (AgentState.NEEDS_PERMISSION, AgentState.NEEDS_ANSWER) and pane.sent == []
    assert [o.key for o in session.pending.options] == ["1", "2"]
    assert (session.pending.more_choices, session.pending.recommended) == (True, None)


THEMES = [
    ("4", "Dark mode (colorblind-friendly)"),
    ("5", "Light mode (colorblind-friendly)"),
    ("6", "Dark mode (ANSI colors only)"),
    ("7", "Light mode (ANSI colors only)"),
]


def test_an_ending_after_the_count_changes_no_key() -> None:
    found = CLAUDE.classify(captures.THEME_SHORT.replace("↑ 3 more", "↑ 3 more options"))
    assert [(o.key, o.label) for o in found.options] == THEMES and found.more_choices


ARROWED = {
    "alone": "\n   ↓ 4. No",
    "described": "\n   ↓ 4. No\n        Say what to do instead",
    "counted": "\n   ↓ 4. No\n   +2 more options",
}


@pytest.mark.parametrize("under", ARROWED)
def test_a_last_choice_with_an_arrow_says_the_list_goes_on(app: FastAPI, tmux: FakeTmux, under: str) -> None:
    screen = captures.BASH.replace("\n   4. No", ARROWED[under])
    assert screen != captures.BASH
    pane, _ = pressed(app, tmux, screen, [])
    [session] = app.state.directory.list()
    pending = session.pending
    assert (pending.options, pending.more_choices, pending.recommended, pane.sent) == ([], True, None, [])
    for option in (None, "1"):
        with pytest.raises(Conflict, match=re.escape(MORE_UNREAD)):
            app.state.approvals.approve(session.id, option)
    app.state.approvals.deny(session.id)
    assert pane.sent == [("key", "Escape")]


def test_words_under_an_arrowed_choice_are_no_dialog_s_own() -> None:
    screen = captures.BASH.replace("\n   4. No", "\n   ↓ 4. No\n Say yes to it.")
    found = CLAUDE.classify(screen)
    assert (found.rule, found.options, found.goes_on) == ("dialog-footer", [], False)


def test_a_list_that_goes_on_over_a_hint_not_known_yet_keeps_both(app: FastAPI, tmux: FakeTmux) -> None:
    hint = " tab to amend · ctrl+x q to do a new thing · esc to cancel"
    screen = captures.BASH.replace("\n   4. No", "\n   ↓ 1 more").replace(" tab to amend · esc to cancel", hint)
    assert hint in screen and "↓ 1 more" in screen
    pane, state = pressed(app, tmux, screen, [])
    [session] = app.state.directory.list()
    assert state == AgentState.NEEDS_PERMISSION and pane.sent == []
    assert [o.key for o in session.pending.options] == ["1", "2", "3"]
    assert (session.pending.more_choices, session.pending.recommended) == (True, None)


NAMED = ["BASHTALL_120X40", "BASHTALL_45X45"]


@pytest.mark.parametrize("name", NAMED)
@pytest.mark.parametrize("line", [None, " ↓ 2 more", " ↓ 2 more options", " +2 more options", "   ↓ 5. No"])
def test_a_named_session_s_last_rule_changes_nothing_of_a_list_that_goes_on(
    app: FastAPI, tmux: FakeTmux, name: str, line: str | None
) -> None:
    """The rule with its name in it is the last line, under the footer: read as the same screen without it."""
    screen = vars(named_captures)[name]
    if line is not None:
        assert LINES.search(screen)
        screen = LINES.sub(line, screen)
    rows = screen.splitlines(keepends=True)
    assert "Made-up worker" in rows[-1]
    named, plain = CLAUDE.classify(screen), CLAUDE.classify("".join(rows[:-1]))
    assert (named.rule, named.options, named.cut, named.goes_on) == (
        plain.rule,
        plain.options,
        plain.cut,
        plain.goes_on,
    )
    assert named.more_choices is plain.more_choices is (line is not None)
    arrowed = line is not None and "5." in line
    assert [o.key for o in named.options] == ([] if arrowed else ["1", "2", "3", "4"])
    pane, _ = pressed(app, tmux, screen, [])
    [session] = app.state.directory.list()
    assert session.pending.more_choices is (True if line else None)
    assert pane.sent == ([] if line else [("key", "Enter")])


@pytest.mark.parametrize("line", ["↓ 2 more", "↓ 2 more options", "+2 more options"])
@pytest.mark.parametrize(
    "under", ["\n a hint not seen before", "\n\n a hint not seen before", "\n a hint not seen before\n and one more"]
)
def test_a_line_not_known_under_the_footer_of_a_list_that_goes_on_is_logged(
    app: FastAPI, tmux: FakeTmux, caplog: pytest.LogCaptureFixture, line: str, under: str
) -> None:
    fresh = load_runtimes(None)["claude-code"]
    screen = LINES.sub(f" {line}", captures.BASH_TALL).rstrip()
    assert fresh.classify(screen).more_choices and not caplog.records
    for _ in range(2):
        assert fresh.classify(f"{screen}{under}\n").options == []
    [said] = [r.getMessage() for r in caplog.records if "no choices, for a line under them" in r.getMessage()]
    assert "tool-permission-generic" in said and said.endswith("a hint not seen before")
    assert pressed(app, tmux, f"{screen}{under}\n", [])[0].sent == []


def test_a_plan_whose_other_choices_are_out_of_sight_is_the_owners(app: FastAPI, tmux: FakeTmux) -> None:
    """The kind set (`approval.plan`: auto) may be one of those: the manual one is not picked in its place."""
    plan = captures.PLAN.replace("❯ 1. Yes, and use auto mode\n     2. Yes, manually", "❯ 1. Yes, manually")
    whole = plan.replace("     3. Tell", "     2. Tell")
    goes_on = re.sub(r"     3\. Tell.*\n.*feedback\n", "     2. Tell Claude what to change\n     ↓ 1 more\n", plan)
    assert len({captures.PLAN, plan, whole, goes_on}) == 4
    sid, pane = on(app, tmux, whole)
    assert app.state.directory.get(sid).pending.recommended == "1"  # what would be picked
    pane.screen = goes_on
    app.state.monitor.tick()
    session = app.state.directory.get(sid)
    assert session.state == AgentState.PLAN_REVIEW and [o.key for o in session.pending.options] == ["1", "2"]
    assert (session.pending.more_choices, session.pending.recommended) == (True, None)
    with pytest.raises(Conflict, match=re.escape(PICK_ONE)):
        app.state.approvals.approve(sid, None)
    assert pane.sent == []


def test_agents_are_told_that_there_are_more(app: FastAPI, tmux: FakeTmux) -> None:
    more = "(more on its screen)"
    sid, pane = on(app, tmux, LINES.sub(" ↓ 2 more", captures.BASH_TALL))
    for screen, said in ((pane.screen, True), (captures.BASH_TALL, False), (screens.ASK_ONE_SHORT, True)):
        pane.screen = screen
        app.state.monitor.tick()
        session = app.state.directory.get(sid)
        read = app.state.mcp.read_session(ReadArgs(session_id=sid))
        [line] = [text for text in read.splitlines() if text.startswith("PENDING")]
        assert line.endswith(more) is said and ("options: - (" in line) is (not session.pending.options)
        news = SimpleNamespace(kind="needs_owner", after=None, latest=None)
        event = tell(Event(1, datetime.now(UTC), sid, "work", None, "needs_owner"), session, news)  # type: ignore[arg-type]
        assert (more in render(event)) is said


def test_a_choice_without_a_number_is_keyed_by_its_place_in_the_whole_list(app: FastAPI, tmux: FakeTmux) -> None:
    sid, pane = on(app, tmux, captures.THEME_SHORT)
    pending = app.state.directory.get(sid).pending
    assert [(o.key, o.label) for o in pending.options] == THEMES
    assert (pending.more_choices, pending.recommended) == (True, None)
    # Scrolled by one between the look and the tap: the key means the same choice.
    pane.screen = (
        captures.THEME_SHORT.replace("↑ 3 more", "↑ 2 more")
        .replace("     Dark mode (colorblind", "     Light mode\n     Dark mode (colorblind", 1)
        .replace("     Light mode (ANSI colors only)", "     ↓ 1 more", 1)
    )
    found = CLAUDE.classify(pane.screen)
    assert [(o.key, o.label) for o in found.options] == [("3", "Light mode"), *THEMES[:3]] and found.more_choices
    app.state.approvals.approve(sid, "5")
    assert pane.sent == [("key", "Up"), ("key", "Enter")]


@pytest.mark.parametrize("line", ["↓ 3 more", "+3 more options"])
def test_a_list_without_numbers_that_does_not_say_where_it_starts_offers_none(line: str) -> None:
    screen = captures.THEME_SHORT.replace("↑ 3 more", line)
    found = CLAUDE.classify(screen)
    assert (found.state, found.options, found.cut, found.more_choices) == (AgentState.NEEDS_ANSWER, [], True, True)
    assert CLAUDE.parse_menu(screen) is None


@pytest.mark.parametrize("screen", [screens.ASK_ONE_SHORT, screens.ASK_ONE_SHORT_ON_ROW])
def test_a_cut_list_offers_none_says_so_and_can_be_denied(app: FastAPI, tmux: FakeTmux, screen: str) -> None:
    sid, pane = on(app, tmux, screen)
    pending = app.state.directory.get(sid).pending
    assert (pending.options, pending.more_choices, pending.recommended) == ([], True, None)
    for option in (None, "1"):
        with pytest.raises(Conflict, match=re.escape(MORE_UNREAD)):
            app.state.approvals.approve(sid, option)
    assert pane.sent == []
    app.state.approvals.deny(sid)
    assert pane.sent == [("key", "Escape")]


def test_a_list_not_shown_from_its_first_choice_is_refused_whole(app: FastAPI, tmux: FakeTmux) -> None:
    screen = LINES.sub(" ↑ 1 more", captures.BASH_TALL).replace(
        " ❯ 1. Yes\n   2. Yes, and always", " ❯ 2. Yes, and always"
    )
    assert screen.count("❯ 2.") == 1
    sid, pane = on(app, tmux, screen)
    pending = app.state.directory.get(sid).pending
    assert (pending.options, pending.more_choices, pending.recommended) == ([], True, None)
    for option in (None, "2"):
        with pytest.raises(Conflict, match=re.escape(NOT_ALL_SHOWN)):
            app.state.approvals.approve(sid, option)
    app.state.approvals.deny(sid)
    assert pane.sent == [("key", "Escape")]


def test_a_list_that_goes_on_can_be_denied(app: FastAPI, tmux: FakeTmux) -> None:
    sid, pane = on(app, tmux, LINES.sub(" ↓ 2 more", captures.BASH_TALL))
    app.state.approvals.deny(sid)
    assert pane.sent == [("key", "Escape")]


def test_team_trust_answers_no_list_that_goes_on(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    folder = tmp_path / "acme-web"
    folder.mkdir()
    whole = trust_screen(120, folder=str(folder))
    last = CLAUDE.classify(whole).options[-1].label
    goes_on = re.sub(rf"(?m)^(.*{re.escape(last)}.*)$", r"\1\n   ↓ 1 more", whole)
    assert CLAUDE.classify(goes_on).more_choices and not CLAUDE.classify(whole).more_choices
    session, pane = _adopt(app, tmux, folder, goes_on)
    with pytest.raises(Unavailable, match="not all on the screen"):
        app.state.team_trust.approvals.approve(session.id, None, True, None, str(folder), True)
    assert pane.sent == []


LIST = "  Pick a snack\n  ❯ 1. Apple\n    2. Banana\n    ↓ 2 more\n"
BOX = "─" * 60
EMPTY = f"\n{BOX}\n❯ \n{BOX}\n  ? for shortcuts\n"
UNNUMBERED = LIST.replace("1. ", "").replace("2. ", "")
QUOTED = {
    "reply": f"● It asked:\n\n{LIST}{EMPTY}",
    "reply, no numbers": f"● It asked:\n\n{UNNUMBERED}{EMPTY}",
    "reply, a dialog's own": f"● It asked:\n\n{captures.THEME_SHORT}{EMPTY}",
    "draft": f"● Done.\n\n{BOX}\n❯ What does this ask?\n{LIST}{BOX}\n  ? for shortcuts\n",
    "draft that opens with it": f"● Done.\n\n{BOX}\n❯ 1. Apple\n  2. Banana\n  ↓ 2 more\n{BOX}\n  ? for shortcuts\n",
}


@pytest.mark.parametrize("line", ["↓ 2 more", "↑ 2 more", "+2 more options", "↓ 2 more lines"])
@pytest.mark.parametrize("name", QUOTED)
def test_a_quoted_list_that_goes_on_is_no_dialog(app: FastAPI, tmux: FakeTmux, name: str, line: str) -> None:
    screen = QUOTED[name].replace("↓ 2 more", line)
    found = CLAUDE.classify(screen, width=60)
    assert (found.state, found.options, found.more_choices) == (AgentState.IDLE, [], False)
    pane, _ = pressed(app, tmux, screen, [])
    [session] = app.state.directory.list()
    assert pane.sent == [] and not session.needs_attention


def test_a_count_elsewhere_in_a_dialog_says_nothing_of_its_list() -> None:
    """Only right next to the choices: in what it asks about, or under its footer, it is another's."""
    for screen in (
        captures.BASH.replace(" │    echo made-up", " │    ↓ 2 more"),
        captures.BASH.replace(" Write a made-up note", " ↓ 2 more"),
        captures.BASH.replace("\n tab to amend", "\n ↓ 2 more\n tab to amend"),  # a blank line between
    ):
        assert screen != captures.BASH
        found = CLAUDE.classify(screen)
        assert (found.state, len(found.options), found.more_choices) == (AgentState.NEEDS_PERMISSION, 4, False)
