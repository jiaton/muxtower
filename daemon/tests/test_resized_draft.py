"""A pane made narrower, before its agent draws it again (`resized_captures.py`): what shows is the end of the owner's
draft with nothing left to say so. The dialog it quotes is none, and no key goes into the draft."""

import asyncio

import pytest
from fastapi import FastAPI

from muxtower.approval.auto import AutoApprover
from muxtower.errors import Conflict
from muxtower.sessions.models import UpdateSession
from tests import resized_captures, screens
from tests.fakes import FakePane, FakeTmux

WIDTH = 45
RESIZED = {k: v for k, v in vars(resized_captures).items() if k.isupper()}


def test_the_recordings_hold_lines_tmux_wrapped_itself() -> None:
    assert len(RESIZED) == 4
    for name, screen in RESIZED.items():
        assert max(len(line) for line in screen.split("\n")) > WIDTH, name


def shown(app: FastAPI, tmux: FakeTmux, name: str) -> tuple[str, FakePane, AutoApprover]:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.IDLE_BOX
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    app.state.directory.local.update(record.id, UpdateSession(auto_approve=True))
    pane.screen, pane.width = RESIZED[name], WIDTH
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
