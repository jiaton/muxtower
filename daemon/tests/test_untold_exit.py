"""A pane tmux shows dead without saying how its process ended: not yet known is not "ended normally"."""

import logging
import os
import signal as signals
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.infra.tmux import TmuxCli
from muxtower.sessions.reconcile import UNTOLD_SECONDS
from muxtower.terminal.ports import PaneInfo, PaneRef
from tests.fakes import FakeTmux
from tests.test_recovery import AGENT, SOCKET, _start

SERVER = "4242:1700000000"  # the fake's


class Clock:
    def __init__(self, app: FastAPI) -> None:
        self.now = 100.0
        app.state.monitor.clock = lambda: self.now


def _dead(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, name: str = "worker", *, status: int | None = None,
    signal: int | None = None,
) -> tuple[str, PaneRef]:  # fmt: skip
    session_id, pane_id = _start(app, tmux, tmp_path, name)
    app.state.monitor.tick()
    pane = PaneRef(SOCKET, pane_id)
    tmux.die_untold(pane, status=status, signal=signal)
    return session_id, pane


def _state(app: FastAPI, session_id: str) -> str:
    record = app.state.sessions.repo.get(session_id)
    return "ended" if record is None else "interrupted" if record.interrupted_at else "waiting"


@pytest.mark.parametrize(
    ("status", "signal", "state"), [(None, 9, "interrupted"), (1, None, "interrupted"), (0, None, "ended")]
)
def test_tmux_is_made_to_look_again_and_what_it_says_decides(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, status: int | None, signal: int | None, state: str
) -> None:
    session_id, pane = _dead(app, tmux, tmp_path, status=status, signal=signal)
    app.state.monitor.tick()
    assert _state(app, session_id) == "waiting"
    app.state.monitor.tick()
    assert _state(app, session_id) == state
    assert (pane.socket, pane.pane_id) not in tmux.panes
    assert tmux.caught_up == [SERVER]


@pytest.mark.parametrize("server", ["up", "gone"])
def test_a_clean_end_closes_the_pane_and_perhaps_its_server(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: str
) -> None:
    session_id, pane = _dead(app, tmux, tmp_path)
    app.state.monitor.tick()
    assert _state(app, session_id) == "waiting"
    tmux.kill_pane(pane)
    if server == "gone":  # it was the last pane
        tmux.servers[SOCKET] = None
    app.state.monitor.tick()
    assert _state(app, session_id) == "ended"


def test_nothing_is_decided_in_the_moment_before_tmux_says_how(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    session_id, pane = _dead(app, tmux, tmp_path)
    app.state.monitor.tick()
    assert _state(app, session_id) == "waiting" and (pane.socket, pane.pane_id) in tmux.panes
    tmux.die(pane, status=0)
    app.state.monitor.tick()
    assert _state(app, session_id) == "ended"


def test_a_session_whose_end_is_never_told_is_kept_as_interrupted(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    clock = Clock(app)
    session_id, pane = _dead(app, tmux, tmp_path)
    app.state.monitor.tick()
    clock.now += UNTOLD_SECONDS - 0.1
    app.state.monitor.tick()
    assert _state(app, session_id) == "waiting"
    clock.now += 0.1
    with caplog.at_level(logging.INFO, logger="muxtower.monitor"):
        app.state.monitor.tick()
        app.state.monitor.tick()
    assert _state(app, session_id) == "interrupted"
    assert (pane.socket, pane.pane_id) not in tmux.panes
    assert [s.id for s in app.state.recovery.interrupted()] == [session_id]
    assert sum("never said how" in r.getMessage() for r in caplog.records) == 1
    assert app.state.monitor._untold == {}


def test_a_pane_that_runs_again_starts_a_new_wait(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    clock = Clock(app)
    session_id, pane = _dead(app, tmux, tmp_path)
    app.state.monitor.tick()
    running = tmux.pane(pane)
    dead, running.info = running.info, PaneInfo(SOCKET, pane.pane_id, running.info.session_name, "claude", "/w")
    app.state.monitor.tick()
    clock.now += UNTOLD_SECONDS
    running.info = dead
    app.state.monitor.tick()
    assert _state(app, session_id) == "waiting"


def test_a_server_is_nudged_once_a_pass_while_something_there_is_undecided(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path
) -> None:
    clock = Clock(app)
    first, _ = _dead(app, tmux, tmp_path, "one")
    second, _ = _dead(app, tmux, tmp_path, "two")
    tmux.caught_up.clear()  # the first one's, while the second started
    app.state.monitor.tick()
    assert tmux.caught_up == [SERVER]
    app.state.monitor.tick()
    assert tmux.caught_up == [SERVER, SERVER]
    clock.now += UNTOLD_SECONDS
    app.state.monitor.tick()
    app.state.monitor.tick()
    assert {_state(app, first), _state(app, second)} == {"interrupted"}
    assert tmux.caught_up == [SERVER, SERVER]


def test_archived_meanwhile_it_is_not_waited_for(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    session_id, pane = _dead(app, tmux, tmp_path)
    app.state.monitor.tick()
    app.state.archiver.archive(session_id)
    tmux.caught_up.clear()
    app.state.monitor.tick()
    assert _state(app, session_id) == "ended" and (pane.socket, pane.pane_id) not in tmux.panes
    assert app.state.archiver.archive_store.record(session_id) is not None
    assert tmux.caught_up == []


def test_a_start_that_failed_is_not_waited_for(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app.state.sessions, "ended_early", lambda record: True)  # put back where it was
    _dead(app, tmux, tmp_path)
    app.state.monitor.tick()
    assert tmux.caught_up == []


def test_a_pane_no_longer_marked_as_its_own_is_not_waited_for(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    session_id, pane = _dead(app, tmux, tmp_path)
    tmux.pane(pane).tmux_env.clear()
    app.state.monitor.tick()
    assert _state(app, session_id) == "interrupted" and tmux.caught_up == []


@pytest.mark.parametrize("known", [True, False])
def test_an_adopted_one_never_told_is_kept_with_a_conversation_and_its_pane_left_alone(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, known: bool
) -> None:
    clock = Clock(app)
    pane = tmux.add_pane("default", "theirs", "claude", str(tmp_path))
    app.state.monitor.tick()
    (record,) = app.state.sessions.repo.list()
    if known:
        app.state.sessions.know_agent(record, f"/x/{AGENT}.jsonl")
    tmux.die_untold(PaneRef("default", pane.info.pane_id))
    app.state.monitor.tick()
    assert _state(app, record.id) == "waiting" and tmux.caught_up == [SERVER]
    clock.now += UNTOLD_SECONDS
    app.state.monitor.tick()
    app.state.monitor.tick()
    assert _state(app, record.id) == ("interrupted" if known else "ended")
    assert ("default", pane.info.pane_id) in tmux.panes


def test_the_nudge_is_a_sigchld_to_the_server_the_pane_was_read_from(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[int, int]] = []

    def kill(pid: int, number: int) -> None:
        sent.append((pid, number))
        raise {4242: ProcessLookupError, 4343: PermissionError}[pid]

    monkeypatch.setattr(os, "kill", kill)
    for server_id in (SERVER, "4343:1700000000", "", "0:1", "1:1", "-5:1"):
        TmuxCli().catch_up(PaneInfo("s", "%1", "n", "sh", "/", server_id=server_id, dead=True))
    assert sent == [(4242, signals.SIGCHLD), (4343, signals.SIGCHLD)]
