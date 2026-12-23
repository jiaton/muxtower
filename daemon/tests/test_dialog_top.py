"""Where a dialog opens (`Layout.dialog_top`): its own frame, across the whole pane, or not known."""

import re

import pytest

from muxtower.runtimes.spec import load_runtimes
from tests import dialog_captures as captures
from tests import screens
from tests.screen_proof import width_of
from tests.test_screen_proof import PERMISSION_UNDER_ECHO

CLAUDE = load_runtimes(None)["claude-code"]


def top_of(screen: str, width: int | None) -> int | None:
    assert CLAUDE.layout is not None
    lines = screen.rstrip().splitlines()
    return CLAUDE.layout.dialog_top(lines, width, lambda line: re.match(r"[ \t]*❯[ \t]*\d+\.[ \t]", line) is not None)


def under(screen: str, width: int) -> str | None:
    top = top_of(screen, width)
    return None if top is None else screen.splitlines()[top + 1].strip()


@pytest.mark.parametrize(
    ("screen", "width", "title"),
    [
        (captures.BASH, 100, "Bash command"),
        (captures.WRITE, 100, "Create file"),
        (captures.QUESTION_PHONE, 45, "Ask  Pick 1   Pick 2   Submit"),
        (captures.TICKS_PHONE, 45, "Ask · Pick 1"),
        (PERMISSION_UNDER_ECHO, 60, "Bash command"),  # the rule over the echoed message is the conversation's
    ],
)
def test_a_dialog_opens_with_its_own_frame_whatever_it_quotes(screen: str, width: int, title: str) -> None:
    assert under(screen, width) == title


@pytest.mark.parametrize(
    "screen", [captures.BASH_PHONE, captures.BASH_TALL_PHONE, captures.WRITE_PHONE, captures.WRITE_TALL_PHONE]
)
def test_a_top_off_the_screen_is_not_known_though_a_frame_is_quoted(screen: str) -> None:
    assert top_of(screen, 45) is None


def test_another_width_or_none_is_not_known() -> None:
    assert top_of(captures.BASH, None) is None
    assert top_of(captures.BASH, 80) is None  # resized, not drawn again
    cut = captures.BASH.replace("─" * 100, "─" * 20)  # its first part wrapped off the pane
    assert top_of(cut, 80) is None


def test_two_frames_are_never_a_pick() -> None:
    wide = width_of(screens.PERMISSION)
    twice = screens.PERMISSION.replace(" Do you want", "─" * wide + "\n Do you want")
    assert top_of(screens.PERMISSION, wide) == 1
    assert top_of(twice, wide) is None


def test_a_frame_the_conversation_went_on_under_is_no_dialogs() -> None:
    wide = width_of(screens.PERMISSION)
    assert top_of(screens.PERMISSION + "  Removed the build directory\n", wide) == 1
    assert top_of(screens.PERMISSION + "● Removed the build directory\n", wide) is None


def test_a_cursor_on_a_choice_at_the_left_edge_is_no_message() -> None:
    assert top_of("─" * 40 + "\n Pick one\n❯ 1. Red\n  2. Blue\n", 40) == 0


def test_a_frame_wrapped_by_a_narrower_pane_opens_it_only_while_its_first_part_shows() -> None:
    """Between a resize and the redraw: tmux wraps the old frame, and its first part can leave the top of the pane."""
    [frame] = [line for line in screens.PERMISSION.split("\n") if line and not line.strip("─")]
    below = screens.PERMISSION.split(frame + "\n", 1)[1]
    narrow = len(frame) - 10
    wrapped = f"{frame[:narrow]}\n{frame[narrow:]}\n{below}"
    whole, cut = CLAUDE.classify(wrapped, width=narrow), CLAUDE.classify(wrapped.split("\n", 1)[1], width=narrow)
    assert (whole.part, cut.part, cut.detail) == (False, True, None)
    assert "rm -rf build/" in (whole.detail or "")
    assert whole.options == cut.options and len(cut.options) == 3
