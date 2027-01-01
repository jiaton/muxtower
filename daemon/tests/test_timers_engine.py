"""Timers going off, with a set clock: claimed once, waiting for quiet beside the session's tasks, handed over, skipped
and counted, ended. Made-up data only."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.infra.bus import EventBus
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import PendingAction, TurnError
from muxtower.triggers import timer_loop
from muxtower.triggers.engine import TimerEngine
from muxtower.triggers.models import TriggerPatch
from muxtower.triggers.plans import Daily, EndReason, Once, PausedBy, RunBy, RunReason, RunState
from muxtower.triggers.run_store import Taken
from muxtower.triggers.timer_loop import TimerLoop
from tests.fakes import FakeTmux
from tests.timers import NOON, TEN, Hub


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Hub:
    return Hub(app, tmux, tmp_path)


def fail(kind: ErrorKind, resets_at: datetime | None = None) -> dict[str, object]:
    error = TurnError(kind=kind, since=datetime.now(UTC))
    return {"state": AgentState.ERROR, "pending": PendingAction(state=AgentState.ERROR, error=error,
                                                                resets_at=resets_at)}  # fmt: skip


# --- its time, and the session's queue --------------------------------------------------------------------


def test_its_time_comes_and_an_idle_session_gets_it_as_a_task(hub: Hub) -> None:
    agent = hub.agent()
    tid = hub.timer(agent)
    assert hub.at(9) == NOON + TEN and hub.held() == [] and hub.runs(tid) == []
    assert hub.at(10) == NOON + 2 * TEN
    [task] = hub.held()
    run = hub.run(tid)
    assert (task.to_id, task.from_label, task.run_id) == (agent, "trigger check-ci", run.id)
    assert task.text.splitlines()[:2] == [
        "[trigger check-ci] Run 1, planned 13:10. The owner's trigger, every 10 min.", "Look at the CI"
    ]  # fmt: skip
    assert (run.state, run.session_id, run.handed_at, run.late, run.reason) == (
        RunState.QUEUED, agent, NOON + TEN, False, None
    )  # fmt: skip
    assert hub.get(tid).plan.runs == 1  # type: ignore[union-attr]


def test_a_run_that_waits_does_not_hold_up_a_teammates_task(hub: Hub) -> None:
    agent, mate = hub.agent("builder"), hub.agent("mate")
    tid = hub.timer(agent)
    hub.says(agent, state=AgentState.BUSY)
    hub.at(10)
    assert hub.runs(tid) == [(None, "waiting", None, "busy", 1)] and hub.held() == []
    hub.app.state.team_tasks.send(mate, "", agent, "please look", wait=False)
    hub.says(agent)
    hub.at(11)  # the teammate's is before it, whenever it came
    assert [t.run_id for t in hub.held()] == [None]
    hub.taken()
    hub.at(12)
    assert [t.run_id for t in hub.held()] == [hub.run(tid).id]
    assert (hub.run(tid).late, hub.run(tid).reason, hub.run(tid).session_id) == (True, "busy", agent)


@pytest.mark.parametrize(
    ("fields", "why"),
    [
        ({"state": AgentState.BUSY}, "busy"),
        ({"state": AgentState.UNKNOWN}, "busy"),
        ({"state": AgentState.NEEDS_PERMISSION}, "prompt"),
        ({"state": AgentState.NEEDS_ANSWER}, "prompt"),
        ({"offline": True}, "offline"),
        ({"unsent": "typed"}, "draft"),
        (fail(ErrorKind.USAGE_LIMIT, datetime.now(UTC) + timedelta(hours=2)), "limit"),
        (fail(ErrorKind.LOGIN_REQUIRED), None),
    ],
)
def test_it_waits_while_its_session_is_not_quiet_and_says_why(
    hub: Hub, fields: dict[str, object], why: str | None
) -> None:
    agent = hub.agent()
    tid = hub.timer(agent)
    hub.says(agent, **fields)
    hub.at(10), hub.at(11)
    assert hub.runs(tid) == [(None, "waiting", None, why, 1)] and hub.held() == []
    assert hub.run(tid).session_id == agent
    hub.says(agent)
    hub.at(12)
    assert hub.runs(tid)[0][:2] == (1, "queued")


def test_after_a_failed_turn_it_goes_once_a_task_would(hub: Hub) -> None:
    """Else one failed run would be its last: three in a row could never pause it."""
    agent = hub.agent()
    tid = hub.timer(agent)
    hub.says(agent, **fail(ErrorKind.CONNECTION))
    hub.at(10)
    assert hub.runs(tid)[0][1:4] == ("waiting", None, None)  # no prompt is open: nothing untrue is said
    releases = hub.app.state.team_tasks.releases
    releases.now = lambda: datetime.now(UTC) + timedelta(minutes=6)
    hub.at(11)
    assert hub.runs(tid)[0][1] == "queued"


def test_times_that_come_while_it_waits_or_goes_are_skipped_and_counted(hub: Hub) -> None:
    agent = hub.agent()
    tid = hub.timer(agent)
    hub.says(agent, state=AgentState.BUSY)
    hub.at(10), hub.at(20)
    hub.says(agent)
    hub.at(21)
    hub.at(30)
    assert hub.at(40) == NOON + 5 * TEN
    assert hub.runs(tid) == [(1, "queued", None, "busy", 1), (None, "ended", "skipped", "previous", 3)]
    hub.over(tid)
    assert hub.at(45) == NOON + 5 * TEN  # the first time after it ended, on the same grid
    hub.at(50)
    assert hub.run(tid).number == 2 and hub.run(tid).planned_at == NOON + 5 * TEN


def test_asleep_over_three_times_it_runs_late_once(hub: Hub) -> None:
    tid = hub.timer(hub.agent())
    assert hub.at(35) == NOON + 4 * TEN
    assert hub.runs(tid) == [(1, "queued", None, "hub_off", 1), (None, "ended", "skipped", "hub_off", 2)]
    late = hub.store.runs.of(tid)[1]
    assert late.late and late.planned_at == NOON + TEN
    assert "Run 1, planned 13:10." in hub.held()[0].text
    hub.over(tid), hub.at(36)
    assert len(hub.runs(tid)) == 2


def test_two_loops_at_once_and_a_stop_between_give_one_run(hub: Hub) -> None:
    """A time skipped onto another's row has no claim of its own: the plan moves past it in the same transaction."""
    tid = hub.timer(hub.agent())
    other = TimerEngine(hub.service, hub.app.state.team_tasks)
    hub.clock = NOON + timedelta(minutes=35)
    both = threading.Barrier(2)

    def one(engine: TimerEngine) -> None:
        both.wait()
        engine.round()

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(one, [hub.engine, other]))
    expected = [(1, "queued", None, "hub_off", 1), (None, "ended", "skipped", "hub_off", 2)]
    assert hub.runs(tid) == expected and len(hub.held()) == 1
    TimerEngine(hub.service, hub.app.state.team_tasks).round()  # started again
    assert hub.runs(tid) == expected and len(hub.held()) == 1


