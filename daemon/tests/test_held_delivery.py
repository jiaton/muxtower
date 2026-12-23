"""What is held goes in after each tick (`SessionDirectory.deliver_held`), session by session."""

import pytest
from fastapi import FastAPI

from muxtower.infra.tmux import TmuxTimeout
from muxtower.terminal.ports import PaneRef
from tests import screens
from tests.fakes import FakeTmux
from tests.test_first_message import Started, _arrived_once


def test_one_whose_tmux_gives_no_answer_holds_up_no_other(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    stuck, other = Started(app, tmux), Started(app, tmux)
    of_stuck, real = app.state.sessions.record(stuck.id).pane, tmux.capture_box

    def capture_box(pane: PaneRef) -> tuple[str, tuple[int, int] | None] | None:
        if pane == of_stuck:
            raise TmuxTimeout("tmux capture-pane: no answer in 5 s")
        return real(pane)

    stuck.pane.screen = other.pane.screen = screens.IDLE_BOX
    with monkeypatch.context() as patched:
        patched.setattr(tmux, "capture_box", capture_box)
        for _ in range(2):  # the queue alone: a tick reads every pane itself
            app.state.directory.deliver_held()
    assert stuck.pane.sent == [] and [h["delivery"] for h in stuck.held()] == ["auto"]
    _arrived_once(other)
    stuck.ready()
    _arrived_once(stuck)
