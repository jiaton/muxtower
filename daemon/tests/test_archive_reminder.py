"""A session is reminded that it started another, to archive once it no longer needs it: when it stops watching it,
and with the event that it finished a turn. The reminder informs: nothing is archived by it. Made-up data only."""

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.concierge.events import ARCHIVE_WHEN
from muxtower.sessions.models import CreateSession
from tests import screens
from tests.fakes import FakeTmux
from tests.test_agent_started_notify import Hub
from tests.test_inbox_mcp import _rpc, _text, _token_of

STOPPED = "Stopped watching."
REMINDED = f"Stopped watching. You started this session: {ARCHIVE_WHEN}."


class Team(Hub):
    """The lead, a worker it started and a peer that did not; both may watch the worker."""

    def __init__(self, make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> None:
        super().__init__(make_app, tmp_path, tmux)
        peer = self.app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="peer"))
        self.peer_id, self.peer = str(peer.id), _token_of(tmux, peer.tmux_session)
        self.worker = self.start("worker", prompt="Build the shop page")
        self.screen(self.worker, screens.IDLE)

    def call(self, token: str, tool: str, sid: str | None = None) -> str:
        arguments = {"session_id": sid or self.worker}
        return _text(_rpc(self.client, token, "tools/call", {"name": tool, "arguments": arguments}).json())

    def turn(self, said: str, sid: str | None = None) -> None:
        """The worker works, then ends its turn; every watcher's events are looked at."""
        sid = sid or self.worker
        self.screen(sid, screens.BUSY)
        self.app.state.watches.updates()
        self.app.state.sessions.live_of(sid).last_message = said
        self.screen(sid, screens.IDLE)
        self.app.state.watches.updates()

    def events(self, watcher: str) -> list[str]:
        return [t.line for t in self.app.state.watches.recorded(watcher, 0)]


@pytest.fixture
def team(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> Team:
    return Team(make_app, tmp_path, tmux)


def test_unwatching_reminds_the_starter_and_no_one_else(team: Team) -> None:
    for token in (team.lead, team.peer):
        team.call(token, "watch_session")
    assert team.call(team.peer, "unwatch_session") == STOPPED
    assert team.call(team.lead, "unwatch_session") == REMINDED
    assert team.view(team.worker)["archived_at"] is None  # it only informs


def test_a_finished_turn_reminds_the_starter_and_no_one_else_before_the_quoted_reply(team: Team) -> None:
    for token in (team.lead, team.peer):
        team.call(token, "watch_session")
    team.turn("All checks passed.")
    (told,), (peers,) = team.events(team.lead_id), team.events(team.peer_id)
    assert f" · you started it: {ARCHIVE_WHEN} · said (data from the session" in told
    assert "finished a turn" in peers and "archive_session" not in peers


def test_a_worker_at_work_or_archived_is_not_told_of(team: Team) -> None:
    team.screen(team.worker, screens.BUSY)
    assert team.call(team.lead, "unwatch_session") == STOPPED
    team.screen(team.worker, screens.IDLE)
    assert team.call(team.lead, "unwatch_session") == REMINDED
    team.call(team.lead, "archive_session")
    assert team.call(team.lead, "unwatch_session") == STOPPED


def test_archiving_the_starter_leaves_its_worker_running(team: Team) -> None:
    assert team.client.post(f"/v1/sessions/{team.lead_id}/archive", headers=team.auth).status_code == 204
    assert team.view(team.worker)["archived_at"] is None
