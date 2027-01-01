"""muxtower stopped after an archive was written down and before its terminal closed: as it starts again the session is
listed as it runs. Nothing is ended by that. The process table is made up (`test_terminal_closed.py`)."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.continuing.service import Continuer
from muxtower.errors import Unavailable
from tests.fakes import FakeTmux
from tests.test_terminal_closed import AGENT, PANE, SOCKET, Table, _start, _use, table  # noqa: F401 - a fixture


class Stopped(BaseException):
    """The process is gone: what would be undone after an error is not."""


class Cut:
    def __init__(self, make_app: Callable[..., FastAPI], tmux: FakeTmux, table: Table, folder: Path) -> None:  # noqa: F811
        self.make_app, self.tmux, self.table, self.folder = make_app, tmux, table, folder
        self.app = _use(make_app(), table)
        self.sid, self.pane = _start(self.app, tmux, folder)

    def archive(self) -> None:
        """Written down, then the process is killed."""
        archive, local = self.app.state.archiver.archive_store, self.app.state.sessions

        def stops(*_: Any) -> None:
            raise Stopped

        local.close = stops
        archive.delete = lambda _sid: None
        with pytest.raises(Stopped):
            self.app.state.archiver.archive(self.sid)

    def start_again(self) -> FastAPI:
        self.app = _use(self.make_app(), self.table)
        with TestClient(self.app):
            return self.app

    def archived(self) -> bool:
        return self.app.state.archiver.archive_store.record(self.sid) is not None


@pytest.fixture
def cut(make_app: Callable[..., FastAPI], tmux: FakeTmux, table: Table, tmp_path: Path) -> Cut:  # noqa: F811
    return Cut(make_app, tmux, table, tmp_path)


def _runs(cut: Cut) -> bool:
    return (SOCKET, cut.pane.info.pane_id) in cut.tmux.panes and AGENT in cut.table.procs


def test_one_cut_off_halfway_is_listed_again_as_it_runs(cut: Cut, caplog: pytest.LogCaptureFixture) -> None:
    cut.archive()
    assert cut.archived()
    with caplog.at_level("INFO"):
        app = cut.start_again()
    assert not cut.archived() and _runs(cut) and cut.table.sent == []
    assert app.state.directory.get(cut.sid).archived_at is None
    assert len([r for r in caplog.records if cut.sid in r.message and "halfway" in r.message]) == 1
    app.state.archiver.archive(cut.sid)  # once more, by hand: to its end
    assert cut.archived() and not _runs(cut)


def _pane_gone(cut: Cut) -> None:
    del cut.tmux.panes[(SOCKET, cut.pane.info.pane_id)]


def _dead_pane(cut: Cut) -> None:
    cut.table.procs.clear()


def _another_server(cut: Cut) -> None:
    cut.tmux.servers[SOCKET] = "4343:1700009999"


@pytest.mark.parametrize("gone", [_pane_gone, _dead_pane, _another_server])
def test_one_whose_pane_or_agent_is_gone_stays_archived(cut: Cut, gone: Callable[[Cut], None]) -> None:
    """Also where the agent runs on without its pane: that one is still ending."""
    cut.archive()
    gone(cut)
    cut.start_again()
    assert cut.archived() and cut.table.sent == []


def test_one_being_continued_in_a_terminal_is_left_alone(cut: Cut, monkeypatch: pytest.MonkeyPatch) -> None:
    cut.archive()
    with monkeypatch.context() as patch:
        patch.setattr(Continuer, "continuing", lambda _self, sid: sid == cut.sid)
        cut.start_again()
    assert cut.archived() and _runs(cut)


def test_a_tmux_that_does_not_answer_is_asked_again_at_the_next_start(
    cut: Cut, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    cut.archive()

    def silent(*_: Any) -> None:
        raise Unavailable("tmux: no answer")

    with monkeypatch.context() as patch:
        patch.setattr(cut.tmux, "pane_info", silent)
        cut.start_again()
    assert cut.archived()
    assert "is not known" in caplog.text  # of this one: the others are looked at all the same
    cut.start_again()
    assert not cut.archived()


def _taken_by_another(cut: Cut) -> None:
    """Another session's agent runs in a pane of the same number."""
    cut.table.procs = {PANE: ("x", ("sh",), 0), AGENT: ("y", ("claude",), PANE)}
    pane = cut.tmux.add_pane(SOCKET, "another", "claude")
    del cut.tmux.panes[(SOCKET, pane.info.pane_id)]
    pane.info = replace(pane.info, pane_id=cut.pane.info.pane_id, pid=PANE)
    cut.tmux.panes[(SOCKET, pane.info.pane_id)] = pane


@pytest.mark.parametrize("taken", [False, True])
def test_one_archived_to_its_end_is_never_brought_back(cut: Cut, taken: bool) -> None:
    cut.app.state.archiver.archive(cut.sid)
    assert not _runs(cut)
    if taken:
        _taken_by_another(cut)
    for _ in range(3):
        cut.start_again()
        assert cut.archived()


@pytest.mark.parametrize("server", ["kept", "not kept"])
def test_another_session_in_a_pane_of_its_number_does_not_bring_it_back(cut: Cut, server: str) -> None:
    """Stopped after its terminal closed and before its record went."""
    cut.archive()
    _pane_gone(cut)
    _taken_by_another(cut)
    if server == "not kept":  # a record from before the server was noted
        with cut.app.state.sessions.repo.db.connect() as conn:
            conn.execute("UPDATE sessions SET server_id = NULL WHERE id = ?", (cut.sid,))
    for _ in range(2):
        cut.start_again()
        assert cut.archived()


def test_one_archived_and_started_again_since_is_not_touched(cut: Cut) -> None:
    """It runs, and has no archived entry: nothing to undo."""
    cut.archive()
    store = cut.app.state.archiver.archive_store
    store.take_out(cut.sid, cut.app.state.recovery.now())
    app = cut.start_again()
    assert app.state.directory.get(cut.sid).archived_at is None and _runs(cut) and cut.table.sent == []
