"""An Antigravity dialog is told by its own keys at the very bottom, wherever it starts and however it wraps. Where its
choices are not surely read the owner is asked, and nothing is offered. The screens are made up from its layout: how it
wraps was not seen."""

import time

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import screens
from tests.fakes import FakeTmux
from tests.test_screen_layout import wrapped

AGY = load_runtimes(None)["antigravity"]
RULE = screens.RULE
PERMISSIONS = {"edit": screens.AGY_EDIT, "tool": screens.AGY_TOOL, "command": screens.AGY_COMMAND}
QUESTION_OF = {"edit": "Accept this file edit?", "tool": "Allow calling this tool?", "command": "Run this command?"}
MESSAGE = "Earlier words\n\n> Please go on\n\n▸ Working on it\n\n"
BOX = f"{RULE}\n>\n{RULE}\n? for shortcuts"

each = pytest.mark.parametrize("name", PERMISSIONS)


def narrow(text: str, width: int) -> str:
    """As a pane that wide would show it: every line wrapped, but the rules and the bar at the bottom, which are drawn
    to its width, cut."""
    *rows, bar = (row[:width] if row.startswith("─") else row for row in text.split("\n"))
    lines = [part for row in rows for part in (wrapped(row, width, "") or [""])]
    return "\n".join([*lines, bar[:width].rstrip()])


@each
def test_a_permission_under_the_owner_s_message_needs_the_owner(name: str) -> None:
    found = AGY.classify(MESSAGE + PERMISSIONS[name])
    assert (found.state, found.detail) == (AgentState.NEEDS_PERMISSION, QUESTION_OF[name])


@each
@pytest.mark.parametrize("width", [60, 45, 30])
@pytest.mark.parametrize("above", ["", MESSAGE])
def test_a_wrapped_permission_needs_the_owner(name: str, width: int, above: str) -> None:
    assert AGY.classify(above + narrow(PERMISSIONS[name], width)).state == AgentState.NEEDS_PERMISSION


@each
def test_a_permission_whose_keys_are_cut_at_the_edge_needs_the_owner(name: str) -> None:
    rows = PERMISSIONS[name].split("\n")
    rows[-2] = rows[-2][:-3]
    assert AGY.classify("\n".join(rows)).state == AgentState.NEEDS_PERMISSION


@each
def test_a_permission_with_its_top_off_the_screen_needs_the_owner_and_offers_nothing(name: str) -> None:
    rows = PERMISSIONS[name].split("\n")
    asked = next(i for i, row in enumerate(rows) if row.strip() == QUESTION_OF[name])
    for top in range(asked + 1, len(rows) - 1):
        found = AGY.classify("\n".join(rows[top:]))
        assert (found.state, found.options, found.detail) == (AgentState.NEEDS_PERMISSION, [], None), rows[top]


@each
def test_a_half_drawn_list_needs_the_owner_and_offers_nothing(name: str) -> None:
    text = PERMISSIONS[name]
    row = next(row for row in text.split("\n") if row.startswith("> "))
    for drawn in (text.replace(row, " " + row[1:]), text.replace("  2.", "  3."), text.replace("\n  2.", "\n> 2.")):
        found = AGY.classify(drawn)
        assert (found.state, found.options) == (AgentState.NEEDS_PERMISSION, []) or drawn == text


@each
@pytest.mark.parametrize(
    "around",
    [
        "Earlier\n" + RULE + "\n> look:\n{}",  # a draft, its lower edge not drawn yet
        "Earlier\n" + RULE + "\n> look:\n" + "more\n" * 80 + "{}",
        "Earlier\n" + RULE + "\n> look:\n{}\n" + RULE + "\n? for shortcuts",
        "> hi\n\n{}\n\nThat is all.\n\n" + BOX,  # quoted in a reply
        "> hi\n\n{}\n\n" + BOX,
        "{}\nmore words",
    ],
)
def test_a_permission_in_a_draft_or_a_reply_is_none(name: str, around: str) -> None:
    for text in (PERMISSIONS[name], narrow(PERMISSIONS[name], 45)):
        found = AGY.classify(around.format(text))
        assert found.state not in APPROVABLE_STATES and not found.options


@each
def test_a_permission_still_being_drawn_is_none(name: str) -> None:
    """Its last line is not there yet: a pane cuts a tall screen at the top, never there."""
    assert AGY.classify(PERMISSIONS[name].rsplit("\n", 1)[0]).state not in APPROVABLE_STATES


@each
def test_under_a_retained_queue_the_owner_is_told_and_nothing_is_pressed(
    name: str, app: FastAPI, tmux: FakeTmux
) -> None:
    pane = tmux.add_pane("default", "work", "agy")
    pane.screen = screens.AGY_QUEUED + "\n" + PERMISSIONS[name]
    assert app.state.monitor.tick().attention
    [record] = app.state.sessions.repo.list()
    with pytest.raises(Conflict):
        app.state.approvals.approve(record.id, "1")
    app.state.approvals.deny(record.id)
    assert not pane.sent


@each
def test_choices_not_read_are_never_approved_and_can_be_denied(name: str, app: FastAPI, tmux: FakeTmux) -> None:
    pane = tmux.add_pane("default", "work", "agy")
    rows = PERMISSIONS[name].split("\n")
    pane.screen = "\n".join(rows[next(i for i, row in enumerate(rows) if row.lstrip("> ").startswith("2.")) :])
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    for option in (None, "1"):
        with pytest.raises(Conflict):
            app.state.approvals.approve(record.id, option)
    assert not pane.sent
    app.state.approvals.deny(record.id)
    assert pane.sent == [("key", "Escape")]


