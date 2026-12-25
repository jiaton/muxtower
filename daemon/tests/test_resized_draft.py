"""A pane made smaller, before its agent draws it again (`resized_captures.py`): what shows is the end of the owner's
draft, the top of its box above the screen. The dialog it quotes is none, and no key goes into the draft. A real dialog
under the end of a reply looks much the same, and stays one."""

import asyncio

import pytest
from fastapi import FastAPI

from muxtower.approval.auto import AutoApprover
from muxtower.errors import BoxTaken, Conflict
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.runtimes.spec import BoxState, load_runtimes
from muxtower.sessions.models import UpdateSession
from muxtower.terminal.models import SendInput
from tests import dialog_captures, named_captures, resized_captures, screens
from tests.fakes import FakePane, FakeTmux, drawn_width

CLAUDE = load_runtimes(None)["claude-code"]
RESIZED = {k: v for k, v in vars(resized_captures).items() if k.isupper()}
RULE = "─" * 8
CALL = '● Web Search("a made-up\n  query")\n\n'  # its first line tells it from a draft, the screen's first or not
PLAIN = f"  my words\n  more words\n{'─' * 45}\n  ? for shortcuts\n"
DIALOGS = {
    k: v
    for module in (screens, dialog_captures, named_captures)
    for k, v in vars(module).items()
    if k.isupper()
    and isinstance(v, str)
    and not k.startswith(("AGY", "CODEX"))
    and CLAUDE.classify(v, width=drawn_width(v)).state in APPROVABLE_STATES
}
RULED = [k for k, v in DIALOGS.items() if any(line.startswith(RULE) for line in v.split("\n"))]


def width_of(name: str) -> int:
    return 100 if name.startswith("SHORTER") else 45


def test_the_recordings_show_no_top_of_the_box() -> None:
    assert len(RESIZED) == 12
    for name, screen in RESIZED.items():
        assert "↑" not in screen, name
        wrapped = max(len(line) for line in screen.split("\n")) > width_of(name)
        assert wrapped != name.startswith("SHORTER"), name


@pytest.mark.parametrize("name", RESIZED)
def test_the_end_of_a_draft_offers_nothing(name: str) -> None:
    screen = RESIZED[name]
    found = CLAUDE.classify(screen, width=width_of(name))
    assert (found.state, found.options) == (AgentState.IDLE, [])
    assert CLAUDE.parse_menu(screen) is None
    assert CLAUDE.box_state((screen, None)) == BoxState.TAKEN


@pytest.mark.parametrize("footer", ["Esc to cancel", "Enter to confirm · Esc to cancel", "ctrl+g to edit in Vim"])
@pytest.mark.parametrize("name", RESIZED)
def test_nor_do_keys_named_under_the_box_bring_the_quoted_choices_back(name: str, footer: str) -> None:
    screen = RESIZED[name].replace("? for shortcuts", footer)
    assert footer in screen
    found = CLAUDE.classify(screen, width=width_of(name))
    assert found.options == [] and (found.cut or found.state == AgentState.IDLE)
    assert CLAUDE.parse_menu(screen) is None


@pytest.mark.parametrize("cut", range(1, 13))
def test_a_named_session_s_plan_with_its_top_off_the_screen_is_still_one(cut: int) -> None:
    """The rule under it says the session's name: the input box has that over it, never under it."""
    lines = named_captures.PLAN_120X40.rstrip("\n").split("\n")
    top = next(at for at, line in enumerate(lines) if line.startswith("▔" * 8))
    found = CLAUDE.classify("\n".join(lines[top + cut :]), width=120)
    assert found.state == AgentState.PLAN_REVIEW and len(found.options) == 3


def test_there_are_real_dialogs_with_a_rule_to_try() -> None:
    assert len(RULED) > 60


