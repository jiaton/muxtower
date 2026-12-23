"""Real dialogs that hold a made-up one (`dialog_captures.py`): the choices are the dialog's own, never the ones it
quotes, however short the pane; and a reply quoting one is no dialog."""

import pytest

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import dialog_captures as captures
from tests import screens
from tests.fakes import drawn_width
from tests.screen_proof import redrawn

CLAUDE = load_runtimes(None)["claude-code"]
BASH = ["Yes", "Yes, and always allow access to", "Yes, and switch to auto mode", "No"]
WRITE = ["Yes", "Yes, and switch to accept edits", "No"]


@pytest.mark.parametrize(
    ("screen", "labels"),
    [
        (captures.BASH, BASH),
        (captures.BASH_PHONE, BASH),
        (captures.BASH_TALL, BASH),
        (captures.BASH_TALL_PHONE, BASH),
        (captures.WRITE, WRITE),
        (captures.WRITE_PHONE, WRITE),
        (captures.WRITE_TALL_PHONE, WRITE),
    ],
)
def test_a_permission_offers_its_own_choices_not_the_quoted_ones(screen: str, labels: list[str]) -> None:
    found = CLAUDE.classify(screen)
    assert found.state == AgentState.NEEDS_PERMISSION
    assert [o.key for o in found.options] == [str(n) for n in range(1, len(labels) + 1)]
    assert all(o.label.startswith(label) for o, label in zip(found.options, labels, strict=True))
    assert CLAUDE.choose_option(found.state, found.options) == "1"


@pytest.mark.parametrize(
    "screen", [captures.BASH_PHONE, captures.BASH_TALL_PHONE, captures.WRITE_PHONE, captures.WRITE_TALL_PHONE]
)
def test_a_permission_whose_top_is_off_the_screen_says_no_detail_of_the_screens(screen: str) -> None:
    found = CLAUDE.classify(screen, width=45)
    assert (found.part, found.detail) == (True, None)


@pytest.mark.parametrize("screen", [captures.QUESTION_PHONE, captures.TICKS_PHONE])
def test_a_question_on_a_phone_keeps_every_choice(screen: str) -> None:
    found = CLAUDE.classify(screen)
    assert found.state == AgentState.NEEDS_ANSWER
    assert "Type something else" in found.options[3].label


@pytest.mark.parametrize("screen", [captures.REPLY, captures.REPLY_PHONE])
def test_a_reply_quoting_a_dialog_is_none(screen: str) -> None:
    found = CLAUDE.classify(screen)
    assert (found.state, found.options) == (AgentState.IDLE, [])


NOTES = f"""\
● Bash(cat notes.md)

{"─" * 60}
 Release notes

 The dialog used to ask:
 ❯ 1. Yes
   2. No, and say why

 It now asks nothing.

 Enter to continue · Esc to cancel
"""


def test_a_list_a_dialog_quotes_is_not_offered() -> None:
    found = CLAUDE.classify(NOTES, width=60)
    assert (found.state, found.detail, found.options) == (AgentState.NEEDS_ANSWER, "Release notes", [])
    own = CLAUDE.classify(NOTES.replace(" It now asks nothing.\n\n", ""), width=60)
    assert [o.label for o in own.options] == ["Yes", "No, and say why"]


@pytest.mark.parametrize(
    ("screen", "count", "narrowest"),
    [(screens.FIRST_THEME, 7, 45), (screens.DIALOG_MODEL, 3, 45), (screens.DIALOG_MCP, 2, 60)],
)
def test_what_a_dialog_draws_under_its_own_list_keeps_it(screen: str, count: int, narrowest: int) -> None:
    assert len(CLAUDE.classify(screen, width=drawn_width(screen)).options) == count
    for width in (narrowest, 80):  # its lines wrap
        assert len(CLAUDE.classify(redrawn(screen, width), width=width).options) == count, width
