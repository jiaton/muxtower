"""A trigger that goes by what sessions do has no next time, and is neither over nor unused for that. Each place that
took one for the other has its test. Made-up data only."""

import json
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict
from muxtower.triggers.messages import how_often
from muxtower.triggers.models import TriggerPatch
from muxtower.triggers.plans import EndReason, PausedBy, RunBy, RunReason, RunState
from muxtower.triggers.session_events import SessionEvents
from muxtower.triggers.tools import TriggerTools
from tests.fakes import FakeTmux
from tests.session_triggers import events, made, ran, row_of, takes_events, waiting
from tests.timers import NOON, Hub


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Hub:
    return Hub(app, tmux, tmp_path)


def test_it_is_kept_as_a_fourth_kind_and_read_back_whole(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer, writer, on=("failed", "finished")))
    with hub.store.db.connect() as conn:
        kept = json.loads(conn.execute("SELECT spec FROM trigger_plans").fetchone()["spec"])
    assert kept["when"] == {"kind": "session", "sessions": [writer], "project": None, "on": ["finished", "failed"]}
    row = row_of(hub, tid)
    assert type(row.when) is SessionEvents and row.when == events(writer, on=("finished", "failed"))
    hub.store.plans.save(tid, row)
    assert row_of(hub, tid) == row
    assert hub.get(tid).enabled is True  # it is readable here: it runs


# --- nothing is over for having no next time --------------------------------------------------------------


def test_it_goes_on_after_a_run_and_after_rounds_without_one(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    hub.at(1)
    for minute in (2, 3):
        ran(hub, tid)
        assert row_of(hub, tid).ended is None
        hub.at(minute)
        assert row_of(hub, tid).ended is None
    assert [r[:3] for r in hub.runs(tid)] == [(1, "ended", "finished"), (2, "ended", "finished")]
    assert row_of(hub, tid).runs == 2


def test_it_ends_by_its_number_of_runs_and_by_its_last_day_alone(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    counted = made(hub, pm, events(writer), "counted", runs=2)
    ran(hub, counted)
    hub.at(1)
    assert row_of(hub, counted).ended is None
    ran(hub, counted)
    ended = row_of(hub, counted).ended
    assert ended is not None and ended.why is EndReason.RUNS

    dated = made(hub, pm, events(writer), "dated", last_day=date(2027, 1, 4))
    hub.at(10 * 60)  # 23:00 in its zone
    assert row_of(hub, dated).ended is None
    hub.at(11 * 60 + 1)
    ended = row_of(hub, dated).ended
    assert ended is not None and ended.why is EndReason.DATE


def test_a_run_that_is_under_way_as_its_last_day_ends_is_waited_for(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer), last_day=date(2027, 1, 4))
    waiting(hub, tid)
    hub.at(1)
    hub.at(11 * 60 + 1)
    assert row_of(hub, tid).ended is None
    hub.over(tid)
    assert row_of(hub, tid).ended is not None


def test_its_last_run_says_so_and_one_before_does_not(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer), runs=2)
    assert ["This is the last run" in ran(hub, tid) for _ in range(2)] == [False, True]


def test_a_session_it_aims_at_is_never_taken_for_unused(hub: Hub) -> None:
    """Else the session of an earlier run would be archived under it."""
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    assert hub.engine._has_timer(pm) and not hub.engine._has_timer(writer)
    hub.patch(tid, enabled=False)
    assert not hub.engine._has_timer(pm)  # as a timer that anyone paused
    for by in (PausedBy.ROUNDS, PausedBy.AWAY):  # by itself: it goes on with one tap
        hub.store.plans.save(tid, replace(row_of(hub, tid), paused_by=by))
        assert hub.engine._has_timer(pm)
    hub.patch(tid, enabled=True)
    assert hub.engine._has_timer(pm)
    hub.store.plans.end(tid, hub.clock, EndReason.DONE)
    assert not hub.engine._has_timer(pm)

    asks = made(hub, writer, events(pm), "asks", whose="asked", by=pm, approved=False)
    assert not hub.engine._has_timer(writer)
    hub.service.planner.approve(asks, "phone", hub.get(asks).content, events_shown=True)
    assert hub.engine._has_timer(writer)


# --- approved, paused and let go --------------------------------------------------------------------------


def test_it_is_approved_and_resumed_though_no_time_of_it_comes(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer), whose="asked", by=writer, approved=False)
    hub.clock = NOON + timedelta(minutes=5)
    hub.service.planner.approve(tid, "phone", hub.get(tid).content, events_shown=True)
    assert hub.get(tid).approval.state == "approved"
    assert row_of(hub, tid).start == NOON + timedelta(minutes=5)  # nothing from before the owner's yes
    hub.patch(tid, enabled=False)
    hub.clock = NOON + timedelta(minutes=7)
    assert hub.patch(tid, enabled=True)["enabled"] is True
    row = row_of(hub, tid)
    assert (row.start, row.next_at, row.ended) == (NOON + timedelta(minutes=7), None, None)


