"""The proof of a change to the screen rules (`screen_proof.py`) tells what changed; and the screens still misread."""

from typing import Any

import pytest

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Runtime, load_runtimes
from tests import screens
from tests.fakes import drawn_width
from tests.screen_proof import flickers, inside, read, redrawn, report, says_otherwise, variants, width_of, with_draft

RUNTIMES = load_runtimes(None)
CLAUDE = RUNTIMES["claude-code"]

# Screens the rules still misread (made up).
# A rule right over an echoed message, then a real permission dialog.
PERMISSION_UNDER_ECHO = """\
────────────────────────────────────────────────────────────
❯ clean the build dir

● Bash(rm -rf build/)

────────────────────────────────────────────────────────────
 Bash command
   rm -rf build/

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, allow rm commands during this session
   3. No, and tell Claude what to do differently (esc)
"""
# A wrapped message quoting dialogs' questions and choices, with no input box; and under a rule, over the box.
QUOTED_QUESTIONS = """\
● Summary

❯ [team event #24] name="worker-1" needs the owner · asks: "Would you like to run the following
  command?" · options: 1="Yes, allow tool call", 2="Yes, and always allow it in this conversation",
  3="No, deny tool call" · new items 10-20 · [team event #25] name="worker-2" needs the owner ·
  asks: "Do you want to proceed?" and
  How would you like to proceed? · read_session(session_id="a")
"""
QUOTED_QUESTIONS_OVER_BOX = """\
● Summary
────────────────────────────────────────────────────────────────────────────────────────────────────

❯ [team event #24] name="worker-1" needs the owner · asks: "Would you like to run the following
  command?" · options: 1="Yes, allow tool call", 2="Yes, and always allow it in this conversation",
  3="No, deny tool call" · new items 10-20 · [team event #25] name="worker-2" needs the owner ·
  asks: "Do you want to proceed?" and
  How would you like to proceed? · read_session(session_id="a")

────────────────────────────────────────────────────────────────────────────────────────────────────
❯ 
────────────────────────────────────────────────────────────────────────────────────────────────────
  ? for shortcuts
"""

# An Antigravity form in a pane too narrow for its line of keys, which is cut at the edge.
FORM_KEYS_CUT = screens.AGY_QUESTION_FORM.replace("esc Skip", "esc S")

# What each should read as: (runtime, screen, state, how many choices). One that reads right must leave this list
# (strict).
MISREAD = [
    ("claude-code", PERMISSION_UNDER_ECHO, AgentState.NEEDS_PERMISSION, 3),
    ("antigravity", FORM_KEYS_CUT, AgentState.NEEDS_ANSWER, 0),
]


@pytest.mark.xfail(strict=True, reason="judged by a number of lines, not by where the dialog is")
@pytest.mark.parametrize(("runtime", "screen", "state", "options"), MISREAD, ids=["under an echo", "keys cut"])
def test_a_screen_still_misread(runtime: str, screen: str, state: AgentState, options: int) -> None:
    found = RUNTIMES[runtime].classify(screen, width=drawn_width(screen))
    assert (found.state, len(found.options)) == (state, options)


@pytest.mark.parametrize("screen", [QUOTED_QUESTIONS, QUOTED_QUESTIONS_OVER_BOX])
def test_a_message_quoting_dialogs_is_none(screen: str) -> None:
    found = CLAUDE.classify(screen, width=drawn_width(screen))
    assert (found.state, found.rule, found.options) == (AgentState.IDLE, None, [])


def cases(screen: str) -> list[dict[str, Any]]:
    return [
        {"runtime": "claude-code", "screen": "X", "how": how, "text": text, "width": width}
        for how, text, width in variants(CLAUDE, screen)
    ]


def test_redrawn_keeps_the_words_and_every_line_within_the_width() -> None:
    for width in (45, 80, 200):
        drawn = redrawn(screens.PERMISSION, width)
        assert drawn.split() != [] and width_of(drawn) == width
        assert all(len(line) <= width for line in drawn.split("\n"))
        assert "".join(drawn.replace("─", "").split()) == "".join(screens.PERMISSION.replace("─", "").split())


