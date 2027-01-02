"""A round of the timers goes by the moment it began, and the owner may be at a trigger after that and before it is
looked at: what they did counts then, and what was counted before it does not. Made-up data only."""

from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.runtimes.models import AgentState
from muxtower.triggers.nets import AWAY, ROUNDS, SLOW_AFTER
from muxtower.triggers.plan_store import stamp
from muxtower.triggers.plans import PausedBy, RunState
from tests.fakes import FakeTmux
from tests.session_doings import Doings
from tests.session_triggers import events, made
from tests.test_session_nets import came, goes, many, slow, writes
from tests.timers import Hub

BEFORE = [timedelta(milliseconds=3), timedelta(seconds=8), timedelta(minutes=4)]  # the last: a clock put right


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Hub:
    hub = Hub(app, tmux, tmp_path)
    hub.app.state.session_causes.clock = lambda: hub.seconds
    return hub


def in_the_round(hub: Hub, before: timedelta, act: Callable[[], object]) -> None:
    """A round reads its moment, and the owner does that so much later, before it comes to the trigger."""
    real = hub.service.now

    def began() -> datetime:
        hub.service.now = real
        now: datetime = real()
        hub.clock += before
        act()
        return now

    hub.service.now = began
    hub.engine.round()
    assert hub.service.now is real


def paused_by_rounds(hub: Hub) -> str:
    tid = made(hub, hub.agent("pm"), events("made-up"))
    for _ in range(ROUNDS):
        assert goes(hub, tid, round_=True) is not None
    assert goes(hub, tid, round_=True) is None and hub.get(tid).paused_by is PausedBy.ROUNDS
    return tid


def went(hub: Hub, tid: str) -> None:
    assert len(hub.held()) == 1 and hub.get(tid).enabled and hub.get(tid).slowed is None
    hub.over(tid)


@pytest.mark.parametrize("before", BEFORE)
def test_go_on_after_ten_rounds_goes_on(hub: Hub, before: timedelta) -> None:
    tid = paused_by_rounds(hub)
    hub.clock += timedelta(minutes=1)
    in_the_round(hub, before, lambda: hub.patch(tid, enabled=True))
    assert hub.run(tid).round == 1  # what had waited is its own work come round, and the first since
    went(hub, tid)
    for _ in range(ROUNDS - 1):
        assert goes(hub, tid, round_=True) is not None
    assert hub.get(tid).enabled
    goes(hub, tid, round_=True)
    assert goes(hub, tid, round_=True) is None  # the net is there as before


@pytest.mark.parametrize("before", BEFORE)
@pytest.mark.parametrize("act", ["full pace", "changed", "run now", "approve", "wrote"])
def test_full_pace_stays_with_the_run_it_lets_go(hub: Hub, act: str, before: timedelta) -> None:
    pm = hub.agent("pm")
    writes(hub, pm)
    tid = slow(hub, pm, "made-up")

    def does() -> None:
        if act == "full pace":
            assert hub.client.post(f"/v1/triggers/{tid}/full-pace", headers=hub.auth).status_code == 200
        elif act == "changed":
            hub.patch(tid, instruction="Look again")
        elif act == "run now":
            hub.press(tid)
        elif act == "approve":
            hub.service.planner.approve(tid, "phone", hub.get(tid).content, events_shown=True)
        else:
            writes(hub, pm)
            Doings(hub).look()

    in_the_round(hub, before, does)
    went(hub, tid)
    many(hub, tid, SLOW_AFTER - 2)
    assert hub.get(tid).slowed is None  # counted from then


@pytest.mark.parametrize("before", BEFORE)
@pytest.mark.parametrize("hourly", [False, True])
def test_go_on_after_two_weeks_goes_on(hub: Hub, hourly: bool, before: timedelta) -> None:
    tid = made(hub, hub.agent("pm"), events("made-up"))
    if hourly:
        hub.store.nets.owner(tid, hub.clock)
        with hub.store.db.connect() as conn:
            conn.execute("UPDATE trigger_nets SET slowed_since = ?, hourly_since = ?", (stamp(hub.clock),) * 2)
    hub.clock += AWAY
    assert goes(hub, tid) is None and hub.get(tid).paused_by is PausedBy.AWAY
    in_the_round(hub, before, lambda: hub.patch(tid, enabled=True))
    went(hub, tid)


