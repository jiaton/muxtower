"""A pane made smaller, before its agent draws it again (`resized_captures.py`): what shows is the end of the owner's
draft, the top of its box above the screen. The dialog it quotes is none, and no key goes into the draft. A real dialog
under the end of a reply looks much the same, and stays one."""

import asyncio

import pytest
from fastapi import FastAPI

from muxtower.approval.auto import AutoApprover
from muxtower.errors import Conflict
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.runtimes.spec import BoxState, load_runtimes
from muxtower.sessions.models import UpdateSession
from tests import dialog_captures, named_captures, resized_captures, screens
from tests.fakes import FakePane, FakeTmux, drawn_width

CLAUDE = load_runtimes(None)["claude-code"]
RESIZED = {k: v for k, v in vars(resized_captures).items() if k.isupper()}
RULE = "─" * 8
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
    assert CLAUDE.box_state((screen, None)) == BoxState.NOT_KNOWN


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


@pytest.mark.parametrize("above", ["  the end of a reply\n  and one more line\n\n", "\n     made-up output\n", "\n\n"])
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
        fields = ["state", "rule", "options", "cut", "asks"]  # `asks` is what stops a second press
        assert [getattr(found, f) for f in fields] == [getattr(before, f) for f in fields]


def shown(app: FastAPI, tmux: FakeTmux, name: str) -> tuple[str, FakePane, AutoApprover]:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.IDLE_BOX
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    app.state.directory.local.update(record.id, UpdateSession(auto_approve=True))
    pane.screen, pane.width = RESIZED[name], width_of(name)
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