def test_a_draft_goes_in_the_input_box_and_a_dialog_takes_none() -> None:
    typed = with_draft(CLAUDE, screens.IDLE_BOX, 3)
    assert typed is not None and "❯ plan the launch\n  line 2 of the draft\n  line 3 of the draft\n─" in typed
    assert with_draft(CLAUDE, screens.PERMISSION, 3) is None


def test_a_dialog_with_itself_in_it_keeps_its_own_choices_last() -> None:
    own = inside(screens.PERMISSION)
    assert own is not None and own.count("Do you want to proceed?") == 2
    assert own.rstrip().endswith(screens.PERMISSION.rstrip().split("\n")[-1])


def test_no_difference_is_none_and_a_lost_choice_is_told(capsys: pytest.CaptureFixture[str]) -> None:
    shown = cases(screens.PERMISSION)
    old = read(shown)
    assert report(shown, old, old, every=False) == 0
    assert "0 read otherwise" in capsys.readouterr().out
    new = [{**r, "options": [], "detail": None} for r in old]
    assert report(shown, old, new, every=False) > 0
    said = capsys.readouterr().out
    assert "Screens that lose options: 1\n" in said and "  claude-code tool-permission-confirm: 1\n    X: as is" in said
    assert "Screens that lose detail: 1" in said


def test_a_prompt_gone_between_a_resize_and_the_redraw_is_told() -> None:
    shown = cases(screens.PERMISSION)
    old = read(shown)
    assert flickers(shown, old) == []
    gone = [{**r, "state": "idle"} if c["how"].startswith("resize") else r for c, r in zip(shown, old, strict=True)]
    assert len(flickers(shown, gone)) == 2


@pytest.mark.parametrize(
    ("reader", "field", "screen", "wrong"),
    [
        ("queue_of", "queue", screens.QUEUED_TOOL, "none"),
        ("suggestion_line_of", "suggestion", screens.QUEUED_DRAFT, None),
        ("typed_in", "typed", screens.QUEUED_DRAFT, "wait"),
        ("parse_menu", "menu", screens.PERMISSION, None),
    ],
    ids=["queue", "suggestion", "draft", "menu"],
)
def test_what_decides_what_is_typed_is_compared(
    reader: str, field: str, screen: str, wrong: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown = cases(screen)[:1]
    old = read(shown)
    assert old[0][field] not in (None, "none", [])
    found = CLAUDE.classify(screen, width=shown[0]["width"])
    monkeypatch.setattr(
        Runtime, "classify", lambda *_args, **_named: found
    )  # it keeps its own menu: only the approval's is wrong
    monkeypatch.setattr(Runtime, reader, lambda *_args, **_named: wrong)
    changed = [f for f, now in read(shown)[0].items() if f not in ("took", "slowest") and now != old[0][f]]
    assert changed == [field]


def test_what_only_colours_tell_is_compared(monkeypatch: pytest.MonkeyPatch) -> None:
    shown = [{**cases(screens.QUEUED_DRAFT)[0], "ansi": screens.SUGGESTION_ANSI, "cursor": None}]
    old = read(shown)
    assert old[0]["in_colour"][0] == "yes, open it"
    monkeypatch.setattr(Runtime, "suggestion_of", lambda *_args: None)
    assert report(shown, old, read(shown), every=False) == 1


def test_a_prompt_that_says_something_else_after_a_resize_is_told() -> None:
    shown = cases(screens.PERMISSION)
    old = read(shown)
    # What it asks about is not known until it is drawn again: here, as if it were.
    old = [{**r, **{f: old[0][f] for f in ("tool", "detail")}} for r in old]
    assert says_otherwise(shown, old) == []
    new = [{**r, "detail": "x"} if c["how"].startswith("resize") else r for c, r in zip(shown, old, strict=True)]
    assert len(says_otherwise(shown, new)) == 2 and flickers(shown, new) == []