@pytest.fixture
def moving(hub: Hub) -> Hub:
    """Its clock moves on with every reading, as a real one."""

    def now() -> datetime:
        hub.clock += timedelta(milliseconds=3)
        return hub.clock

    hub.service.now = now
    for part in (hub.store, hub.service.planner):
        part.now = now
    return hub


def test_go_on_by_a_clock_that_moves(moving: Hub) -> None:
    tid = paused_by_rounds(moving)
    in_the_round(moving, timedelta(0), lambda: moving.patch(tid, enabled=True))
    assert moving.run(tid).round == 1
    went(moving, tid)


def test_full_pace_by_a_clock_that_moves(moving: Hub) -> None:
    tid = slow(moving, moving.agent("pm"), "made-up")
    in_the_round(moving, timedelta(0), lambda: moving.service.planner.full_pace(tid))
    went(moving, tid)
    assert goes(moving, tid) is not None and moving.get(tid).slowed is None


@pytest.mark.parametrize("before", BEFORE)
def test_full_pace_waits_for_no_next_time(hub: Hub, before: timedelta) -> None:
    tid = slow(hub, hub.agent("pm"), "made-up")
    began = hub.clock
    assert hub.store.nets.next_from(tid, began) is not None
    hub.store.nets.owner(tid, began + before)
    assert hub.store.nets.next_from(tid, began) is None


@pytest.mark.parametrize(("ahead", "counts"), [(0, True), (1, False)])
def test_five_minutes_ahead_it_is_still_the_owner(hub: Hub, ahead: int, counts: bool) -> None:
    tid = made(hub, hub.agent("pm"), events("made-up"))
    for _ in range(3):
        goes(hub, tid, round_=True)
    hub.store.nets.owner(tid, hub.clock + timedelta(minutes=5, microseconds=ahead))
    assert hub.store.nets.rounds(tid, hub.clock) == (0 if counts else 3)


def test_a_mark_further_ahead_says_nothing(hub: Hub) -> None:
    """The clock was put back by an hour: the rounds are counted as if the owner had not been there."""
    tid = made(hub, hub.agent("pm"), events("made-up"))
    hub.store.nets.owner(tid, hub.clock + timedelta(hours=1))
    for _ in range(ROUNDS):
        assert goes(hub, tid, round_=True) is not None
    assert goes(hub, tid, round_=True) is None


def test_a_clock_put_back_by_minutes_leaves_only_these_uncounted(hub: Hub) -> None:
    tid = made(hub, hub.agent("pm"), events("made-up"))
    hub.store.nets.owner(tid, hub.clock + timedelta(minutes=4))
    for _ in range(4):  # a minute each
        assert goes(hub, tid, round_=True) is not None
        hub.clock += timedelta(seconds=59)
    for _ in range(ROUNDS):
        assert goes(hub, tid, round_=True) is not None
    assert goes(hub, tid, round_=True) is None


def test_a_round_joining_a_run_that_waits_does_not_hold_it_back_after_go_on(hub: Hub) -> None:
    """Counted once more as it is handed over."""
    pm = hub.agent("pm")
    tid = made(hub, pm, events("made-up"))
    for _ in range(ROUNDS + 1):
        goes(hub, tid, round_=True)
    hub.says(pm, state=AgentState.BUSY)
    in_the_round(hub, BEFORE[0], lambda: hub.patch(tid, enabled=True))
    assert hub.run(tid).state is RunState.WAITING
    came(hub, tid, round_=True)
    hub.says(pm, state=AgentState.IDLE)
    hub.engine.round()
    went(hub, tid)
