"""A footer that a narrow pane wraps, over however many rows, reads as it does on one row (`Interaction.joined`): the
dialog keeps its rule and its choices. Nothing else is joined to it. The captures' words are made up."""

import textwrap

import pytest

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Classification, load_runtimes
from tests import dialog_captures, screens
from tests.fakes import drawn_width
from tests.screen_proof import redrawn

CLAUDE = load_runtimes(None)["claude-code"]
WIDTHS = range(30, 46)
BODY = {
    "permission": " Bash command\n\n   make a-made-up-target\n\n Do you want to proceed?\n ❯ 1. Yes\n   2. No\n",
    "question": " ☐ Store\n\nWhich one do we use?\n\n❯ 1. Postgres\n     Shared\n  2. SQLite\n     Local\n",
    "menu": " Made-up menu\n\n ❯ 1. One\n   2. Two\n",
    "panel": " Made-up panel\n\n   Some words here\n",
}
FOOTERS = {
    "permission": [
        "Esc to cancel · Tab to amend · ctrl+e to explain",
        "Esc to cancel · Tab to amend · ctrl+x r to report unwanted prompt",
        "Tab to amend · ctrl+x r to report unwanted prompt · Esc to cancel",
        "Esc to cancel · Tab to amend · ctrl+y to do a made-up thing here",  # a hint not known yet
    ],
    "question": [
        "Enter to select · ↑/↓ to navigate · Esc to cancel",
        "Enter to select · ↑/↓ to navigate · n to add notes · Esc to cancel",
        "Enter to select · Tab/Arrow keys to navigate · ctrl+g to edit in nano · Esc to cancel",
    ],
    "menu": [
        "Enter to confirm · Esc to cancel",
        "↑/↓ to navigate · ←/→ to switch · Space to toggle · Esc to cancel",
    ],
    "panel": ["Ctrl+A to show all projects · Ctrl+B to only show current branch · Esc to close"],
}
CASES = [pytest.param(kind, foot, id=f"{kind}, {foot}") for kind, foots in FOOTERS.items() for foot in foots]


def _rows(foot: str, width: int) -> list[str]:
    return textwrap.wrap(foot, width, initial_indent=" ", subsequent_indent=" ", break_on_hyphens=False)


def _screen(kind: str, rows: list[str], width: int, under: str = "") -> str:
    return "\n".join(["● Working on it.", "", "─" * width, BODY[kind], *rows]) + f"\n{under}"


def _read(found: Classification) -> tuple[AgentState, str | None, list[str], bool]:
    return found.state, found.rule, [option.key for option in found.options], found.live_choices


def test_the_footers_here_take_three_rows_somewhere() -> None:
    three = {(kind, foot) for kind, foots in FOOTERS.items() for foot in foots if len(_rows(foot, 30)) >= 3}
    assert {kind for kind, _ in three} == set(FOOTERS)


STATUS = "  ⏵⏵ auto mode on (shift+tab…\n"  # as Claude Code cuts it


@pytest.mark.parametrize("margin", [0, 1])
@pytest.mark.parametrize("under", ["", STATUS])
@pytest.mark.parametrize(("kind", "foot"), CASES)
def test_a_wrapped_footer_reads_as_on_one_row(kind: str, foot: str, under: str, margin: int) -> None:
    """`margin`: cells its words leave free on the right."""
    wide = _read(CLAUDE.classify(_screen(kind, [f" {foot}"], 120, under), width=120))
    assert wide[0] in (AgentState.NEEDS_PERMISSION, AgentState.NEEDS_ANSWER)
    for width in WIDTHS:
        rows = _rows(foot, width - margin)
        assert _read(CLAUDE.classify(_screen(kind, rows, width, under), width=width)) == wide, (width, rows)


@pytest.mark.parametrize("margin", [2, 3, 6])
@pytest.mark.parametrize(("kind", "foot"), CASES)
def test_one_wrapped_with_room_left_never_offers_other_choices(kind: str, foot: str, margin: int) -> None:
    """Broken after what could be a whole hint, with room for its next word: it may as well be words under the footer.
    Then it is not put together, and no choices are read."""
    wide = _read(CLAUDE.classify(_screen(kind, [f" {foot}"], 120), width=120))
    for width in WIDTHS:
        rows = _rows(foot, width - margin)
        found = CLAUDE.classify(_screen(kind, rows, width), width=width)
        none = found.options == [] and found.state != AgentState.NEEDS_PERMISSION
        assert _read(found) == wide or none, (width, rows, found.rule)


