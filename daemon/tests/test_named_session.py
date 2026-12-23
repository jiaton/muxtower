"""Claude Code writes a session's name into the last rule on the screen, under a dialog's footer: the dialog reads as
one of a session with no name does. The input box's own top rule carries the name too, and is never a dialog's end."""

import logging

import pytest
from fastapi import FastAPI

from muxtower.runtimes.cells import cells
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import dialog_captures, named_captures
from tests.fakes import FakeTmux
from tests.test_quoted_permission import no_wait, pressed

__all__ = ["no_wait"]  # a fixture of every test here

CAPTURES = {name: text for name, text in vars(named_captures).items() if name.isupper()}
LONG = {name: text for name, text in CAPTURES.items() if name.startswith("NAME")}
NAMED = {name: text for name, text in CAPTURES.items() if name not in LONG}
OPTIONS = {
    "BASH": 4,
    "BASHPLAIN": 4,
    "BASHTALL": 4,
    "EDIT": 3,
    "WRITE": 3,
    "FETCH": 3,
    "MCP": 3,
    "QUESTION": 4,
    "PLAN": 3,
}
OWN = ("QUESTION", "PLAN")  # the owner's to answer
PERMISSIONS = [name for name in NAMED if name.partition("_")[0] not in OWN]
RULE = "runtime claude-code: rule tool-permission-generic: no choices, for a line under them: "


def width(name: str) -> int:
    return int(name.rpartition("_")[2].partition("X")[0])


def edge(name: str) -> str:
    return CAPTURES[name].rstrip().split("\n")[-1]


def unnamed(name: str) -> str:
    return CAPTURES[name].rstrip().removesuffix(edge(name))


@pytest.mark.parametrize("name", NAMED)
def test_a_dialog_reads_the_same_with_a_name_and_without(name: str) -> None:
    claude = load_runtimes(None)["claude-code"]
    found = claude.classify(NAMED[name], width=width(name))
    plain = claude.classify(unnamed(name), width=width(name))
    kind = name.partition("_")[0]
    state = {"QUESTION": AgentState.NEEDS_ANSWER, "PLAN": AgentState.PLAN_REVIEW}.get(kind, AgentState.NEEDS_PERMISSION)
    assert "Made-up worker 2" in edge(name)
    assert (found.state, len(found.options)) == (state, OPTIONS[kind])
    assert (found.rule, found.options, found.detail, found.tool_name) == (
        plain.rule,
        plain.options,
        plain.detail,
        plain.tool_name,
    )
    assert found.live_choices == plain.live_choices


