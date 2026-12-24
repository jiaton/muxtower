"""Where the input box is, and so where a dialog can be, is told by what is drawn, not by a number of lines."""

import pytest

from muxtower.matching import TIMED_OUT
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import dialog_captures, screens
from tests.fakes import drawn_width
from tests.screen_proof import with_draft
from tests.test_screen_proof import PERMISSION_UNDER_ECHO

RUNTIMES = load_runtimes(None)
CLAUDE = RUNTIMES["claude-code"]
ASKS = (AgentState.NEEDS_PERMISSION, AgentState.NEEDS_ANSWER, AgentState.NEEDS_TRUST, AgentState.PLAN_REVIEW)

BOXES = {
    "claude-code": screens.IDLE_BOX,
    "codex": screens.CODEX_IDLE,
    "opencode": screens.OPENCODE_IDLE,
    "antigravity": screens.AGY_READY,
}
# Claude Code's dialogs, each captured whole, which take the input box's place.
DIALOGS = {
    name: text
    for name, text in vars(dialog_captures).items()
    if name.isupper()
    and isinstance(text, str)
    and "\n" in text
    and not name.startswith("THEME_")  # the first start's: before any conversation
    and CLAUDE.classify(text, width=drawn_width(text)).state in ASKS
}


def echoed(dialog: str, message: str) -> str:
    """`dialog` in a conversation whose message to the agent is right under a rule, as an input box is."""
    return f"{'─' * drawn_width(dialog)}\n❯ {message}\n\n● Bash(rm -rf build/)\n\n{dialog}"


@pytest.mark.parametrize("height", [1, 3, 12, 30, 80])
@pytest.mark.parametrize("runtime", BOXES)
def test_the_box_is_found_however_tall_its_draft(runtime: str, height: int) -> None:
    agent, screen = RUNTIMES[runtime], BOXES[runtime]
    drafted = with_draft(agent, screen, height)
    assert drafted is not None
    assert isinstance(agent.box_at(drafted.rstrip().splitlines()), int)
    assert agent.classify(drafted).state == agent.classify(screen).state


@pytest.mark.parametrize("width", [45, 60, 100, None])
def test_a_permission_under_an_echoed_message_is_never_idle_while_the_pane_is_resized(width: int | None) -> None:
    """A held message would be typed into it."""
    assert CLAUDE.classify(PERMISSION_UNDER_ECHO, width=width).state in ASKS


@pytest.mark.parametrize("answers", range(1, 12))
def test_no_dialog_is_seen_when_the_box_s_lower_edge_runs_out_of_time_at_any_look(
    answers: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seen once, then out of time: nothing is thrown, and what is quoted above the box is no dialog."""
    runtime = load_runtimes(None)["claude-code"]
    assert runtime.layout is not None and runtime.layout.closing is not None
    real, looks = runtime.layout.closing.bounded.match, iter(range(1, 10_000))
    monkeypatch.setattr(
        runtime.layout.closing.bounded, "match", lambda text: TIMED_OUT if next(looks) > answers else real(text)
    )
    found = runtime.classify(screens.IDLE_QUOTING_DIALOG)
    assert found.state not in ASKS and not found.options


def test_the_box_is_not_known_when_only_its_lower_edge_runs_out_of_time(monkeypatch: pytest.MonkeyPatch) -> None:
    layout = load_runtimes(None)["claude-code"].layout
    assert layout is not None and layout.closing is not None
    lines = layout.plain(screens.IDLE_BOX.rstrip().splitlines())
    at = layout.block(lines)
    monkeypatch.setattr(layout, "block", lambda _: at)
    monkeypatch.setattr(layout.closing.bounded, "match", lambda _: TIMED_OUT)
    assert layout.read(lines).composer is None
    assert layout.box(lines) is TIMED_OUT


def test_a_draft_that_quotes_a_dialog_is_none_while_its_lower_edge_is_not_drawn() -> None:
    """Its other lines are indented, and so is what it quotes: nothing in it was said by the agent."""
    for dialog in (PERMISSION_UNDER_ECHO.split("\n\n", 2)[2], screens.PERMISSION):
        quoted = "\n".join(f"  {line}" if line else line for line in f"● Look\n\n{dialog}".splitlines())
        draft = f"● Done.\n\n{'─' * 60}\n❯ see this:\n{quoted}\n"
        found = CLAUDE.classify(draft, width=60)
        assert found.state not in ASKS and not found.options


@pytest.mark.parametrize("message", ["clean the build dir", "clean the build dir\n  and the cache, then\n  say so"])
@pytest.mark.parametrize("name", DIALOGS)
def test_a_dialog_under_an_echoed_message_is_read_as_without_it(name: str, message: str) -> None:
    dialog = DIALOGS[name]
    width = drawn_width(dialog)
    alone, found = CLAUDE.classify(dialog, width=width), CLAUDE.classify(echoed(dialog, message), width=width)
    assert (found.state, found.options, found.detail) == (alone.state, alone.options, alone.detail)