def test_a_stop_while_its_time_is_claimed_leaves_nothing_half_done(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    tid = hub.timer(hub.agent())
    save, before = hub.store.plans.save, hub.store.plans.get(tid)
    monkeypatch.setattr(hub.store.plans, "save", lambda *a: (_ for _ in ()).throw(OSError("stopped")))
    hub.at(35)
    assert hub.runs(tid) == [] and hub.store.plans.get(tid) == before
    monkeypatch.setattr(hub.store.plans, "save", save)
    hub.at(35)
    assert [r[4] for r in hub.runs(tid)] == [1, 2] and len(hub.held()) == 1


def test_a_stop_while_it_is_handed_over_leaves_it_waiting(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    tid = hub.timer(hub.agent())
    tasks = hub.app.state.team_tasks
    add = tasks.add_run
    monkeypatch.setattr(tasks, "add_run", lambda *a: (_ for _ in ()).throw(OSError("stopped")))
    hub.at(10)
    assert hub.runs(tid) == [(None, "waiting", None, None, 1)] and hub.get(tid).plan.runs == 0  # type: ignore[union-attr]
    monkeypatch.setattr(tasks, "add_run", add)
    TimerEngine(hub.service, tasks).round()  # started again
    assert hub.runs(tid) == [(1, "queued", None, None, 1)] and len(hub.held()) == 1


def test_one_timers_trouble_does_not_stop_the_others(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    agent, other = hub.agent("a"), hub.agent("b")
    bad, good = hub.timer(agent, "aa-bad"), hub.timer(other, "good")
    move = hub.engine._move

    def moves(trigger: object, plan: object, now: datetime) -> None:
        if trigger.id == bad:  # type: ignore[attr-defined]
            raise OverflowError("date value out of range")
        move(trigger, plan, now)

    monkeypatch.setattr(hub.engine, "_move", moves)
    hub.at(10)
    assert hub.runs(good)[0][1] == "queued" and hub.runs(bad) == []


# --- the message, and its ends ----------------------------------------------------------------------------


def test_the_last_run_says_so_and_then_it_ends(hub: Hub) -> None:
    agent = hub.agent()
    mine, theirs = hub.own_timer(agent, runs=2), hub.timer(hub.agent("b"), ends={"runs": 1})
    hub.engine.has_tools = lambda session: True
    hub.at(10)
    texts = {t.from_label: t.text for t in hub.held()}
    assert texts["trigger own-check"].endswith(
        "\n\nNothing new? Call change_trigger own-check nothing_new and end without a report."
        " All done? Call it with done."
    )
    assert "Your own timer, every 10 min." in texts["trigger own-check"]
    assert "This is the last run (1 of 1): the owner's end." in texts["trigger check-ci"]
    assert hub.get(theirs).plan.next_at is None and hub.get(theirs).plan.ended is None  # type: ignore[union-attr]
    hub.over(mine), hub.over(theirs)
    assert hub.get(theirs).plan.ended.why is EndReason.RUNS  # type: ignore[union-attr]
    hub.at(20)
    last = next(t.text for t in hub.held())
    assert "This is the last run (2 of 2). To go on, call create_trigger with the same name (own-check)." in last
    assert last.endswith("end without a report.")
    hub.over(mine)
    assert hub.get(mine).plan.ended.why is EndReason.RUNS and hub.at(60) is None  # type: ignore[union-attr]


def test_without_muxtowers_tools_it_is_not_told_to_call_them(hub: Hub) -> None:
    hub.timer(hub.agent())
    hub.engine.has_tools = lambda session: False
    hub.at(10)
    assert "change_trigger" not in hub.held()[0].text


def test_its_last_day_ends_it(hub: Hub) -> None:
    tid = hub.timer(hub.agent(), when={"kind": "daily", "time": "13:30"}, ends={"on": "2027-01-05"})
    hub.at(30), hub.over(tid)
    hub.at(30 + 24 * 60)
    assert "This is the last run (its last day is 2027-01-05): the owner's end." in hub.held()[0].text
    hub.over(tid)
    assert hub.get(tid).plan.ended.why is EndReason.DATE  # type: ignore[union-attr]


def test_a_single_time_says_nothing_of_an_end_and_ends_once_over(hub: Hub) -> None:
    hub.engine.has_tools = lambda session: True
    tid = hub.timer(hub.agent(), when={"kind": "once", "at": "2027-01-04T14:00:00"})
    hub.at(60)
    assert hub.held()[0].text == ("[trigger check-ci] Run 1, planned 14:00. The owner's trigger, once.\nLook at the CI")
    assert hub.get(tid).plan.ended is None  # type: ignore[union-attr]
    hub.over(tid)
    assert hub.get(tid).plan.ended.why is EndReason.ONCE  # type: ignore[union-attr]


def test_a_text_its_session_would_run_as_a_command_is_not_handed_over(hub: Hub) -> None:
    agent = hub.agent()
    tid = hub.timer(agent)
    hub.says(agent, login_terminal=True)  # a sign-in: no agent would read it
    hub.at(10)
    assert hub.runs(tid)[0][1:3] == ("ended", "failed") and hub.held() == []


# --- nobody there -----------------------------------------------------------------------------------------


def test_a_role_nobody_holds_skips_the_run_and_pushes_at_most_once_an_hour(hub: Hub) -> None:
    hub.agent("b", "tester")
    tid = hub.timer("buyer@acme/deals")
    hub.at(10)
    assert hub.runs(tid) == [(None, "waiting", None, None, 1)] and hub.pushes == []  # it may be listed again shortly
    hub.seconds = 121
    hub.at(12)
    assert hub.runs(tid) == [(None, "ended", "skipped", "no_session", 1)] and len(hub.pushes) == 1
    assert "buyer@acme/deals" in hub.pushes[0][1]
    for n in range(2, 8):
        hub.at(10 * n)
        hub.seconds += 121
        hub.at(10 * n + 3)
    assert hub.runs(tid) == [(None, "ended", "skipped", "no_session", 7)] and len(hub.pushes) == 2


def test_a_role_two_hold_for_a_moment_loses_no_single_time(hub: Hub) -> None:
    first, second = hub.agent("a", "buyer"), hub.agent("b", "buyer")
    passed_on = hub.timer("buyer@acme/deals", "a-single", when={"kind": "once", "at": "2027-01-04T13:10:00"})
    hub.at(10)
    hub.seconds = 119
    hub.at(11)
    assert hub.runs(passed_on) == [(None, "waiting", None, None, 1)] and hub.pushes == []
    hub.app.state.teams.set_role(first, "keeper", None)
    hub.at(12)
    assert hub.held()[0].to_id == second


def test_a_role_two_hold_for_long_skips_the_run(hub: Hub) -> None:
    hub.agent("a", "buyer"), hub.agent("b", "buyer")
    tid = hub.timer("buyer@acme/deals")
    hub.at(10)
    hub.seconds = 121
    hub.at(12)
    assert hub.runs(tid) == [(None, "ended", "skipped", "no_session", 1)] and len(hub.pushes) == 1


def test_a_waiting_run_follows_its_role(hub: Hub) -> None:
    first, second = hub.agent("a", "buyer"), hub.agent("b", "keeper")
    tid = hub.timer("buyer@acme/deals")
    hub.says(first, state=AgentState.BUSY)
    hub.at(10)
    assert hub.run(tid).session_id == first
    hub.app.state.teams.set_role(first, "keeper", None)
    hub.app.state.teams.set_role(second, "buyer", None)
    hub.at(11)
    assert hub.held()[0].to_id == second == hub.run(tid).session_id


def test_a_project_renamed_while_a_run_waits(hub: Hub) -> None:
    agent = hub.agent("a", "buyer")
    tid = hub.timer("buyer@acme/deals")
    hub.says(agent, state=AgentState.BUSY)
    hub.at(10)
    hub.app.state.teams.set_project(agent, "acme/offers", rename=True)
    assert hub.get(tid).action.to == "buyer@acme/offers"  # type: ignore[union-attr]
    hub.says(agent)
    hub.at(11)
    assert hub.runs(tid) == [(1, "queued", None, "busy", 1)] and hub.held()[0].to_id == agent


@pytest.mark.parametrize("handed", [False, True])
def test_continued_in_a_terminal_it_moves_along(hub: Hub, handed: bool) -> None:
    old, new = hub.agent("old"), hub.agent("new")
    owners, own = hub.timer(old), hub.own_timer(old)
    hub.says(old, state=AgentState.BUSY)
    hub.at(10)
    if handed:
        hub.says(old)
        hub.at(11)
    else:  # archived meanwhile, and on its way
        hub.engine.continuing = lambda sid: sid == old
        hub.says(old, archived_at=NOON)
        hub.at(11)
    assert hub.get(owners).enabled and hub.get(own).plan.ended is None  # type: ignore[union-attr]
    hub.store.reaim(old, new)
    hub.at(12), hub.taken(), hub.at(13)
    hub.taken() if handed else None
    for tid in (owners, own):
        assert hub.get(tid).action.to == new and hub.run(tid).session_id == new  # type: ignore[union-attr]
    assert hub.get(own).origin.session_id == new
    with hub.store.db.connect() as conn:
        assert {r["to_id"] for r in conn.execute("SELECT to_id FROM team_tasks WHERE run_id IS NOT NULL")} == {new}


def test_an_archived_session_ends_its_agents_timer_and_pauses_the_owners_once(hub: Hub) -> None:
    agent = hub.agent()
    owners, own = hub.timer(agent), hub.own_timer(agent)
    hub.says(agent, state=AgentState.BUSY)
    hub.at(10)
    hub.says(agent, archived_at=NOON)
    hub.at(11), hub.at(12), hub.at(200)
    paused, ended = hub.get(owners), hub.get(own)
    assert (paused.enabled, paused.paused_by, paused.plan.next_at) == (False, PausedBy.ARCHIVED, None)  # type: ignore[union-attr]
    assert ended.plan.ended.why is EndReason.ARCHIVED and ended.enabled  # type: ignore[union-attr]
    assert hub.pushes == [("check-ci", "check-ci paused: its session was archived")]
    assert hub.runs(owners) == [(None, "ended", "skipped", "paused", 1)]
    assert hub.runs(own) == [(None, "ended", "skipped", "ended", 1)]


# --- what an older daemon left ----------------------------------------------------------------------------


def test_enabled_is_what_counts_whatever_else_is_kept(hub: Hub) -> None:
    agent = hub.agent()
    tid = hub.timer(agent)
    hub.says(agent, state=AgentState.BUSY)
    hub.at(10)
    hub.store.update(tid, TriggerPatch(enabled=False))  # an older daemon knows no plan
    hub.at(25)
    assert hub.runs(tid) == [(None, "ended", "skipped", "paused", 1)]
    assert hub.get(tid).plan.next_at is None  # type: ignore[union-attr]
    hub.says(agent)
    hub.store.update(tid, TriggerPatch(enabled=True))
    assert hub.at(27) == NOON + 3 * TEN and len(hub.runs(tid)) == 1  # from now on: what was missed is not run


def test_paused_here_and_switched_on_by_an_older_daemon(hub: Hub) -> None:
    tid = hub.timer(hub.agent())
    row = hub.store.plans.get(tid)
    hub.store.plans.save(tid, replace(row, paused_by=PausedBy.FAILURES, next_at=NOON + TEN))
    hub.at(25)
    plan = hub.store.plans.get(tid)
    assert plan.paused_by is None and plan.next_at == NOON + 3 * TEN and hub.runs(tid) == []


def test_an_action_only_an_older_daemon_sets_pauses_it_and_says_why(hub: Hub) -> None:
    tid = hub.timer(hub.agent())
    hub.store.update(tid, TriggerPatch.model_validate({"action": {"kind": "notify"}}))
    hub.at(10), hub.at(20)
    assert not hub.get(tid).enabled and hub.runs(tid) == [] and len(hub.pushes) == 1


def test_a_rejected_timer_never_runs_until_it_is_approved_again(hub: Hub) -> None:
    agent = hub.agent()
    tid = hub.own_timer(agent)
    with hub.store.db.connect() as conn:  # an older daemon's card, answered no
        conn.execute("UPDATE triggers SET approval = 'rejected' WHERE id = ?", (tid,))
    hub.at(10)
    assert hub.runs(tid) == [] and hub.press(tid, 409)["detail"] == "own-check is not approved"
    content = hub.get(tid).content
    hub.client.post(f"/v1/triggers/{tid}/approve", headers=hub.auth, json={"content": content})
    assert hub.get(tid).approval.state == "not_needed"
    with hub.store.db.connect() as conn:  # still pending for an older daemon: approved, outside events would fire it
        assert conn.execute("SELECT approval FROM triggers").fetchone()["approval"] == "pending"
    assert hub.at(25) == NOON + 3 * TEN and hub.runs(tid) == []


def test_rejected_while_a_run_waits_it_is_not_handed_over(hub: Hub) -> None:
    """On an older daemon, which shows a card for it, the owner said no."""
    agent = hub.agent()
    tid = hub.own_timer(agent)
    hub.says(agent, state=AgentState.BUSY)
    hub.at(10)
    with hub.store.db.connect() as conn:
        conn.execute("UPDATE triggers SET approval = 'rejected' WHERE id = ?", (tid,))
    hub.says(agent)
    hub.at(11)
    assert hub.held() == [] and hub.runs(tid) == [(None, "ended", "skipped", "paused", 1)]
    assert hub.get(tid).plan.next_at is None and hub.at(20) is None  # type: ignore[union-attr]


@pytest.mark.parametrize("column", ["enabled = 0", "approval = 'rejected'"])
def test_switched_off_between_the_look_and_the_hand_over(
    hub: Hub, monkeypatch: pytest.MonkeyPatch, column: str
) -> None:
    hub.own_timer(hub.agent())
    look = hub.engine.look

    def looks(trigger_id: str, now: datetime) -> None:
        look(trigger_id, now)
        with hub.store.db.connect() as conn:
            conn.execute(f"UPDATE triggers SET {column}")  # noqa: S608

    monkeypatch.setattr(hub.engine, "look", looks)
    hub.at(10)
    assert len(hub.store.runs.open()) == 1 and hub.held() == []


def test_what_is_left_of_a_trigger_an_older_daemon_deleted_goes_but_for_its_number(hub: Hub) -> None:
    agent = hub.agent()
    tid = hub.timer(agent)
    hub.at(10), hub.over(tid), hub.at(20)
    with hub.store.db.connect() as conn:
        conn.execute("DELETE FROM triggers WHERE id = ?", (tid,))
    hub.taken()
    engine = TimerEngine(hub.service, hub.app.state.team_tasks)
    engine.round()
    assert hub.store.plans.get(tid) is None and hub.store.runs.open() == []
    assert hub.store.runs.in_session(agent, 50) == [] and hub.store.runs.orphans() == set()
    assert hub.store.runs.next_number("trg_new", "check-ci") == 3


# --- the chain, and the loop ------------------------------------------------------------------------------


def test_a_trigger_in_the_chain_does_not_go_off_again(hub: Hub) -> None:
    runs = hub.store.runs
    first = runs.claim("a", "a", RunBy.PLAN, NOON)
    second = runs.claim("b", "b", RunBy.PLAN, NOON, runs.chain(first.id))
    assert runs.chain(second.id) == ["a", "b"]
    runs.drop(first.id, NOON, RunReason.ENDED)
    assert runs.claim("a", "a", RunBy.PLAN, NOON + TEN, runs.chain(second.id)) is Taken.CHAIN


async def test_the_loop_acts_first_sleeps_until_the_next_time_and_wakes_on_a_change(hub: Hub) -> None:
    agent = hub.agent()
    tid = hub.timer(agent)
    hub.clock = NOON + TEN
    hub.says(agent, state=AgentState.BUSY)
    bus, loop = EventBus(), TimerLoop(hub.engine, lambda: True)
    slept: list[float] = []
    sleep = loop._sleep
    loop._sleep = lambda following: slept.append(sleep(following)) or 30.0  # type: ignore[method-assign, func-returns-value]

    async def until(state: str | None) -> None:
        async with asyncio.timeout(5):
            while (hub.runs(tid) or [(None, None)])[-1][1] != state:
                await asyncio.sleep(0.01)

    running = asyncio.create_task(loop.run_loop(bus))
    try:
        await until("waiting")  # due before it started
        while not slept:
            await asyncio.sleep(0.01)
        hub.says(agent)
        bus.publish("sessions", None)
        await until("queued")
        await asyncio.to_thread(hub.over, tid)
        hub.clock = NOON + 2 * TEN
        loop.wake()
        await until("queued")
        assert slept[0] == 30.0  # a run waits
    finally:
        running.cancel()
    loop._waits = False
    assert sleep(hub.clock + timedelta(seconds=7)) == 7 and sleep(None) == 60 == sleep(hub.clock + timedelta(hours=2))


async def test_changes_of_sessions_wake_it_only_while_a_run_waits_and_once_a_second(
    hub: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(timer_loop, "GAP", 0.2)
    agent = hub.agent()
    tid = hub.timer(agent)
    hub.clock = NOON + TEN
    rounds, one = [], hub.engine.round

    def counted() -> datetime | None:
        rounds.append(1)
        found: datetime | None = one()
        return found

    monkeypatch.setattr(hub.engine, "round", counted)
    bus, loop = EventBus(), TimerLoop(hub.engine, lambda: True)

    async def storm() -> int:
        """Rounds in half a second of a hundred frames."""
        await asyncio.sleep(0.3)
        before = len(rounds)
        for _ in range(100):
            bus.publish("sessions", None)
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.3)
        return len(rounds) - before

    hub.says(agent, state=AgentState.BUSY)
    running = asyncio.create_task(loop.run_loop(bus))
    try:
        waiting = await storm()
        assert 1 <= waiting <= 6, waiting
        hub.says(agent)
        await asyncio.to_thread(hub.engine.round)
        hub.taken()
        hub.store.runs.set(hub.run(tid).id, [RunState.QUEUED], state=RunState.GOING)
        loop.wake()
        assert await storm() == 0  # going, for hours maybe
    finally:
        running.cancel()


async def test_a_node_runs_none(hub: Hub) -> None:
    tid = hub.timer(hub.agent())
    hub.clock = NOON + TEN
    running = asyncio.create_task(TimerLoop(hub.engine, lambda: False).run_loop(EventBus()))
    await asyncio.sleep(0.05)
    running.cancel()
    assert hub.runs(tid) == []


def test_a_wall_clock_time_stays_when_the_clocks_change(hub: Hub) -> None:
    hub.clock = datetime(2027, 3, 27, 9, tzinfo=UTC)  # the clocks go forward in Berlin that night
    tid = hub.own_timer(hub.agent(), when=Daily(time="09:00"), on=date(2027, 4, 30))
    row = hub.store.plans.get(tid)
    hub.store.plans.save(tid, replace(row, next_at=datetime(2027, 3, 28, 7, tzinfo=UTC)))
    hub.clock = datetime(2027, 3, 28, 7, tzinfo=UTC)
    assert hub.engine.round() == datetime(2027, 3, 29, 7, tzinfo=UTC)
    assert "planned 09:00" in hub.held()[0].text


def test_a_single_time_is_not_lost_to_a_run_now(hub: Hub) -> None:
    tid = hub.own_timer(hub.agent(), when=Once(at=NOON + TEN))
    hub.clock = NOON + timedelta(minutes=9)
    hub.press(tid)
    hub.at(10), hub.at(11)
    assert hub.runs(tid) == [(1, "queued", None, None, 1)]
    hub.over(tid), hub.at(12)
    assert hub.runs(tid)[-1] == (2, "queued", None, "previous", 1) and hub.run(tid).late
