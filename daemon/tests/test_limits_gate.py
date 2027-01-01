"""While an agent waits out its usage limit to go on by itself, nothing else goes in: a message sent then would take the
place of what it was at. Each failure here is so old that by the rules of `teams/releases.py` alone one would go."""

from collections import deque
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import PendingAction, TurnError
from muxtower.sessions.watches import Told, Watcher, send_event
from tests.fakes import FakeTmux
from tests.test_releases import Team
from tests.test_timers_fresh import Fresher

LONG_AGO = 120.0  # minutes


def words(team: Team, wait: Any, until: datetime | None = None, ago: float = LONG_AGO) -> None:
    team.fails(ErrorKind.USAGE_LIMIT, ago=ago)
    svc = team.app.state.sessions
    live = svc.live_of(team.worker.id)
    live.failure = replace(live.failure, wait=wait, wait_until=until)
    svc.refresh(svc.record(team.worker.id), live, AgentState.ERROR)


def later(app: FastAPI, **by: float) -> None:
    """The hub's clock moved on, for the wait and for the gate."""
    ahead = timedelta(**by)
    app.state.limits.over.clock = app.state.team_tasks.releases.now = lambda: datetime.now(UTC) + ahead


@pytest.fixture
def team(app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path) -> Team:
    return Team(app, client, tmux, tmp_path)


@pytest.fixture
def soon() -> datetime:
    return datetime.now(UTC) + timedelta(hours=1)


def test_a_task_waits_with_it_and_goes_once_it_is_over(team: Team, soon: datetime, app: FastAPI) -> None:
    words(team, "waits", soon)
    team.sends("one")
    assert team.typed() == []
    later(app, minutes=69)
    assert team.typed() == []
    later(app, minutes=71)
    assert team.typed() == ["one"]


def test_all_go_once_it_went_on_by_itself(team: Team, soon: datetime) -> None:
    words(team, "waits", soon)
    team.sends("one", "two")
    assert team.typed() == []
    team.works()
    assert team.typed() == ["one", "two"]


def test_while_its_screen_is_read_15_seconds_at_most(team: Team, app: FastAPI) -> None:
    words(team, "looking")
    team.sends("one")
    assert team.typed() == []
    later(app, seconds=14)
    assert team.typed() == []
    later(app, seconds=16)  # its computer cannot read it, and says no other word
    assert team.typed() == ["one"]


@pytest.mark.parametrize("word", ["none", "cancelled", "stopped", "stale", None])
def test_with_every_other_word_it_goes_by_todays_rules(team: Team, soon: datetime, word: Any) -> None:
    words(team, word, soon if word == "stale" else None)
    team.sends("one")
    assert team.typed() == ["one"]


@pytest.mark.parametrize("word", ["looking", "waits"])
def test_try_again_goes_at_once(team: Team, auth: dict[str, str], soon: datetime, word: Any) -> None:
    words(team, word, soon if word == "waits" else None)
    team.sends("one")
    assert team.typed() == []
    assert team.client.post(f"/v1/sessions/{team.worker.id}/retry", headers=auth).json() == {"held": True}
    assert team.typed() == ["one"]


def test_a_changed_sign_in_lets_none_through_either(team: Team, soon: datetime) -> None:
    words(team, "waits", soon)
    svc = team.app.state.sessions
    live = svc.live_of(team.worker.id)
    live.failure = replace(live.failure, signed_in_at=datetime.now(UTC))
    svc.refresh(svc.record(team.worker.id), live, AgentState.ERROR)
    team.sends("one")
    assert team.typed() == []


def test_events_and_the_concierges_news_wait_too(team: Team, app: FastAPI, soon: datetime) -> None:
    words(team, "waits", soon)
    watches = app.state.watches
    watches._watchers[team.worker.id] = Watcher(events=deque([Told(1, "[e #1] one")]))
    sent = lambda: [text for _, text in team.pane.sent if "[e #" in text]  # noqa: E731
    watches.deliver()
    assert sent() == []
    session, gate = app.state.directory.get(team.worker.id), app.state.concierge.releases
    assert gate is app.state.team_tasks.releases and not send_event(app.state.directory, gate, session, "[e #2] news")
    later(app, minutes=71)
    watches.deliver()
    assert len(sent()) == 1 and "[e #1] one" in sent()[0]


@pytest.mark.parametrize("fresh", ["off", "always"])
def test_a_timer_waits_and_clears_nothing_meanwhile(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, soon: datetime, fresh: str
) -> None:
    hub = Fresher(app, tmux, tmp_path)
    tid = hub.timer(hub.sid, fresh=fresh)
    since = datetime.now(UTC) - timedelta(hours=2)
    error = TurnError(kind=ErrorKind.USAGE_LIMIT, since=since, wait="waits", wait_until=soon)
    hub.shows(state=AgentState.ERROR, pending=PendingAction(state=AgentState.ERROR, error=error))
    hub.at(10), hub.at(11)
    assert hub.cleared == [] and hub.held() == [] and hub.run(tid).reason == "limit"
    later(app, minutes=71)
    hub.at(12)
    assert hub.cleared == [hub.sid] if fresh == "always" else len(hub.held()) == 1
