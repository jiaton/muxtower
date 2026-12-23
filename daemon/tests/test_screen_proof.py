"""The proof of a change to the screen rules (`screen_proof.py`) tells what changed; and the screens still misread."""

from typing import Any

import pytest

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import screens
from tests.screen_proof import flickers, inside, read, redrawn, report, variants, width_of, with_draft

CLAUDE = load_runtimes(None)["claude-code"]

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

# What each should read as: (state, how many choices). One that reads right must leave this list (strict).
MISREAD = [
    (PERMISSION_UNDER_ECHO, AgentState.NEEDS_PERMISSION, 3),
    (QUOTED_QUESTIONS, AgentState.IDLE, 0),
    (QUOTED_QUESTIONS_OVER_BOX, AgentState.IDLE, 0),
]


@pytest.mark.xfail(strict=True, reason="judged by a number of lines, not by where the dialog is")
@pytest.mark.parametrize(
    ("screen", "state", "options"), MISREAD, ids=["under an echo", "quoted", "quoted over the box"]
)
def test_a_screen_still_misread(screen: str, state: AgentState, options: int) -> None:
    found = CLAUDE.classify(screen)
    assert (found.state, len(found.options)) == (state, options)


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