def test_a_timers_grid_stays_where_it_was_as_it_is_resumed(hub: Hub) -> None:
    tid = hub.timer(hub.agent("pm"))
    hub.patch(tid, enabled=False)
    hub.clock = NOON + timedelta(minutes=7)
    hub.patch(tid, enabled=True)
    assert (row_of(hub, tid).start, row_of(hub, tid).next_at) == (NOON, NOON + timedelta(minutes=10))


def test_one_whose_end_is_over_is_neither_approved_nor_resumed(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    asks = made(hub, pm, events(writer), "asks", whose="asked", by=writer, last_day=date(2027, 1, 3), approved=False)
    with pytest.raises(Conflict, match="its time has passed"):
        hub.service.planner.approve(asks, "phone", hub.get(asks).content, events_shown=True)
    tid = made(hub, pm, events(writer), last_day=date(2027, 1, 4))
    hub.patch(tid, enabled=False)
    hub.clock = NOON + timedelta(days=1)
    hub.patch(tid, 409, enabled=True)


def test_what_an_agent_asked_for_is_bound_to_whom_and_what(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer), whose="asked", by=writer, approved=False)
    found = {hub.get(tid).content}
    for cause in (events(pm), events(writer, on=("failed",)), events(project="acme/shop")):
        hub.store.plans.save(tid, replace(row_of(hub, tid), when=cause))
        found.add(hub.get(tid).content)
    assert len(found) == 4


