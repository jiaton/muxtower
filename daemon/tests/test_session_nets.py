"""What holds a trigger back that goes by what sessions do and runs a lot without the owner: round again at once it does
not go, ten rounds in an hour pause it, fifty runs in a day slow it down. Made-up data only."""

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict
from muxtower.runtimes.models import AgentState
from muxtower.triggers.models import NewTrigger, NotifyAction
from muxtower.triggers.nets import AWAY, HOURLY_AFTER, ROUNDS, SLOW_AFTER
from muxtower.triggers.plan_store import stamp
from muxtower.triggers.plans import Every, NewPlan, PausedBy, RunBy, RunResult, RunState
from tests.fakes import FakeTmux
from tests.session_doings import Doings
from tests.session_triggers import events, made, row_of, takes_events
from tests.timers import Hub

MINUTE, HOUR = timedelta(minutes=1), timedelta(hours=1)


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Hub:
    hub = takes_events(Hub(app, tmux, tmp_path))
    hub.app.state.session_causes.clock = lambda: hub.seconds
    return hub


@pytest.fixture
def do(hub: Hub) -> Doings:
    return Doings(hub)


@pytest.fixture
def pushes(hub: Hub) -> list[str]:
    told: list[str] = []
    hub.service.push = lambda _name, text: told.append(text) or 1  # type: ignore[func-returns-value]
    return told


def came(hub: Hub, tid: str, session: str = "made-up", round_: bool = False) -> None:
    """Something its sessions did, as the finder keeps it."""
    hub.clock += timedelta(seconds=1)
    what = (session, "finished", stamp(hub.clock), "writer", f'session_id="{session}" writer finished')
    hub.store.runs.events.add(tid, *what, came_round=round_)


def goes(hub: Hub, tid: str, round_: bool = False) -> str | None:
    """Something happens, and a round of the timers: the message that went in, its run over. None: none did."""
    came(hub, tid, round_=round_)
    hub.engine.round()
    held = hub.held()
    if not held:
        return None
    hub.over(tid)
    return str(held[0].text)


def many(hub: Hub, tid: str, count: int, apart: timedelta = MINUTE) -> None:
    for _ in range(count):
        assert goes(hub, tid) is not None
        hub.clock += apart - timedelta(seconds=1)


def led(hub: Hub, session: str, *chain: str, direct: bool) -> None:
    """What the present turn there came from."""
    with hub.store.db.connect() as conn:
        conn.execute("INSERT INTO session_causes (session_id, chain, direct) VALUES (?, ?, ?) ON CONFLICT (session_id)"
                     " DO UPDATE SET chain = excluded.chain, direct = excluded.direct",
                     (session, "[" + ", ".join(f'"{t}"' for t in chain) + "]", int(direct)))  # fmt: skip


def writes(hub: Hub, session: str) -> None:
    """The owner, there."""
    hub.says(session, state=AgentState.IDLE, owner_wrote_at=hub.clock)


# --- straight of its own run -----------------------------------------------------------------------------


def test_what_comes_straight_of_its_own_run_does_not_set_it_off(hub: Hub, do: Doings, pushes: list[str]) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid, other = made(hub, pm, events(writer)), made(hub, pm, events(writer), name="other")
    do.look()
    do.works(writer)
    led(hub, writer, other, tid, direct=True)
    do.look()
    do.replies(writer, "Done")
    led(hub, writer, tid, direct=True)
    do.look()
    assert do.kept(tid) == [] and do.kept(other) == [("writer", "finished")]
    run = hub.run(tid)
    assert (run.by, run.state, run.result, run.reason, run.stopped, run.round) == (
        RunBy.EVENT, RunState.ENDED, RunResult.SKIPPED, None, "round", None,
    )  # fmt: skip
    assert hub.get(tid).enabled and pushes == []
    do.finishes(writer, "And again")  # in the same turn's cause
    do.look()
    assert len(hub.runs(tid)) == 1 and hub.run(tid).times == 2


