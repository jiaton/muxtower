"""An Antigravity dialog is told by its own keys at the very bottom, wherever it starts and however it wraps. Its
choices are read under the owner's message too, never under what may be a draft. Where they are not surely read, the
owner is asked and nothing is offered. The screens are made up from its layout: how it wraps was not seen."""

import time

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import screens
from tests.fakes import FakeTmux
from tests.screen_proof import redrawn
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


LISTS = {**PERMISSIONS, "question": screens.AGY_QUESTION}


@pytest.mark.parametrize("name", LISTS)
@pytest.mark.parametrize("width", [100, 60, 45, 30])
@pytest.mark.parametrize("above", ["", MESSAGE, MESSAGE.replace("go on", "go on\nwith 1. and 2. of it")])
def test_choices_are_read_under_the_owner_s_message_and_however_they_wrap(name: str, width: int, above: str) -> None:
    alone, found = AGY.classify(LISTS[name]), AGY.classify(above + narrow(LISTS[name], width))
    assert alone.menu is not None and found.menu is not None
    assert (found.state, found.rule, found.detail) == (alone.state, name_of(name), alone.detail)
    assert (found.options, found.menu.cursor) == (alone.options, alone.menu.cursor)


def name_of(name: str) -> str:
    return {"edit": "file-edit", "tool": "tool-permission"}.get(name, name)


def test_a_wrapped_question_and_its_long_choices_are_read() -> None:
    text = screens.AGY_QUESTION.replace("Pick a build", "Which part of the garden\nshould come first?\n")
    text = text.replace("Debug", "The herb bed next to the\nkitchen door").replace(
        "Release", "编造的长长的选\n项\n  3. None"
    )
    found = AGY.classify(MESSAGE + text)
    assert (found.rule, found.detail) == ("question", "Which part of the garden\nshould come first?")
    assert [o.label for o in found.options] == ["The herb bed next to the kitchen door", "编造的长长的选项", "None"]


@pytest.mark.parametrize("name", LISTS)
@pytest.mark.parametrize("above", [
    "> Review this\n",  # on the first row: its box's edge can be just off the screen
    "Earlier words\n> Review this\n",  # no blank line above it, as a message has
    f"Earlier words\n{RULE}\n> Review this\n\n", "Earlier words\n\n> 1. Review this\n\n",
    screens.AGY_EDIT + "\n\n", screens.AGY_QUEUED + "\n",
])  # fmt: skip
def test_no_choices_under_what_may_be_a_draft_or_another_list(name: str, above: str) -> None:
    for width in (100, 45):
        assert not AGY.classify(above + narrow(LISTS[name], width)).options


@pytest.mark.parametrize("name", LISTS)
@pytest.mark.parametrize("width", [100, 45])
def test_no_choices_under_a_queue_whose_box_is_off_the_screen(name: str, width: int) -> None:
    """A low pane still shows the queue's own line, not the ">" over it."""
    queue = screens.AGY_QUEUED.split("\n")
    for top in range(len(queue)):
        found = AGY.classify("\n".join([*queue[top:], narrow(LISTS[name], width)]))
        assert not found.options and AGY.cannot_name(found.rule), queue[top]


@pytest.mark.parametrize(("name", "option", "keys"), [
    ("edit", "2", ["Down", "Enter"]), ("tool", "3", ["Down", "Down", "Enter"]),
    ("command", "1", ["Up", "Up", "Up", "Enter"]), ("question", "2", ["Down", "Enter"]),
])  # fmt: skip
@pytest.mark.parametrize("width", [100, 45])
def test_a_choice_under_a_message_is_picked_by_the_owner_alone(
    name: str, option: str, keys: list[str], width: int, app: FastAPI, tmux: FakeTmux
) -> None:
    pane = tmux.add_pane("default", "work", "agy")
    pane.screen = MESSAGE + narrow(LISTS[name], width)
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    with pytest.raises(Conflict):
        app.state.approvals.approve(record.id, None)
    assert not pane.sent
    app.state.approvals.approve(record.id, option)
    assert pane.sent == [("key", key) for key in keys]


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
    assert app.state.directory.get(record.id).pending.can_deny is False
    with pytest.raises(Conflict, match="no key declines"):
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


QUOTA_LABELS = ["Upgrade your plan", "Switch model", "Not now"]
QUOTA_CHOICES = [
    "Upgrade your plan · Higher rate limits and faster quota refreshes",
    "Switch model · Continue with another available model (/model)",
    "Not now · Wait until quota resets Dec 21 at 10:11 PM",
]


def on(label: str, text: str = QUOTA) -> str:
    return text.replace("> Upgrade", "  Upgrade").replace(f"  {label}\n", f"> {label}\n", 1)


