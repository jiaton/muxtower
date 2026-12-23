"""Claude Code writes a session's name into the last rule on the screen, under a dialog's footer: the dialog reads as
one of a session with no name does. The input box's own top rule carries the name too, and is never a dialog's end."""

import logging

import pytest
from fastapi import FastAPI

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import dialog_captures, named_captures
from tests.fakes import FakeTmux
from tests.test_quoted_permission import no_wait, pressed

__all__ = ["no_wait"]  # a fixture of every test here

NAMED = {name: text for name, text in vars(named_captures).items() if name.isupper()}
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
    return NAMED[name].rstrip().split("\n")[-1]


def unnamed(name: str) -> str:
    return NAMED[name].rstrip().removesuffix(edge(name))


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