def test_by_way_of_an_agents_message_it_goes_and_is_counted(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    for n in (1, 2):
        do.works(writer)
        led(hub, writer, tid, "trg_else", direct=False)
        do.replies(writer, f"Done {n}")
        do.look()
        do.told(tid)
        assert hub.run(tid).round == n and hub.run(tid).stopped is None
        assert hub.store.runs.chain(hub.run(tid).id) == ["trg_else", tid]


def test_two_that_face_each_other_go_round_once(hub: Hub, do: Doings) -> None:
    """A wakes writer when pm finishes, B wakes pm when writer finishes. By the real way in."""
    writer, pm = hub.agent("writer"), hub.agent("pm")
    a, b = made(hub, writer, events(pm), name="a"), made(hub, pm, events(writer), name="b")
    do.look()
    went = []
    do.finishes(pm, "Said 0")
    for n in range(1, 6):
        do.look()
        hub.engine.round()
        hub.app.state.team_tasks.deliver()
        hub.seconds += 60
        open_ = [r for r in hub.store.runs.open() if r.state is RunState.GOING]
        for run in open_:
            went.append(run.name)
            assert run.session_id is not None
            do.works(run.session_id, "its message")
            do.replies(run.session_id, f"Said {n}")
            assert hub.engine.end(run, RunResult.FINISHED)
    assert went == ["a", "b"] and hub.run(a).stopped == "round" and hub.run(b).stopped is None


def test_a_session_that_is_gone_is_told_whatever_led_to_its_turn(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    led(hub, writer, tid, direct=True)
    hub.says(writer, state=AgentState.IDLE, archived_at=hub.clock)
    do.look()
    assert do.kept(tid) == [("writer", "ended")]


# --- ten rounds in an hour -------------------------------------------------------------------------------


def test_ten_rounds_in_an_hour_pause_it_and_what_came_goes_with_go_on(hub: Hub, pushes: list[str]) -> None:
    tid = made(hub, hub.agent("pm"), events("made-up"))
    texts = []
    for _ in range(ROUNDS):
        texts.append(goes(hub, tid, round_=True))
        hub.clock += 5 * MINUTE
    assert [hub.store.runs.of(tid)[-n].round for n in range(1, 11)] == list(range(1, 11))
    said = [text is not None and "within an hour without the owner" in text for text in texts]
    assert said == [False] * 5 + [True] * 5 and "time 6 within" in str(texts[5])
    assert goes(hub, tid, round_=True) is None
    trigger = hub.get(tid)
    assert (trigger.enabled, trigger.paused_by, trigger.needs_owner) == (False, PausedBy.ROUNDS, "rounds")
    assert pushes == ["tell-me paused: 10 rounds in an hour without you"]
    hub.engine.round()
    assert len(pushes) == 1 and len(hub.store.runs.events.waiting(tid)) == 1 and len(hub.runs(tid)) == 10
    hub.patch(tid, enabled=True)
    hub.clock += timedelta(seconds=1)
    hub.engine.round()
    assert len(hub.held()) == 1 and hub.run(tid).round == 1  # counted from then
    hub.over(tid)
    for _ in range(ROUNDS - 1):
        assert goes(hub, tid, round_=True) is not None
    assert goes(hub, tid, round_=True) is None and len(pushes) == 2  # each pause is told, also within the hour


def test_slower_rounds_and_runs_that_are_none_never_pause_it(hub: Hub) -> None:
    tid = made(hub, hub.agent("pm"), events("made-up"))
    for _ in range(ROUNDS + 4):
        assert goes(hub, tid, round_=True) is not None
        hub.clock += 7 * MINUTE  # nine in an hour
    other = made(hub, hub.agent("tl"), events("made-up"), name="other")
    many(hub, other, ROUNDS + 4)
    assert hub.get(tid).enabled and hub.get(other).enabled and hub.run(other).round is None


def test_runs_that_are_no_rounds_are_not_counted_with_them(hub: Hub) -> None:
    """Ten ordinary ones within the hour, then its first round: that one goes, and is the first."""
    tid = made(hub, hub.agent("pm"), events("made-up"))
    many(hub, tid, ROUNDS)
    assert goes(hub, tid, round_=True) is not None
    assert hub.run(tid).round == 1 and hub.get(tid).enabled


def test_a_round_that_joins_a_run_that_waits_pauses_it_too(hub: Hub) -> None:
    pm = hub.agent("pm")
    tid = made(hub, pm, events("made-up"))
    for _ in range(ROUNDS):
        goes(hub, tid, round_=True)
    hub.says(pm, state=AgentState.BUSY)
    came(hub, tid)
    hub.engine.round()
    assert hub.run(tid).state is RunState.WAITING
    run, trigger = hub.run(tid), hub.get(tid)
    came(hub, tid, round_=True)
    with hub.store.db.transaction():  # handed over before the next look
        assert hub.engine._numbered(trigger, run, hub.clock, state=RunState.QUEUED, session_id=pm) is None
    hub.says(pm, state=AgentState.IDLE)
    hub.engine.round()
    assert hub.get(tid).paused_by is PausedBy.ROUNDS and hub.held() == []
    assert len(hub.store.runs.events.waiting(tid)) == 2


def test_a_circle_by_way_of_a_script_is_slowed_down(hub: Hub, do: Doings) -> None:
    """An agent runs `muxtower trigger NAME`, which wakes the other: nothing tells what led to it."""
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    body = {
        "name": "script",
        "instruction": "Go on",
        "action": {"kind": "deliver", "to": writer},
        "rate_per_hour": None,
    }
    assert hub.client.post("/v1/triggers", headers=hub.auth, json=body).status_code == 201
    do.look()
    for n in range(SLOW_AFTER):
        hub.client.post("/v1/triggers/fire", headers=hub.auth, json={"name": "script", "payload": {"n": n}})
        hub.app.state.team_tasks.deliver()
        hub.seconds += 60
        do.works(writer, "its message")
        do.replies(writer, f"Said {n}")
        do.look(20)
        assert "writer" in do.told(tid)
    assert hub.run(tid).round is None and hub.get(tid).enabled
    slowed = hub.get(tid).slowed
    assert slowed is not None and slowed.gap == 600


# --- slowed down -----------------------------------------------------------------------------------------


def test_after_fifty_runs_in_a_day_one_in_ten_minutes_and_all_of_it_in_one(hub: Hub, pushes: list[str]) -> None:
    tid = made(hub, hub.agent("pm"), events("made-up"))
    many(hub, tid, SLOW_AFTER - 1)
    assert hub.get(tid).slowed is None and hub.get(tid).runs_24h == SLOW_AFTER - 1
    many(hub, tid, 1)
    last = hub.run(tid).handed_at
    slowed = hub.get(tid).slowed
    assert last is not None and slowed is not None
    assert (slowed.gap, slowed.runs, slowed.next_from) == (600, SLOW_AFTER, last + 10 * MINUTE)
    came(hub, tid)
    assert hub.engine.round() == last + 10 * MINUTE  # the loop wakes by itself
    came(hub, tid)
    hub.clock = last + 10 * MINUTE - timedelta(seconds=1)
    hub.engine.round()
    assert hub.held() == []
    hub.clock = last + 10 * MINUTE
    hub.engine.round()
    assert str(hub.held()[0].text).count("writer finished") == 2 and pushes == []
    hub.over(tid)
    hub.clock += 11 * MINUTE
    assert (told := hub.get(tid).slowed) is not None and told.next_from is None


def test_spread_over_more_than_a_day_it_is_never_slowed(hub: Hub) -> None:
    tid = made(hub, hub.agent("pm"), events("made-up"))
    many(hub, tid, SLOW_AFTER + 10, apart=30 * MINUTE)
    assert hub.get(tid).slowed is None and hub.get(tid).runs_24h == 48


def test_it_stays_slowed_and_comes_to_the_hour_however_the_day_moves_on(hub: Hub) -> None:
    tid = made(hub, hub.agent("pm"), events("made-up"))
    many(hub, tid, SLOW_AFTER, apart=24 * MINUTE)  # in 20 hours
    many(hub, tid, HOURLY_AFTER - 1, apart=12 * MINUTE)
    assert (slowed := hub.get(tid).slowed) is not None and slowed.gap == 600
    many(hub, tid, 1, apart=12 * MINUTE)
    assert (slowed := hub.get(tid).slowed) is not None and slowed.gap == 3600
    assert goes(hub, tid) is None
    hub.clock += 3 * timedelta(days=1)
    assert goes(hub, tid) is not None
    assert (slowed := hub.get(tid).slowed) is not None and slowed.gap == 3600  # never fast again by itself


def slow(hub: Hub, to: str, *watched: str, **more: Any) -> str:
    tid = made(hub, to, events(*watched), **more)
    hub.app.state.trigger_events.look()
    many(hub, tid, SLOW_AFTER)
    assert hub.get(tid).slowed is not None and goes(hub, tid) is None
    return tid


@pytest.mark.parametrize("at", ["target", "watched", "elsewhere"])
def test_the_owner_writing_there_takes_it_off_and_elsewhere_does_not(hub: Hub, do: Doings, at: str) -> None:
    where = {name: hub.agent(name) for name in ("target", "watched", "elsewhere")}
    for session in where.values():
        writes(hub, session)
    tid = slow(hub, where["target"], where["watched"])
    writes(hub, where[at])
    do.look()
    assert (hub.get(tid).slowed is None) is (at != "elsewhere")
    hub.engine.round()
    assert len(hub.held()) == (at != "elsewhere")
    if at != "elsewhere":
        hub.over(tid)
        many(hub, tid, SLOW_AFTER - 2)
        assert hub.get(tid).slowed is None  # counted from then


@pytest.mark.parametrize("act", ["full pace", "run now", "changed", "paused and on"])
def test_so_does_what_they_do_with_it(hub: Hub, act: str) -> None:
    tid = slow(hub, hub.agent("pm"), "made-up")
    if act == "full pace":
        answer = hub.client.post(f"/v1/triggers/{tid}/full-pace", headers=hub.auth)
        assert answer.status_code == 200 and answer.json()["slowed"] is None
        hub.engine.round()
        assert len(hub.held()) == 1
    elif act == "run now":
        hub.press(tid)
    elif act == "changed":
        hub.patch(tid, instruction="Look again")
    else:
        hub.patch(tid, enabled=False)
        hub.patch(tid, enabled=True)
    assert hub.get(tid).slowed is None


def test_full_pace_where_nothing_is_slowed_changes_nothing(hub: Hub) -> None:
    tid = made(hub, hub.agent("pm"), events("made-up"))
    many(hub, tid, 30)
    before = hub.store.nets.stand(tid)
    assert hub.client.post(f"/v1/triggers/{tid}/full-pace", headers=hub.auth).status_code == 200
    assert hub.store.nets.stand(tid) == before


def test_a_loop_that_starts_a_new_session_each_time_is_slowed(hub: Hub, do: Doings) -> None:
    """A session first listed is no sign of the owner."""
    first = hub.agent("first")
    project = next(m.project for m in hub.app.state.teams.members() if m.session.id == first)
    tid = made(hub, hub.agent("pm"), events(project=project))
    for n in range(SLOW_AFTER):
        new = hub.agent(f"new-{n}")
        assert hub.app.state.directory.find(new).owner_wrote_at is not None  # as it was made
        do.look()
        do.finishes(new, "Done")
        do.look()
        assert "Look at what it says" in do.told(tid)
        hub.unlisted.add(new)
    assert hub.store.nets.stand(tid).owner_at is None
    assert (slowed := hub.get(tid).slowed) is not None and slowed.runs == SLOW_AFTER
    hub.clock += MINUTE
    writes(hub, first)
    do.look()
    hub.clock += MINUTE
    writes(hub, first)  # one real writing, in any of them
    do.look()
    assert hub.get(tid).slowed is None


# --- no sign of the owner --------------------------------------------------------------------------------


def test_with_no_sign_of_the_owner_for_two_weeks_it_pauses_as_something_comes(
    hub: Hub, do: Doings, pushes: list[str]
) -> None:
    """Nothing known of them: counted from its start."""
    tid = made(hub, hub.agent("pm"), events("made-up"))
    hub.clock += AWAY - MINUTE
    assert goes(hub, tid) is not None
    hub.clock += MINUTE
    hub.engine.round()
    assert hub.get(tid).enabled  # nothing happened to it
    assert goes(hub, tid) is None
    assert (hub.get(tid).paused_by, hub.get(tid).needs_owner) == (PausedBy.AWAY, "away")
    assert pushes == ["tell-me paused: no sign of you for 14 days"] and len(hub.store.runs.events.waiting(tid)) == 1


@pytest.mark.parametrize("sign", ["a session", "another trigger"])
def test_any_sign_of_them_anywhere_counts(hub: Hub, do: Doings, sign: str) -> None:
    elsewhere = hub.agent("elsewhere")
    writes(hub, elsewhere)
    tid, timer = made(hub, hub.agent("pm"), events("made-up")), hub.timer(elsewhere, "its-clock")
    do.look()
    hub.clock += AWAY - HOUR
    if sign == "a session":
        writes(hub, elsewhere)
        do.look()
    else:
        hub.patch(timer, instruction="Look again")
    hub.clock += 2 * HOUR
    assert goes(hub, tid) is not None


def test_two_weeks_at_one_an_hour_pause_it_though_they_are_about(hub: Hub, pushes: list[str]) -> None:
    tid = made(hub, hub.agent("pm"), events("made-up"))
    other = hub.timer(hub.agent("elsewhere"), "its-clock")
    hub.store.nets.owner(tid, hub.clock)
    with hub.store.db.connect() as conn:
        conn.execute("UPDATE trigger_nets SET slowed_since = ?, hourly_since = ? WHERE trigger_id = ?",
                     (stamp(hub.clock), stamp(hub.clock), tid))  # fmt: skip
    hub.clock += AWAY - MINUTE
    hub.patch(other, instruction="Look again")
    assert goes(hub, tid) is not None
    hub.clock += HOUR
    assert goes(hub, tid) is None and hub.get(tid).paused_by is PausedBy.AWAY
    assert pushes == ["tell-me paused: 14 days at one run an hour without you"]


# --- the clock, a restart --------------------------------------------------------------------------------


@pytest.mark.parametrize("moved", [timedelta(hours=-1), timedelta(days=-3), timedelta(hours=1)])
def test_the_clock_moved_neither_stops_it_nor_lets_it_run_away(hub: Hub, moved: timedelta) -> None:
    tid = slow(hub, hub.agent("pm"), "made-up")
    hub.clock += moved
    went = 0
    for _ in range(60):
        went += goes(hub, tid) is not None
        hub.clock += MINUTE
    assert 5 <= went <= 8


def test_rounds_are_counted_though_the_owner_was_there_later_than_now(hub: Hub) -> None:
    tid = made(hub, hub.agent("pm"), events("made-up"))
    hub.store.nets.owner(tid, hub.clock + timedelta(days=3))
    for _ in range(ROUNDS):
        assert goes(hub, tid, round_=True) is not None
    assert goes(hub, tid, round_=True) is None


# --- the switch ------------------------------------------------------------------------------------------


def off(hub: Hub, tid: str, status: int = 200, hold_back: bool | None = False) -> dict[str, Any]:
    when = row_of(hub, tid).when
    assert when is not None
    plan = {"when": None, "events": when.model_dump(mode="json"), "hold_back": hold_back}
    return hub.patch(tid, status, plan=plan)


def test_off_neither_rounds_nor_runs_nor_weeks_hold_it(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = slow(hub, pm, writer)
    assert off(hub, tid)["plan"]["hold_back"] is False and hub.get(tid).slowed is None
    hub.engine.round()
    hub.over(tid)
    for _ in range(SLOW_AFTER + 10):
        assert goes(hub, tid, round_=True) is not None
    assert hub.run(tid).round is None and hub.get(tid).slowed is None and hub.get(tid).runs_24h == 111
    hub.clock += 2 * AWAY
    assert goes(hub, tid) is not None
    do.later()
    do.works(writer)
    led(hub, writer, tid, direct=True)
    do.replies(writer, "Done")
    do.look()
    assert hub.run(tid).stopped == "round"  # that one stays
    assert off(hub, tid, hold_back=None)["plan"]["hold_back"] is False  # left out: as it is
    assert off(hub, tid, hold_back=True)["plan"]["hold_back"] is True
    many(hub, tid, SLOW_AFTER - 1)
    assert hub.get(tid).slowed is None  # counted from then


def test_off_while_paused_it_stays_paused_until_go_on(hub: Hub) -> None:
    """And so with any other change: what waits is kept for that tap."""
    tid = made(hub, hub.agent("pm"), events("made-up"))
    for _ in range(ROUNDS + 1):
        goes(hub, tid, round_=True)
    off(hub, tid)
    hub.patch(tid, name="tell-pm")
    assert hub.get(tid).paused_by is PausedBy.ROUNDS and len(hub.store.runs.events.waiting(tid)) == 1
    hub.patch(tid, enabled=True)
    hub.engine.round()
    assert len(hub.held()) == 1


def test_only_the_owners_own_can_have_it_off(hub: Hub) -> None:
    pm = hub.agent("pm")
    for name, whose in (("own", "agent"), ("proposed", "asked")):
        tid = made(hub, pm, events("made-up"), name=name, whose=whose, by=pm)  # type: ignore[arg-type]
        said = off(hub, tid, 409)
        assert "was made by an agent" in str(said["detail"]) and hub.get(tid).origin.kind == "agent"
        hub.patch(tid, instruction="The owner's words")
        off(hub, tid, 409)  # also once it is the owner's
        row = row_of(hub, tid)
        hub.store.plans.save(tid, type(row)(**{**vars(row), "hold_back": False}))
        plan = hub.get(tid).plan
        assert plan is not None and plan.hold_back is True  # read where it cannot be: as on
        for _ in range(ROUNDS):
            goes(hub, tid, round_=True)
        assert goes(hub, tid, round_=True) is None
    action = NotifyAction()
    new = NewTrigger(name="new", instruction="Look", action=action, plan=NewPlan(events=events("a"), hold_back=False))
    assert new.plan is not None
    made_ = hub.service.planner.create(new, new.plan, "phone")
    assert row_of(hub, made_.id).hold_back is False


def test_what_was_approved_stays_so_and_a_timer_keeps_no_word_of_it(hub: Hub) -> None:
    pm = hub.agent("pm")
    tid = made(hub, pm, events("made-up"), whose="asked", by=pm)
    row = row_of(hub, tid)
    assert row.asked_for() == type(row)(**{**vars(row), "hold_back": False}).asked_for()
    mine = made(hub, pm, events("made-up"), name="mine")
    off(hub, mine)
    hub.patch(mine, plan={"when": {"kind": "every", "seconds": 600}, "events": None})
    assert row_of(hub, mine).when == Every(seconds=600) and row_of(hub, mine).hold_back is True
    with hub.store.db.connect() as conn:
        specs = [r["spec"] for r in conn.execute("SELECT spec FROM trigger_plans")]
    assert not any("hold_back" in spec for spec in specs)


def test_the_hub_says_it_has_them_by_the_one_switch(hub: Hub) -> None:
    def level() -> int:
        return int(hub.client.get("/v1/triggers/timers", headers=hub.auth).json()["level"])

    assert level() == 3
    hub.service.planner.events_too = False
    assert level() == 2


# --- its agent -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("by", [PausedBy.ROUNDS, PausedBy.AWAY])
def test_its_agent_does_not_lift_it(hub: Hub, by: PausedBy) -> None:
    pm = hub.agent("pm")
    tid = made(hub, pm, events("made-up"), whose="agent", by=pm)
    hub.engine._pause(hub.get(tid), row_of(hub, tid), by, hub.clock)
    planner, when = hub.service.planner, Every(seconds=600)
    for act in (lambda: planner.switch(tid, True), lambda: planner.delete_own(tid),
                lambda: planner.own(pm, "tell-me", "Look", when, None)):  # fmt: skip
        with pytest.raises(Conflict, match="tell-me ran a lot without the owner and is paused"):
            act()
    assert hub.get(tid).paused_by is by
    for n in range(10):  # nor does it take one of its ten places
        planner.own(pm, f"clock-{n}", "Look", when, None)


def test_made_again_by_its_agent_nothing_is_counted_anew(hub: Hub) -> None:
    pm = hub.agent("pm")
    tid = made(hub, pm, events("made-up"), whose="agent", by=pm)
    many(hub, tid, SLOW_AFTER)
    hub.service.planner.own(pm, "tell-me", "Look", Every(seconds=600), None)
    assert hub.store.by_name("tell-me").id == tid and hub.store.nets.stand(tid).slowed_since is not None


def test_one_that_only_pushes_is_held_back_as_well(hub: Hub) -> None:
    tid = made(hub, None, events("made-up"))
    for _ in range(SLOW_AFTER):
        came(hub, tid, round_=False)
        hub.engine.round()
    assert hub.get(tid).slowed is not None
    came(hub, tid)
    hub.engine.round()
    assert len(hub.runs(tid)) == SLOW_AFTER