@pytest.mark.parametrize("under", [" Say yes\n", "\n Say yes\n", " and Esc to run\n"])
@pytest.mark.parametrize(("kind", "foot"), [case for case in CASES if case.values[0] != "panel"])
def test_words_under_it_still_take_the_choices_away(kind: str, foot: str, under: str) -> None:
    """But for words right under a last row full to the pane's edge, whose hint could go on: those look like its own."""
    for width in WIDTHS:
        rows = _rows(foot, width)
        if under[0] != "\n" and not foot.endswith("to cancel") and len(rows[-1]) + 1 + len(under.split()[0]) >= width:
            continue
        found = CLAUDE.classify(_screen(kind, rows, width, under), width=width)
        assert found.options == [] and found.state != AgentState.NEEDS_PERMISSION, (width, rows)


@pytest.mark.parametrize(("kind", "foot"), CASES)
def test_one_quoted_above_the_input_box_is_none(kind: str, foot: str) -> None:
    for width in WIDTHS:
        rule = "─" * width
        quoted = textwrap.indent(_screen(kind, _rows(foot, width - 2), width - 2), "  ")
        found = CLAUDE.classify(f"● It shows:\n\n{quoted}\n{rule}\n❯ \n{rule}\n  ⏵⏵ auto mode on\n", width=width)
        assert (found.state, found.options) == (AgentState.IDLE, []), width


def _samples() -> dict[str, tuple[str, int]]:
    """Each Claude Code sample of a dialog whose footer is on one row, and which line that is."""
    found: dict[str, tuple[str, int]] = {}
    for module in (screens, dialog_captures):
        for name, text in vars(module).items():
            if not (name.isupper() and isinstance(text, str) and "\n" in text) or name.startswith(("CODEX", "AGY")):
                continue
            feet = [n for n, line in enumerate(text.split("\n")) if CLAUDE.interaction.is_footer(line)]
            asks = CLAUDE.classify(text, width=drawn_width(text)).state in (
                AgentState.NEEDS_ANSWER, AgentState.NEEDS_PERMISSION, AgentState.NEEDS_TRUST,
            )  # fmt: skip
            lines = text.split("\n")
            whole = feet and CLAUDE.interaction.joined(lines, lambda _: False) == lines
            above = lines[feet[-1] - 1] if feet else ""
            if asks and whole and not above.strip():
                found[name] = text, feet[-1]
    return found


SAMPLES = _samples()


def test_there_are_samples() -> None:
    assert len(SAMPLES) > 30 and "MCP_TRUST" in SAMPLES


@pytest.mark.parametrize("name", SAMPLES)
def test_each_sample_reads_the_same_with_its_footer_wrapped(name: str) -> None:
    """At each width against the same screen with its footer left on one row: what else a narrow pane does to a dialog
    (its title or its columns wrapped) is not told here."""
    text, foot = SAMPLES[name]
    lines = text.split("\n")
    for width in WIDTHS:
        if width >= drawn_width(text):
            continue
        above = redrawn("\n".join(lines[:foot]), width).split("\n")
        under = [line[:width] for line in lines[foot + 1 :]]  # the status bar, cut as Claude Code does
        wrapped = [*above, *redrawn(lines[foot], width).split("\n"), *under]
        one_row = [*above, lines[foot], *under]
        said = [_read(CLAUDE.classify("\n".join(shown), width=width)) for shown in (wrapped, one_row)]
        assert said[0] == said[1], width


@pytest.mark.parametrize("name", ["codex", "antigravity", "opencode"])
def test_a_runtime_that_declares_no_hints_joins_nothing(name: str) -> None:
    lines = [" Enter to confirm · Esc to", " cancel"]
    runtime = next(rt for key, rt in load_runtimes(None).items() if key.startswith(name))
    assert runtime.interaction.joined(lines, lambda _: False) == lines