@pytest.mark.parametrize(
    "above", ["  the end of a reply\n  and one more line\n\n", "\n     made-up output\n", "\n\n", CALL]
)
@pytest.mark.parametrize("name", RULED)
def test_a_real_dialog_under_the_end_of_a_reply_is_read_as_before(
    name: str, above: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = DIALOGS[name].split("\n")
    top = next(at for at, line in enumerate(lines) if line.startswith(RULE))
    width = drawn_width(DIALOGS[name])
    for screen in (DIALOGS[name], above + "\n".join(lines[top:])):
        found = CLAUDE.classify(screen, width=width)
        with monkeypatch.context() as without:
            without.setattr(type(CLAUDE.layout), "cut_box_edge", lambda *_: None)
            before = CLAUDE.classify(screen, width=width)
        fields = ["state", "rule", "options", "cut", "asks", "tool_name"]  # `asks` is what stops a second press
        assert [getattr(found, f) for f in fields] == [getattr(before, f) for f in fields]


@pytest.mark.parametrize("low", ["─" * 100, "─── ↓ 7 more " + "─" * 87], ids=["plain", "more below"])
@pytest.mark.parametrize("lead", ["❯ Look:", "❯ Look:\n  more words"], ids=["one line", "two"])
@pytest.mark.parametrize("name", [k for k, v in DIALOGS.items() if max(map(len, v.split("\n"))) <= 98])
def test_a_draft_that_lost_only_the_rule_over_its_box_offers_nothing(name: str, lead: str, low: str) -> None:
    """A pane one row less: the screen's first line is the box's first, its sign the one of an echoed message."""
    quote = "\n".join(f"  {line}" for line in DIALOGS[name].rstrip().split("\n"))
    screen = f"{lead}\n{quote}\n{low}\n  ? for shortcuts\n"
    found = CLAUDE.classify(screen, width=100)
    assert (found.state, found.options) == (AgentState.IDLE, [])
    assert CLAUDE.parse_menu(screen) is None
    assert CLAUDE.box_state((screen, None)) == BoxState.TAKEN


@pytest.mark.parametrize("name", RULED)
def test_no_box_holds_text_where_a_real_dialog_shows(name: str) -> None:
    lines = DIALOGS[name].rstrip("\n").split("\n")
    for cut in range(len(lines) - 1):
        assert CLAUDE.box_state(("\n".join(lines[cut:]), None)) != BoxState.TAKEN, cut


def shown(app: FastAPI, tmux: FakeTmux, name: str) -> tuple[str, FakePane, AutoApprover]:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.IDLE_BOX
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    app.state.directory.local.update(record.id, UpdateSession(auto_approve=True))
    pane.screen, pane.width = RESIZED.get(name, PLAIN), width_of(name)
    app.state.monitor.tick()
    return record.id, pane, AutoApprover(app.state.approvals, app.state.mcp.session_tools.audit)


@pytest.mark.parametrize("name", RESIZED)
def test_auto_approve_presses_nothing_before_the_pane_is_drawn_again(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    sid, pane, auto = shown(app, tmux, name)
    asyncio.run(auto._try(sid))
    assert pane.sent == []


@pytest.mark.parametrize("strict", [True, False])
@pytest.mark.parametrize("name", RESIZED)
def test_nor_does_an_approval_of_the_owner_s(app: FastAPI, tmux: FakeTmux, name: str, strict: bool) -> None:
    sid, pane, auto = shown(app, tmux, name)
    with pytest.raises(Conflict):
        auto.approvals.approve(sid, None, strict)
    assert pane.sent == []


@pytest.mark.parametrize("name", RESIZED)
def test_nor_where_the_line_under_the_box_reads_like_a_dialog_s_keys(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    sid, pane, auto = shown(app, tmux, name)
    pane.screen = pane.screen.replace("? for shortcuts", "Enter to confirm · Esc to cancel")
    app.state.monitor.tick()
    for strict in (True, False):
        with pytest.raises(Conflict):
            auto.approvals.approve(sid, None, strict)
    asyncio.run(auto._try(sid))
    assert pane.sent == []


@pytest.mark.parametrize("enter", [True, False], ids=["enter", "no enter"])
@pytest.mark.parametrize("name", [*RESIZED, "PLAIN"])
def test_no_message_goes_into_the_draft(app: FastAPI, tmux: FakeTmux, name: str, enter: bool) -> None:
    """Not a teammate's, nor the owner's, their word that the box is not seen or not."""
    sid, pane, _ = shown(app, tmux, name)
    directory = app.state.directory
    with pytest.raises(BoxTaken):
        directory.send_if_no_dialog(sid, SendInput(text="a made-up task", enter=enter))
    for unseen_ok in (None, True):
        with pytest.raises(BoxTaken):
            directory.send_or_hold(sid, SendInput(text="made-up words", enter=enter, box_unseen_ok=unseen_ok))
    assert pane.sent == []
