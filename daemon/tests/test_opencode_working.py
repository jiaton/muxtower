"""Whether OpenCode works or waits, read off the line under its input box while its link is down (`opencode_captures`).
In a narrow pane that line is drawn in columns, its words broken ("inter", "rupt"), and an error is drawn over it."""

import pytest

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from tests.opencode_captures import SCREENS, width

OPENCODE = load_runtimes(None)["opencode"]
WORKS = [n for n in SCREENS if n.startswith(("busy-", "escaped-", "retry-"))]
# A draft that fills a short pane: neither the box's edge nor what is under it is drawn.
NO_EDGE = "wrap-45x13"
WAITS = [
    n for n in SCREENS if n.startswith(("start-", "draft-", "quoted-", "lines-", "shell-", "wrap-")) and n != NO_EDGE
]


def state(screen: str, columns: int) -> AgentState:
    return OPENCODE.classify(screen, width=columns).state


@pytest.mark.parametrize("name", WORKS)
def test_it_works_at_every_size(name: str) -> None:
    assert state(SCREENS[name], width(name)) == AgentState.BUSY


@pytest.mark.parametrize("name", WAITS)
def test_it_waits_at_every_size(name: str) -> None:
    assert state(SCREENS[name], width(name)) == AgentState.IDLE


def test_with_nothing_under_the_box_it_is_not_known() -> None:
    assert state(SCREENS[NO_EDGE], 45) == AgentState.UNKNOWN


@pytest.mark.parametrize("rows", [5, 10, 40])
def test_the_start_screen_waits_however_tall(rows: int) -> None:
    lines = SCREENS["start-100x45"].rstrip("\n").split("\n")
    under = next(i for i, line in enumerate(lines) if "ctrl+p" in line)
    taller = [*lines[: under + 1], *[""] * rows, lines[-1]]
    assert state("\n".join(taller), 100) == AgentState.IDLE


@pytest.mark.parametrize("name", WORKS)
def test_it_works_with_its_animations_off(name: str) -> None:
    """Its blocks are then "[⋯]", by its own code; not captured."""
    blocks = [i for i, line in enumerate(SCREENS[name].split("\n")) if line.lstrip()[:1] in tuple("■⬝")]
    lines = SCREENS[name].split("\n")
    line = lines[blocks[-1]]
    lines[blocks[-1]] = "   [⋯]" + line[len(line) - len(line.lstrip(" ■⬝")) :].rjust(1)
    assert state("\n".join(lines), width(name)) == AgentState.BUSY


SAID = "     ■■■■⬝⬝⬝⬝  esc interrupt\n\n     tab agents  ctrl+p commands\n     esc exit shell mode\n\n"


@pytest.mark.parametrize("name", ["quoted-100x45", "quoted-45x45", "shell-command-45x45", "start-100x45"])
def test_what_is_said_above_the_box_is_no_sign_of_work(name: str) -> None:
    assert state(SAID + SCREENS[name], width(name)) == AgentState.IDLE


@pytest.mark.parametrize("name", ["busy-100x45", "busy-45x45", "retry-60x24"])
def test_what_is_said_above_the_box_is_no_sign_of_waiting(name: str) -> None:
    assert state(SAID + SCREENS[name], width(name)) == AgentState.BUSY


def test_a_reply_that_draws_the_line_is_neither() -> None:
    assert state(SAID, 100) == AgentState.UNKNOWN


@pytest.mark.parametrize("name", ["draft-100x45", "draft-45x13"])
def test_a_draft_that_says_the_words_waits(name: str) -> None:
    screen = SCREENS[name].replace("Permission required", "esc interrupt ■⬝")
    assert screen != SCREENS[name]
    assert state(screen, width(name)) == AgentState.IDLE
