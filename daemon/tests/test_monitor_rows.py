"""What stands under an agent's input box is read from the pane's rows as they stand: in a pane that was resized tmux
may join the rule and the box into one line, and then no box is found. Made-up data only."""

import subprocess
import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.infra.tmux import TmuxCli
from muxtower.runtimes.goes_on import Lines
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Runtime, load_runtimes
from muxtower.terminal.ports import PaneRef
from tests import screens
from tests.fakes import FakeTmux
from tests.test_first_message import Started
from tests.test_limit_waits import SINCE, Limited, soon
from tests.test_limit_waits import one as one  # noqa: PLC0414 - a fixture

HELPER = "  ⏵⏵ auto mode on · 1 local agent · ↓ to manage"
SHELL = "  ⏵⏵ auto mode on · 1 shell · ↓ to manage"
MODES = "  ⏵⏵ auto mode on (shift+tab to cycle)"
GOES_ON = "  Usage limit reached · limit resets {0}\n  Continuing automatically at {0} · esc to cancel"
SAID = "● " + "A made-up sentence that is longer than any of these panes. " * 4


def pane(under: str, width: int = 110) -> tuple[str, str]:
    """The same screen as tmux joins it, its long sentence one line, and its rows as they stand."""
    rule = "─" * width
    box = f"\n\n{rule}\n❯ \n{rule}\n{under}"
    return SAID + box, "\n".join(textwrap.wrap(SAID, width, drop_whitespace=False)) + box


def glued(joined: str) -> str:
    """Resized: the rule and the box under it come as one line."""
    assert joined.count("─\n❯") == 1
    return joined.replace("─\n❯", "─❯")


@pytest.mark.parametrize(("bar", "runs"), [(HELPER, ["1 local agent"]), (SHELL, ["1 shell"]), (MODES, [])])
def test_what_runs_is_told_in_a_resized_pane_too(app: FastAPI, tmux: FakeTmux, bar: str, runs: list[str]) -> None:
    session = Started(app, tmux, images=[])
    joined, rows = pane(bar)
    session.pane.rows = rows
    session.shows(glued(joined))
    assert session.view()["background_tasks"] == runs


def test_its_lines_that_it_goes_on_are_read_in_a_resized_pane_too(one: Limited) -> None:  # noqa: F811
    one.fails()
    said, at = soon()
    joined, one.pane.rows = pane(GOES_ON.format(said) + "\n" + MODES)
    one.shows(glued(joined))
    assert (one.wait, one.until) == ("waits", at)