@each
def test_a_permission_gone_since_the_last_look_gets_no_escape(name: str, app: FastAPI, tmux: FakeTmux) -> None:
    """An Escape would interrupt the agent at work: its keys must be the last thing on a screen read just then."""
    pane = tmux.add_pane("default", "work", "agy")
    pane.screen = whole = MESSAGE + PERMISSIONS[name]
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    for now in (screens.AGY_BUSY, whole + "\n" + screens.AGY_BUSY, whole + "\nmore words", whole.rsplit("\n", 1)[0]):
        pane.screen = now
        with pytest.raises(Conflict):
            app.state.approvals.deny(record.id)
    assert not pane.sent


@each
def test_a_half_drawn_frame_tells_the_owner_once(name: str, app: FastAPI, tmux: FakeTmux) -> None:
    pane = tmux.add_pane("default", "work", "agy")
    whole = PERMISSIONS[name]
    half = whole.replace("\n  2.", "\n> 2.").replace("\n> 4.", "\n> 3.")
    told = 0
    for now in (screens.AGY_BUSY, half, whole, half, whole):
        pane.screen = now
        told += len(app.state.monitor.tick().attention)
    assert told == 1


@pytest.mark.parametrize("keys", ["f full diff", "tab Amend", "space Toggle · enter Submit · esc Skip"])
@pytest.mark.parametrize("rest", ["", "\n  and the rest of the draft"])
def test_a_tall_draft_that_quotes_the_keys_is_none_while_the_agent_works(
    keys: str, rest: str, app: FastAPI, tmux: FakeTmux
) -> None:
    """Its opening is off a short pane; its lower edge is drawn, and the bar under it says "esc to cancel"."""
    pane = tmux.add_pane("default", "work", "agy")
    pane.screen = f"  more of the draft\n  ↑/↓ Navigate · {keys}{rest}\n{RULE}\nesc to cancel          Example · high"
    assert not app.state.monitor.tick().attention
    [record] = app.state.sessions.repo.list()
    assert app.state.directory.get(record.id).state == AgentState.BUSY
    with pytest.raises(Conflict):
        app.state.approvals.deny(record.id)
    assert not pane.sent


QUOTA = screens.AGY_QUOTA_DIALOG


@pytest.mark.parametrize("width", [45, 40])
def test_a_wrapped_quota_dialog_asks_the_owner_and_offers_nothing(width: int) -> None:
    """Its choices have no number: a wrapped description would read as one more."""
    found = AGY.classify(narrow(QUOTA, width))
    assert (found.state, found.kind, found.options) == (AgentState.NEEDS_ANSWER, "dialog", [])
    assert (found.detail or "").startswith("Quota limit reached")


@pytest.mark.parametrize("cursor", ["Upgrade", "Switch", "Not"])
def test_wrapped_quota_descriptions_in_line_with_the_choices_are_none(cursor: str) -> None:
    """Two of them wrapped make the count even again: each pair read then was half of one choice, half of the next."""
    text = QUOTA.replace("faster quota", "faster\n  quota").replace("available model", "available\n  model")
    text = text.replace("> Upgrade", "  Upgrade").replace(f"  {cursor}", f"> {cursor}", 1)
    found = AGY.classify(text)
    assert (found.state, found.options) == (AgentState.NEEDS_ANSWER, [])


def test_a_quota_dialog_quoted_above_the_box_is_none() -> None:
    quoted = narrow(QUOTA, 45)
    draft = "Earlier\n" + RULE + "\n> look:\n"
    for text in (quoted + "\n" + BOX, draft + quoted + "\n" + BOX, draft + quoted, draft + QUOTA):
        assert AGY.classify(text).state not in APPROVABLE_STATES


@pytest.mark.parametrize("cut", ["esc Ski", "esc", "enter Submit ·", "enter Sub"])
def test_a_form_whose_keys_are_cut_at_the_edge_asks_the_owner(cut: str) -> None:
    rows = screens.AGY_QUESTION_FORM.split("\n")
    rows[-2] = rows[-2][: rows[-2].index(cut) + len(cut)]
    found = AGY.classify("\n".join(rows))
    assert (found.state, found.rule, found.options) == (AgentState.NEEDS_ANSWER, "question-form", [])


def test_a_completion_list_is_no_form() -> None:
    assert AGY.classify(screens.AGY_COMPLETIONS).state == AgentState.IDLE


KEYS = "  ↑/↓ Navigate · tab Amend"
LONG = "word " * 39


@pytest.mark.parametrize(
    "text",
    [
        KEYS + ("\n" + LONG) * 120 + "\nend",
        (KEYS + "\n") * 120 + "end",
        ("  Press up to edit queued messages\n" + KEYS + "\n") * 100 + "end",
        ("  Press up to edit queued messages\n" + LONG + "\n") * 100 + "end",
    ],
    ids=["keys over prose", "keys", "queues and keys", "queues over prose"],
)
def test_a_screen_full_of_what_opens_a_pattern_is_read_at_once(text: str) -> None:
    patterns = [pattern for rule, pattern in AGY.rules if rule.name.startswith(("permission-", "question-form"))]

    def took(screen: str) -> float:
        best = 9.0
        for _ in range(5):
            started = time.perf_counter()
            assert all(pattern.search(screen) is None for pattern in patterns)
            best = min(best, time.perf_counter() - started)
        return best

    assert took(text) < 0.02