def test_the_owner_makes_a_timer_of_it(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    told = hub.patch(tid, plan={"when": {"kind": "every", "seconds": 600}, "events": None})
    assert told["plan"]["when"] == {"kind": "every", "seconds": 600}
    assert row_of(hub, tid).next_at == NOON + timedelta(minutes=10)


# --- said -------------------------------------------------------------------------------------------------


def test_it_is_said_as_what_it_goes_by_and_never_as_daily(hub: Hub) -> None:
    names = {"a": "writer", "b": "builder"}.__getitem__
    both = events("a", "b", on=("finished", "needs_owner"))
    assert how_often(both, names) == "when writer or builder finishes or needs the owner"
    assert how_often(events(project="acme/shop", on=("failed",))) == "when a session of acme/shop fails"
    assert how_often(events(*"abcd")) == "when any of 4 sessions finishes"
    writer, pm = hub.agent("writer"), hub.agent("pm")
    first = ran(hub, made(hub, pm, events(writer))).splitlines()[0]
    assert "set off just now. The owner's trigger, when writer finishes." in first
    hub.says(writer, name="a\nname  on two lines " + "x" * 80)
    first = ran(hub, made(hub, pm, events(writer), "other")).splitlines()[0]
    assert "when a name on two lines xx" in first and first.endswith("x… finishes.")


def test_its_line_in_an_agents_list(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid, state = made(hub, pm, events(writer), whose="agent", by=pm), hub.app.state
    tools = TriggerTools(
        hub.store, state.team_tasks, state.audit, lambda *_: None, hub.service.planner, hub.engine.results
    )

    def line() -> str:
        return str(tools._timer_line(hub.get(tid), hub.get(tid).plan, pm))  # type: ignore[arg-type]

    assert line().startswith("tell-me · when writer finishes · on · no end · no run yet")
    waiting(hub, tid)
    assert "on · a run is under way" in line()


# --- made, changed, counted -------------------------------------------------------------------------------


def test_the_owner_makes_and_changes_one(hub: Hub) -> None:
    takes_events(hub)
    writer, other, pm = hub.agent("writer"), hub.agent("other"), hub.agent("pm")
    plan = {"events": {"sessions": [writer], "on": ["finished"]}}
    body = {"name": "tell-pm", "instruction": "look", "action": {"kind": "deliver", "to": pm}, "plan": plan}
    answer = hub.client.post("/v1/triggers", headers=hub.auth, json=body)
    assert answer.status_code == 201, answer.text
    tid = answer.json()["trigger"]["id"]
    assert (row_of(hub, tid).when, row_of(hub, tid).start) == (events(writer), NOON)
    ran(hub, tid)
    hub.clock = NOON + timedelta(minutes=3)
    same = hub.patch(tid, plan={**plan, "ends": {"runs": 5}})["plan"]
    assert (same["runs"], same["ends"]["runs"], row_of(hub, tid).start) == (1, 5, NOON)
    hub.patch(tid, 400, plan={**plan, "ends": {"runs": 1}})  # it ran that often already
    waiting(hub, tid)
    hub.clock = NOON + timedelta(minutes=9)
    new = hub.patch(tid, plan={"events": {"sessions": [other], "on": ["failed"]}})["plan"]
    assert new["runs"] == 0 and row_of(hub, tid).start == hub.clock
    assert hub.runs(tid)[-1][1:4] == ("ended", "skipped", "ended")  # what waited was the old plan's
    over = {**plan, "ends": {"on": "2027-01-03"}}
    hub.patch(tid, 400, plan=over)


def test_an_events_run_counts_and_is_given_back_as_a_planned_one(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    run = waiting(hub, tid)
    hub.engine.round()
    assert (row_of(hub, tid).runs, hub.run(tid).number) == (1, 1)
    assert hub.store.runs.give_back(run.id)
    assert (row_of(hub, tid).runs, hub.run(tid).state) == (0, RunState.WAITING)
    hub.at(3)
    assert hub.run(tid).late is True
    hub.over(tid)
    assert hub.press(tid)["by"] == "now"
    hub.engine.round()
    assert row_of(hub, tid).runs == 1


@pytest.mark.parametrize("back", ["not_started", "no_reminder"])
def test_one_that_did_not_go_gives_its_count_back(hub: Hub, back: str) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    run = waiting(hub, tid)
    state = RunState.TYPING if back == "not_started" else RunState.WAITING
    hub.store.runs.set(run.id, [RunState.WAITING], state=state, number=9, handed_at=hub.clock)
    hub.store.plans.save(tid, replace(row_of(hub, tid), runs=4))
    assert getattr(hub.store.runs, back)(run.id) and row_of(hub, tid).runs == 3


def test_what_was_skipped_stays_an_events_and_joins_its_like(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid, runs = made(hub, pm, events(writer)), hub.store.runs
    for _ in range(2):
        assert runs.drop(waiting(hub, tid).id, hub.clock, RunReason.PAUSED)
    assert hub.runs(tid) == [(None, "ended", "skipped", "paused", 2)] and hub.run(tid).by is RunBy.EVENT
    runs.skip(tid, "tell-me", hub.clock + timedelta(minutes=1), hub.clock, RunReason.PAUSED)
    assert [r[4] for r in hub.runs(tid)] == [2, 1]  # a planned one never joins an event's


# --- switched on by a daemon from before -------------------------------------------------------------------


def test_switched_on_elsewhere_it_hears_nothing_of_the_pause(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid, timer = made(hub, pm, events(writer)), hub.timer(pm)
    for t in (tid, timer):
        hub.patch(t, enabled=False)
        hub.store.update(t, TriggerPatch(enabled=True), owner=False)  # which knows nothing of the plan
    hub.at(7)
    assert row_of(hub, tid).start == NOON + timedelta(minutes=7) and row_of(hub, tid).paused_by is None
    assert row_of(hub, timer).start == NOON


def test_an_agents_own_freed_again_hears_nothing_from_before(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid, timer = made(hub, pm, events(writer), whose="agent", by=pm), hub.own_timer(pm)
    with hub.store.db.connect() as conn:
        conn.execute("UPDATE triggers SET approval = 'rejected'")
    for t in (tid, timer):
        hub.store.decide(t, "approved", "phone")
    assert row_of(hub, tid).start != NOON and row_of(hub, timer).start == NOON


# --- names that go along ----------------------------------------------------------------------------------


def test_a_session_that_goes_on_as_another_is_followed_and_stays_approved(hub: Hub) -> None:
    writer, other, pm = hub.agent("writer"), hub.agent("other"), hub.agent("pm")
    tid = made(hub, pm, events(writer, other), whose="asked", by=pm)
    assert hub.get(tid).approval.state == "approved"
    run = waiting(hub, tid)
    hub.store.runs.set(run.id, [RunState.WAITING], session_id=writer)
    assert [t.id for t in hub.store.reaim(writer, "new-one")] == [tid]
    assert row_of(hub, tid).when == events("new-one", other)
    assert hub.get(tid).approval.state == "approved"
    assert hub.run(tid).session_id == writer  # its run goes where it is aimed, and that did not move


def test_a_renamed_project_is_followed_and_stays_approved(hub: Hub) -> None:
    pm = hub.agent("pm")
    tid = made(hub, pm, events(project="Acme/Shop"), whose="asked", by=pm)
    was = row_of(hub, tid)
    assert hub.store.rename_project("other", "elsewhere") == []
    assert hub.store.rename_project("acme/shop", "acme/store") == ["tell-me"]
    assert row_of(hub, tid) == replace(was, when=events(project="acme/store"))
    assert hub.get(tid).approval.state == "approved"