def test_what_state_it_is_in_is_still_read_from_the_joined_lines(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sentence tmux wrapped is found whole only there."""
    session = Started(app, tmux, images=[])
    joined, rows = pane(SHELL, 56)
    session.pane.rows = rows
    asked: list[str] = []
    classify = Runtime.classify

    def noted(self: Runtime, screen: str, **more: Any) -> Any:
        asked.append(screen)
        return classify(self, screen, **more)

    monkeypatch.setattr(Runtime, "classify", noted)
    session.shows(joined)
    screen = app.state.sessions.live_of(session.id).screen
    assert set(asked) == {joined} and screen.text == joined
    assert screen.classification.state == AgentState.IDLE and session.view()["background_tasks"] == ["1 shell"]


READERS = [name for name, r in load_runtimes(None).items() if r.background_task_patterns or r.reads_goes_on]


def test_who_reads_what_stands_under_the_box() -> None:
    assert READERS == ["claude-code"]


@pytest.mark.parametrize("width", [56, 70, 120])
@pytest.mark.parametrize("under", [HELPER, SHELL, MODES, GOES_ON.format("11:10pm") + "\n" + MODES])
@pytest.mark.parametrize("name", READERS)
def test_never_resized_both_ways_give_the_same_answers(name: str, under: str, width: int) -> None:
    runtime = load_runtimes(None)[name]
    joined, rows = pane(under, width)
    assert joined != rows
    assert runtime.background_tasks_of(rows) == runtime.background_tasks_of(joined)
    assert runtime.goes_on(rows, SINCE, width) == runtime.goes_on(joined, SINCE, width)


def test_a_capture_that_failed_changes_nothing(app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch) -> None:
    """It is none that says that nothing runs."""
    session = Started(app, tmux, images=[])
    session.shows(pane(HELPER)[0])
    monkeypatch.setattr(tmux, "capture_rows", lambda _: None)
    session.shows(pane(MODES)[0])
    assert session.view()["background_tasks"] == ["1 local agent"]


ROWS, JOINED = "a long \nline\nb\n\n", "a long line\nb\n\n"  # four rows, of which tmux joins two
ODD = {
    "nothing": "",
    "its sizes alone": "7 1 4\n",
    "the rows alone": "7 1 4\n" + ROWS,
    "no height": "7 1 \n" + ROWS + JOINED,
    "no number": "7 1 high\n" + ROWS + JOINED,
    "no row at all": "7 1 0\n" + ROWS + JOINED,
    "more lines than two such screens have": "7 1 4\n" + "x\n" * 9,
}
AS_BEFORE = ("a long line\nb", "a long line\nb", 7, True)


class Answers(TmuxCli):
    """A tmux that says `both` when asked for both, and for the joined text alone what it always did (None: gone)."""

    def __init__(self, both: str, sized: str | None = JOINED + "7 1\n", code: int = 0) -> None:
        super().__init__()
        self.both, self.sized, self.code = both, sized, code

    def _run(self, socket: str, *args: str, **_: Any) -> "subprocess.CompletedProcess[str]":
        if args.count("capture-pane") == 2:
            return subprocess.CompletedProcess([], self.code, self.both, "")
        return subprocess.CompletedProcess([], int(self.sized is None), self.sized or "", "")

    def read(self) -> tuple[str, str, int | None, bool | None] | None:
        return self.capture_rows(PaneRef("none", "%0"))


def test_the_two_are_told_apart_by_how_high_the_pane_is() -> None:
    both = ("a long line\nb", "a long \nline\nb", 7, True)
    assert Answers("7 1 4\n" + ROWS + JOINED).read() == both
    assert Answers("7  4\n" + ROWS + JOINED).read() == (*both[:3], None)


def test_a_last_row_without_its_line_end_is_read_whole() -> None:
    """tmux up to 3.0a, where the last visible row wraps."""
    assert Answers("3 1 2\none\ntwo\none\ntwo").read() == ("one\ntwo", "one\ntwo", 3, True)
    assert Answers("3 1 2\none\ntwo\nonetwo").read() == ("onetwo", "one\ntwo", 3, True)


@pytest.mark.parametrize("said", ODD.values(), ids=ODD)
def test_what_cannot_be_told_apart_is_read_as_before(said: str) -> None:
    assert Answers(said).read() == AS_BEFORE
    assert Answers(said, sized=None).read() is None  # gone meanwhile


def test_a_pane_that_is_gone_is_a_failed_capture() -> None:
    assert Answers("7 1 4\n" + ROWS + JOINED, code=1).read() is None


def test_where_they_are_never_told_apart_a_session_still_moves_on(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = Started(app, tmux, images=[])
    odd = Answers("another word\n")
    monkeypatch.setattr(tmux, "capture_rows", lambda _: odd.read())
    for shown, state in ((screens.BUSY_BOX, AgentState.BUSY), (screens.IDLE_BOX, AgentState.IDLE)):
        odd.sized = f"{shown}\n110 1\n"
        session.shows(shown)
        assert app.state.sessions.live_of(session.id).screen.classification.state == state
    odd.sized = f"{pane(SHELL)[0]}\n110 1\n"
    session.shows(shown)
    assert session.view()["background_tasks"] == ["1 shell"]


def narrowed(under: str) -> tuple[str, str]:
    """Made narrower a moment ago, its agent has not drawn since: each rule is two rows, the second too short to be read
    as one, and whole where joined."""
    joined = pane(under, 105)[0]
    return joined, "\n".join(line[at : at + 100] for line in joined.split("\n") for at in range(0, len(line) or 1, 100))


def test_just_made_narrower_both_are_still_told(one: Limited) -> None:  # noqa: F811
    said, at = soon()
    joined, rows = narrowed(GOES_ON.format(said) + "\n" + HELPER)
    claude = load_runtimes(None)["claude-code"]
    assert claude.background_tasks_of(rows) == [] and claude.goes_on(rows, SINCE, 100).lines is Lines.UNKNOWN
    one.fails()
    one.pane.rows = rows
    one.shows(joined)
    assert (one.wait, one.until) == ("waits", at)
    assert one.live.background_tasks == ["1 local agent"]


@pytest.mark.parametrize("how", [pane, narrowed])
def test_a_helper_that_ended_is_gone_at_the_next_look(
    app: FastAPI, tmux: FakeTmux, how: Callable[[str], tuple[str, str]]
) -> None:
    session = Started(app, tmux, images=[])
    for bar, runs in ((HELPER, ["1 local agent"]), (MODES, [])):
        joined, session.pane.rows = how(bar)
        session.shows(joined)
        assert session.view()["background_tasks"] == runs


def test_the_kept_panes_are_found_by_their_rows() -> None:
    """Captures of a real tmux after resizes (`resumed_panes.json`)."""
    from tests.test_limit_resume import AT_REST, PANES

    claude = load_runtimes(None)["claude-code"]
    for kept in PANES:
        [bar] = [line for line in kept["rows"] if line.startswith(AT_REST)]
        rows = "\n".join(kept["rows"]).replace(bar, "  1 shell · ↓ to manage")
        assert claude.background_tasks_of(rows) == ["1 shell"], kept["width"]


def test_nothing_else_looks_at_the_two_at_once() -> None:
    """One capture a pane and look: the monitor's alone asks for both."""
    source = Path(__file__).parents[1] / "src" / "muxtower"
    users = [str(f.relative_to(source)) for f in sorted(source.rglob("*.py")) if ".capture_rows(" in f.read_text()]
    assert users == ["sessions/monitor.py"]