@pytest.mark.parametrize("width", [35, 40, 45, 46, 50, 60, 80, 100, 120])
@pytest.mark.parametrize("cursor", QUOTA_LABELS)
def test_a_quota_dialog_wrapped_in_its_column_offers_its_choices(cursor: str, width: int) -> None:
    found = AGY.classify(redrawn(on(cursor) + "\n", width), width=width)
    assert (found.state, found.rule) == (AgentState.NEEDS_ANSWER, "quota-limit")
    assert [o.label for o in found.options] == QUOTA_CHOICES
    at = QUOTA_LABELS.index(cursor)
    assert found.menu is not None and found.menu.cursor == at
    for to in range(3):  # over the labels between, not the lines
        keys = ["Down" if to > at else "Up"] * abs(to - at) + ["Enter"]
        assert [step.key for step in AGY.select_steps(found.menu, str(to + 1))] == keys
    assert AGY.choose_option(found.state, found.options) is None  # the owner's alone


@pytest.mark.parametrize(
    "text",
    [
        QUOTA.replace("model (/model)", "model:\n  Not now"),  # a wrapped rest that is exactly a label
        QUOTA.replace("faster quota", "faster\n  Switch model\n  quota"),
        QUOTA.replace("at 10:11 PM", "at 10:11 PM\n  Switch model"),
        QUOTA.replace("  Switch model\n", ""),  # one missing: its description would go to the one above
        QUOTA.replace("  Not now\n", ""),
        QUOTA.replace("  Switch model\n", "  Switch models\n"),  # another list than the one known
        QUOTA.replace("  Continue with another available model (/model)\n", ""),  # no description
        QUOTA.replace("  Not now", "> Not now"),  # two cursors
        QUOTA.replace("> Upgrade", "  Upgrade"),  # none
        QUOTA.replace("> Upgrade", "  Upgrade").replace("  Continue", "> Continue"),  # on a description
        QUOTA.replace("  Switch model\n", "  Switch model to\n"),
        QUOTA.replace("faster quota", "faster\nquota"),  # a rest not in the label's column: a shape not known
    ],
)
def test_a_quota_list_not_surely_read_is_told_without_choices(text: str) -> None:
    found = AGY.classify(text)
    assert (found.state, found.rule, found.options) == (AgentState.NEEDS_ANSWER, "quota-form", [])


def test_a_rest_that_starts_as_a_label_is_no_choice() -> None:
    said = "Continue with another, or Switch model to go on (/model)"
    text = drawn(QUOTA.replace("Continue with another available model (/model)", said), 33)
    assert "\n  Switch model to go on (/model)\n" in text
    found = AGY.classify(text, width=33)
    assert [o.label.split(" · ")[0] for o in found.options] == QUOTA_LABELS
    assert found.options[1].label == f"Switch model · {said}"


# A choice muxtower does not know, with its description: an arrow would stop at it.
NEW = "  Buy credits\n  Pay for more of it as you go\n"
WITH_NEW = {
    "between 1 and 2": QUOTA.replace("  Switch model\n", NEW + "  Switch model\n"),
    "between 2 and 3": QUOTA.replace("  Not now\n", NEW + "  Not now\n"),
    "at the end": QUOTA.replace("at 10:11 PM\n\nKeyboard", "at 10:11 PM\n" + NEW + "\nKeyboard"),
    "short ones": QUOTA.replace("Higher rate limits and faster quota refreshes", "Get more quota").replace(
        "  Switch model\n", "  Buy credits\n  Pay for more\n  Switch model\n"
    ),
}


def drawn(text: str, width: int) -> str:
    return redrawn(text + "\n", width).rstrip("\n")


@pytest.mark.parametrize("width", [80, 120, 45, 40, 35, 30])
@pytest.mark.parametrize("where", WITH_NEW)
def test_a_choice_not_known_among_the_known_offers_none(where: str, width: int, app: FastAPI, tmux: FakeTmux) -> None:
    text = drawn(WITH_NEW[where], width)
    found = AGY.classify(text, width=width)
    assert (found.state, found.rule, found.options) == (AgentState.NEEDS_ANSWER, "quota-form", [])
    pane = tmux.add_pane("default", "work", "agy")
    pane.screen, pane.width = text, width
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    for option in ("1", "2", "3", None):
        with pytest.raises(Conflict):
            app.state.approvals.approve(record.id, option)
    assert not pane.sent


def test_a_wrapped_description_is_one_only_where_the_panes_width_says_so() -> None:
    wrapped_at_45 = drawn(QUOTA, 45)
    assert len(AGY.classify(wrapped_at_45, width=45).options) == 3
    # Not known; wider or narrower than it was drawn in (resized, not drawn again yet).
    for width in (None, 60, 120, 40, 30):
        assert not AGY.classify(wrapped_at_45, width=width).options, width
    for width in (None, 80, 45):  # a line each: nothing is wrapped
        assert len(AGY.classify(QUOTA, width=width).options) == 3, width


def test_a_wide_description_wraps_between_any_two_characters() -> None:
    words = "請求の上限を上げて、もっと早く使えるようにします。"  # 25 characters, 50 cells
    text = QUOTA.replace("Higher rate limits and faster quota refreshes", f"{words[:18]}\n  {words[18:]}")
    for width, count in ((38, 3), (39, 3), (40, 0), (45, 0), (80, 0)):  # two spaces and 36 cells on its first line
        short = text.replace("another available model (/model)", "another model").replace("quota resets Dec", "Dec")
        found = AGY.classify(short, width=width)
        assert len(found.options) == count, width
        assert not count or found.options[0].label == f"Upgrade your plan · {words}"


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