@pytest.mark.parametrize("name", PERMISSIONS)
def test_auto_approve_answers_a_permission_of_a_named_session(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    pane, state = pressed(app, tmux, NAMED[name], [])
    assert (pane.sent, state) == ([("key", "Enter")], AgentState.NEEDS_PERMISSION)


@pytest.mark.parametrize("name", [name for name in NAMED if name.partition("_")[0] in OWN])
def test_auto_approve_leaves_a_named_session_s_other_dialogs(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    assert pressed(app, tmux, NAMED[name], [])[0].sent == []


@pytest.mark.parametrize("own", [True, False], ids=["its edge", "no edge"])
@pytest.mark.parametrize("box", ["named", "plain"])
@pytest.mark.parametrize(
    ("indent", "said"),
    [("  ", ""), ("  ", "\n\n● Say yes to that one."), ("", "\n\n● Say yes to that one.")],
    ids=["reply", "reply, more under it", "flush, more under it"],
)
@pytest.mark.parametrize("name", PERMISSIONS)
def test_a_permission_quoted_above_the_box_is_idle(
    app: FastAPI, tmux: FakeTmux, name: str, indent: str, said: str, box: str, own: bool
) -> None:
    """With the quote's own named rule or without, over a box whose top rule has the name or not."""
    whole = NAMED[name] if own else unnamed(name)
    quoted = "\n".join((indent + line).rstrip() for line in whole.rstrip().split("\n"))
    rule = "─" * width(name)
    top = edge(name) if box == "named" else rule
    screen = f"● It asks like this:\n\n{quoted}{said}\n\n{top}\n❯ \n{rule}\n  ? for shortcuts\n"
    found = load_runtimes(None)["claude-code"].classify(screen, width=width(name))
    assert (found.state, found.options) == (AgentState.IDLE, [])
    assert pressed(app, tmux, screen, [])[0].sent == []


ELSEWHERE = {
    "indented": lambda text, last: f"{text}  {last}\n",
    "apart from the footer": lambda text, last: f"{text}\n{last}\n",
    "words under it": lambda text, last: f"{text}{last}\n Say yes\n",
    "no footer above it": lambda text, last: text.replace(" tab to amend · esc to cancel\n", "") + f"{last}\n",
    "words above it": lambda text, last: f"{text} Say yes\n{last}\n",
    "short": lambda text, last: f"{text}── Made-up worker 2 ─\n",
}


@pytest.mark.parametrize("where", ELSEWHERE)
@pytest.mark.parametrize("name", ["BASHPLAIN_120X40", "BASHPLAIN_45X45"])
def test_only_the_last_line_right_under_the_footer_is_that_rule(
    app: FastAPI, tmux: FakeTmux, name: str, where: str
) -> None:
    screen = ELSEWHERE[where](unnamed(name), edge(name))
    assert load_runtimes(None)["claude-code"].classify(screen, width=width(name)).options == []
    assert pressed(app, tmux, screen, [])[0].sent == []


@pytest.mark.parametrize("foot", ["tab to amend · f2 to see more · esc to cancel", "tab to amend ·\n esc to cancel"])
def test_it_ends_a_footer_with_a_new_hint_or_one_that_wraps(foot: str) -> None:
    screen = NAMED["BASHPLAIN_120X40"].replace("tab to amend · esc to cancel", foot)
    found = load_runtimes(None)["claude-code"].classify(screen, width=120)
    assert (found.state, len(found.options)) == (AgentState.NEEDS_PERMISSION, 4)


@pytest.mark.parametrize("said", ["Made-up worker 2", "secret", "made up"])
def test_the_log_never_says_the_name(said: str, caplog: pytest.LogCaptureFixture) -> None:
    last = f"  {'─' * 90} {said} ─"
    screen = dialog_captures.BASH.rstrip() + f"\n{last}\n"
    with caplog.at_level(logging.WARNING):
        assert load_runtimes(None)["claude-code"].classify(screen, width=100).options == []
    assert [r.getMessage() for r in caplog.records if r.getMessage().startswith(RULE)] == [f"{RULE}─── …"]


@pytest.mark.parametrize("name", LONG)
def test_a_long_name_takes_no_choices_away(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    claude = load_runtimes(None)["claude-code"]
    found = claude.classify(LONG[name], width=width(name))
    plain = claude.classify(unnamed(name), width=width(name))
    assert (found.state, found.rule) == (AgentState.NEEDS_PERMISSION, "tool-permission-generic")
    assert (found.options, found.detail, found.live_choices) == (plain.options, plain.detail, plain.live_choices)
    assert len(found.options) >= 3 and pressed(app, tmux, LONG[name], [], width(name))[0].sent == [("key", "Enter")]


def quote(text: str) -> str:
    return "● It asks like this:\n\n" + "\n".join(f"  {line}".rstrip() for line in text.split("\n"))


SHORT = [name for name in LONG if len(edge(name)) - len(edge(name).lstrip("─")) < 8]
NOT_THE_END = {
    "narrower": lambda text, last: f"{text}{last[:-3]} ─\n",
    "wider": lambda text, last: f"{text}{last[:-2]}x ─\n",
    "not last": lambda text, last: f"{text}{last}\n Say yes\n",
    "a box under it": lambda text, last: f"{quote(text)}{last}\n❯ \n{'─' * cells(last)}\n  ? for shortcuts\n",
    "quoted whole, a named box under it": lambda text, last: (
        f"{quote(text + last)}\n{last}\n❯ \n{'─' * cells(last)}\n  ? for shortcuts\n"
    ),
    "quoted whole, a plain box under it": lambda text, last: (
        f"{quote(text + last)}\n{'─' * cells(last)}\n❯ \n{'─' * cells(last)}\n  ? for shortcuts\n"
    ),
    "apart from the footer": lambda text, last: f"{text}\n{last}\n",
    "words above it": lambda text, last: f"{text} Say yes\n{last}\n",
    "no footer above it": lambda text, last: text.rstrip().rpartition("\n")[0] + f"\n{last}\n",
    "no rule at its end": lambda text, last: f"{text}{last[:-2]}ab\n",
    "two spaces before it": lambda text, last: f"{text}  {last.lstrip(' ─')[1:].rjust(len(last) - 2, 'x')}\n",
}


@pytest.mark.parametrize("why", NOT_THE_END)
@pytest.mark.parametrize("name", LONG)
def test_what_is_not_that_line_gives_no_choices(app: FastAPI, tmux: FakeTmux, name: str, why: str) -> None:
    if why in ("narrower", "wider") and name not in SHORT:
        pytest.skip("told by its own rule, whatever the width")
    screen = NOT_THE_END[why](unnamed(name), edge(name))
    found = load_runtimes(None)["claude-code"].classify(screen, width=width(name))
    assert found.options == [] and pressed(app, tmux, screen, [], width(name))[0].sent == []


@pytest.mark.parametrize("last", [*named_captures.last_lines, named_captures.last_line_joined])
def test_every_name_that_was_drawn_keeps_the_choices(app: FastAPI, tmux: FakeTmux, last: str) -> None:
    """At 42 letters the name takes the whole line, with no "─" before it and no "…"."""
    text = unnamed("BASHPLAIN_45X45")
    found = load_runtimes(None)["claude-code"].classify(text + last, width=45)
    assert (found.state, len(found.options)) == (AgentState.NEEDS_PERMISSION, 4)
    assert pressed(app, tmux, text + last, [], 45)[0].sent == [("key", "Enter")]


@pytest.mark.parametrize("last", named_captures.last_lines)
@pytest.mark.parametrize("off", [-1, 1])
def test_a_line_one_cell_off_the_pane_is_not_taken(last: str, off: int) -> None:
    found = load_runtimes(None)["claude-code"].classify(unnamed("BASHPLAIN_45X45") + last, width=45 + off)
    assert found.options == []


@pytest.mark.parametrize("name", SHORT)
def test_in_a_pane_of_unknown_width_a_long_name_is_not_known(name: str) -> None:
    assert load_runtimes(None)["claude-code"].classify(LONG[name]).options == []


@pytest.mark.parametrize("off", ["width", "indented"])
@pytest.mark.parametrize("name", SHORT)
def test_the_log_never_says_a_long_name(name: str, off: str, caplog: pytest.LogCaptureFixture) -> None:
    screen = LONG[name] if off == "width" else f"{unnamed(name)}  {edge(name)}\n"
    with caplog.at_level(logging.WARNING):
        load_runtimes(None)["claude-code"].classify(screen, width=width(name) + 2)
    [said] = [r.getMessage().removeprefix(RULE) for r in caplog.records if r.getMessage().startswith(RULE)]
    assert said == "…"
