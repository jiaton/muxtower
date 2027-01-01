"""A timer with a new session each time: started once whatever stops in between, in the mode the owner approved, at most
three at work, and the ones that are over archived but for the last three, never one that is anybody's. Made-up data
only."""

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict, ConflictCode, Forbidden, NotSent, Unavailable
from muxtower.mcp.session_tools import StartArgs
from muxtower.nodes import protocol
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import TurnSummary, UnsentInput
from muxtower.triggers.models import TriggerPatch
from muxtower.triggers.plan_store import Place
from muxtower.triggers.plans import EndReason, Every, PausedBy, RunBy, RunResult, RunState
from tests.fakes import FakeTmux
from tests.timers import NOON, TEN, Hub

ONCE = {"kind": "once", "at": "2027-01-04T12:10:00+00:00"}


class Starter(Hub):
    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path) -> None:
        super().__init__(app, tmux, folder)
        self.new = self.engine.new
        self.new.aside = lambda act: act()
        self.asked: list[tuple[StartArgs, str]] = []
        self.fails: Exception | None = None
        self.before: Callable[[], object] = lambda: None
        real = self.new.start

        def start(args: StartArgs, actor: str, approved: str) -> str:
            self.asked.append((args, approved))
            self.before()
            if self.fails is not None:
                raise self.fails
            return str(real(args, actor, approved))

        self.new.start = start

    def starts(self, name: str = "morning", status: int = 201, **more: Any) -> str:
        """The owner's, made by route."""
        action = {"kind": "start", "cwd": str(self.folder), **more.pop("action", {})}
        plan = {"when": {"kind": "every", "seconds": 600}, **more.pop("plan", {})}
        made = self.client.post("/v1/triggers", headers=self.auth, json={
            "name": name, "instruction": "Look at the CI", "action": action, "plan": plan})  # fmt: skip
        assert made.status_code == status, made.text
        return str(made.json()["trigger"]["id"]) if status == 201 else str(made.json()["detail"])

    def live(self) -> list[str]:
        directory = self.app.state.directory
        return [s.id for s in directory.list() if s.archived_at is None]

    def one(self, tid: str, minutes: float) -> str:
        """A run that came, went and is over: the session it started."""
        self.at(minutes)
        run = self.run(tid)
        assert run.state is RunState.GOING and run.session_id, run
        self.engine.end(run, RunResult.FINISHED)
        return run.session_id

    def several(self, tid: str, count: int) -> list[str]:
        return [self.one(tid, 10 * n) for n in range(1, count + 1)]


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Starter:
    return Starter(app, tmux, tmp_path)


# --- started ------------------------------------------------------------------------------------------------


def test_each_run_starts_a_session_with_its_message_once(hub: Starter) -> None:
    tid = hub.starts(action={"role": "checker"})
    assert hub.asked == []
    hub.at(10)
    run = hub.run(tid)
    assert (run.state, run.number, run.handed_at, hub.get(tid).plan.runs) == (RunState.GOING, 1, hub.clock, 1)
    assert run.session_id in hub.live()
    [(args, approved)] = hub.asked
    assert args.prompt.startswith("[trigger morning] Run 1, planned 13:10. The owner's trigger, every 10 min.")
    assert args.prompt.count("Look at the CI") == 1 and args.role == "checker"
    assert approved == hub.get(tid).action.permission_mode is not None
    hub.at(11)
    hub.engine.end(run, RunResult.FINISHED)
    hub.at(20)
    assert len(hub.asked) == 2 and hub.run(tid).session_id != run.session_id and hub.held() == []


def test_the_run_before_it_goes_first(hub: Starter) -> None:
    tid = hub.starts()
    hub.at(10)
    hub.at(20)
    assert len(hub.asked) == 1 and hub.runs(tid)[-1][2:4] == ("skipped", "previous")


def test_run_now_starts_one_too(hub: Starter) -> None:
    tid = hub.starts()
    hub.press(tid)
    hub.at(1)
    assert len(hub.asked) == 1 and hub.get(tid).plan.runs == 0


def test_its_machine_offline_it_waits_and_is_not_counted(hub: Starter) -> None:
    tid = hub.starts()
    hub.new.online = lambda _machine: False
    hub.at(10)
    hub.at(11)
    assert hub.runs(tid) == [(None, "waiting", None, "offline", 1)] and hub.asked == []
    hub.new.online = lambda _machine: True
    hub.at(12)
    assert hub.run(tid).state is RunState.GOING and hub.run(tid).late


def test_the_link_gone_before_anything_was_asked_it_waits_again(hub: Starter) -> None:
    tid = hub.starts(plan={"ends": {"runs": 2}})
    hub.fails = NotSent("build-box is not connected")
    hub.at(10)
    assert hub.runs(tid) == [(None, "waiting", None, "offline", 1)] and hub.get(tid).plan.runs == 0
    hub.fails = None
    hub.at(11)
    assert hub.run(tid).number == 1 and hub.get(tid).plan.runs == 1 and len(hub.live()) == 1


@pytest.mark.parametrize("plan", [{}, {"when": ONCE}])
def test_no_answer_is_not_known_and_never_a_second_session(hub: Starter, plan: dict[str, Any]) -> None:
    tid = hub.starts(plan=plan)
    hub.fails = Unavailable("build-box did not answer in time")
    hub.at(10)
    hub.at(11)
    assert hub.runs(tid) == [(1, "ended", "not_known", None, 1)] and len(hub.asked) == 1
    assert hub.run(tid).detail is None
    assert [("new session" in text) for _, text in hub.pushes] == ([True] if plan else [])


@pytest.mark.parametrize("plan", [{}, {"when": ONCE}])
def test_a_start_that_is_refused_is_a_failed_run(hub: Starter, plan: dict[str, Any]) -> None:
    tid = hub.starts(plan=plan)
    hub.fails = Conflict("its folder is not there")
    hub.at(10)
    assert hub.run(tid).detail == "its folder is not there" and hub.runs(tid)[0][2] == "failed"
    assert len(hub.pushes) == (1 if plan else 0)


def test_three_refused_in_a_row_pause_it(hub: Starter) -> None:
    tid = hub.starts()
    hub.fails = Conflict("its folder is not there")
    for n in (10, 20, 30):
        hub.at(n)
    assert hub.get(tid).paused_by is PausedBy.FAILURES


# --- a stop in between --------------------------------------------------------------------------------------


def test_a_stop_between_the_claim_and_the_start_never_starts_a_second(hub: Starter) -> None:
    tid = hub.starts()
    hub.new.aside = lambda _act: None  # muxtower stops here
    hub.at(10)
    run = hub.run(tid)
    assert (run.state, run.session_id) == (RunState.TYPING, None)
    hub.at(11)
    assert hub.run(tid).state is RunState.TYPING  # still this process's own
    hub.new._starting.clear()  # as another process
    hub.at(12)
    assert hub.runs(tid) == [(1, "ended", "not_known", None, 1)] and hub.asked == []
    hub.new.aside = lambda act: act()
    hub.at(20)
    assert len(hub.asked) == 1


def test_a_second_round_while_it_starts_lets_it_be(hub: Starter) -> None:
    tid = hub.starts()
    hub.before = lambda: hub.engine.round()
    hub.at(10)
    assert len(hub.asked) == 1 and hub.run(tid).state is RunState.GOING


@pytest.mark.parametrize("change", ["paused", "text", "deleted", "place"])
def test_changed_between_the_claim_and_the_start_it_does_not_start(hub: Starter, change: str) -> None:
    tid = hub.starts()
    acts: list[Callable[[], None]] = []
    hub.new.aside = acts.append
    hub.at(10)
    if change == "paused":
        hub.patch(tid, enabled=False)
    elif change == "text":
        hub.patch(tid, instruction="Look at the docs")
    elif change == "place":
        hub.patch(tid, action={"kind": "start", "cwd": str(hub.folder), "role": "other"})
    else:
        assert hub.client.delete(f"/v1/triggers/{tid}", headers=hub.auth).status_code == 204
    for act in acts:
        act()
    assert hub.asked == []
    hub.new.aside = lambda act: act()
    hub.at(11)
    assert len(hub.asked) == (1 if change in ("text", "place") else 0)
    if change == "text":
        assert "Look at the docs" in hub.asked[0][0].prompt and hub.run(tid).number == 1


# --- its mode -----------------------------------------------------------------------------------------------


def _mode(hub: Starter, tid: str) -> str | None:
    found: str | None = hub.get(tid).action.permission_mode
    return found


def test_its_mode_is_written_down_and_kept_when_the_default_changes(hub: Starter) -> None:
    settings = hub.app.state.settings
    tid, was = hub.starts(), hub.service.modes.of("claude").mode
    assert _mode(hub, tid) == was
    settings.triggers.start_mode = {"claude-code": "plan"}
    assert hub.service.modes.of("claude").mode == "plan" != was
    assert _mode(hub, hub.starts("evening")) == "plan"
    hub.at(10)
    assert {approved for _, approved in hub.asked} == {was, "plan"}


def test_a_change_that_names_no_mode_keeps_it(hub: Starter) -> None:
    """Through the route, as an app page from before sends the whole action without it."""
    tid = hub.starts(action={"permission_mode": "plan"})
    action = {"kind": "start", "cwd": str(hub.folder), "role": "checker"}
    assert hub.patch(tid, action=action)["action"]["permission_mode"] == "plan"
    assert hub.patch(tid, instruction="Look again")["action"]["permission_mode"] == "plan"
    assert hub.patch(tid, action={**action, "permission_mode": "agent"})["action"]["permission_mode"] == "agent"
    assert hub.patch(tid, action=action)["action"]["permission_mode"] == "agent"


def test_a_mode_that_its_agent_has_not_is_refused(hub: Starter) -> None:
    assert "no permission mode turbo" in hub.starts(status=400, action={"permission_mode": "turbo"})


def test_the_approved_mode_passes_where_an_agent_may_not_ask_for_it_and_no_other_does(hub: Starter) -> None:
    tools, tid = hub.app.state.mcp.session_tools, hub.starts(action={"permission_mode": "bypassPermissions"})
    args = StartArgs(cwd=str(hub.folder), runtime="claude", permission_mode="bypassPermissions")
    with pytest.raises(Forbidden):
        tools.start_as(args, "trigger morning")
    hub.at(10)
    session = hub.app.state.directory.get(hub.run(tid).session_id)
    assert session.permission_mode == "bypassPermissions"


def test_its_agents_own_settings_are_given_as_such_never_as_none(hub: Starter) -> None:
    hub.starts(action={"permission_mode": "agent"})
    seen: list[str | None] = []
    launcher = hub.app.state.mcp.session_tools.launcher
    create = launcher.create
    launcher.create = lambda request, *a, **k: seen.append(request.permission_mode) or create(request, *a, **k)
    hub.at(10)
    assert seen == ["agent"]


@pytest.mark.parametrize("found", ["before", "as it starts"])
def test_a_mode_that_is_gone_pauses_it_and_says_why(hub: Starter, found: str) -> None:
    tid = hub.starts(action={"permission_mode": "plan"})
    if found == "before":
        hub.new.lacks_mode = lambda _machine, _runtime, mode: mode == "plan"
    else:
        hub.fails = Conflict("claude removed the permission mode 'plan'", code=ConflictCode.MODE_GONE)
    hub.at(10)
    trigger = hub.get(tid)
    assert (trigger.enabled, trigger.paused_by, trigger.needs_owner) == (False, PausedBy.MODE, "mode")
    assert hub.runs(tid)[-1][:4] == (None, "ended", "skipped", "paused") and trigger.plan.runs == 0
    assert len(hub.pushes) == 1 and "permission mode" in hub.pushes[0][1]


# --- at most three at work ----------------------------------------------------------------------------------


def _at_work(hub: Starter, tid: str, states: list[AgentState]) -> list[str]:
    made = hub.several(tid, len(states))
    for sid, state in zip(made, states, strict=True):
        hub.says(sid, state=state)
    return made


def test_three_at_work_or_waiting_the_next_is_skipped_and_says_why(hub: Starter) -> None:
    tid = hub.starts()
    made = _at_work(hub, tid, [AgentState.BUSY, AgentState.NEEDS_PERMISSION, AgentState.BUSY])
    hub.at(40)
    assert hub.runs(tid)[-1] == (None, "ended", "skipped", "sessions", 1) and len(hub.asked) == 3
    names = {hub.app.state.directory.get(sid).name for sid in made}
    assert set((hub.run(tid).detail or "").split(", ")) == names
    hub.at(50)
    assert hub.runs(tid)[-1][-1] == 2  # counted on
    assert len(hub.pushes) == 1 and all(n in hub.pushes[0][1] for n in names)
    hub.says(made[0])
    fourth = hub.one(tid, 60)
    hub.says(fourth, state=AgentState.BUSY)
    hub.at(70)
    hub.at(80)
    assert len(hub.asked) == 4 and len(hub.pushes) == 2  # once more, a run went in between


def _timer_there(hub: Starter, sid: str) -> str:
    own = hub.own_timer(sid, f"own-{sid}", when=Every(seconds=36000))
    _next(hub, own, hub.clock + timedelta(hours=10))
    return own


def _next(hub: Starter, tid: str, at: datetime | None) -> None:
    plan = hub.store.plans.get(tid)
    assert plan is not None
    hub.store.plans.save(tid, replace(plan, next_at=at))


def test_one_with_a_timer_still_to_run_there_is_at_work(hub: Starter) -> None:
    tid = hub.starts()
    made = hub.several(tid, 3)
    own = [_timer_there(hub, sid) for sid in made]
    hub.at(40)
    assert hub.runs(tid)[-1][3] == "sessions" and len(hub.pushes) == 1
    hub.service.planner.switch(own[0], False)
    hub.store.plans.end(own[1], hub.clock, EndReason.DONE)
    later = [hub.one(tid, 10 * n) for n in range(5, 8)]
    assert set(hub.live()) == {made[2], *later}  # paused or ended, it keeps its session no more


# --- the ones before ----------------------------------------------------------------------------------------


def test_the_last_three_that_are_over_stay_and_older_ones_are_archived(hub: Starter) -> None:
    other = hub.agent("other")
    made = hub.several(hub.starts(), 5)
    assert set(hub.live()) == {other, *made[2:]}
    assert hub.app.state.directory.get(made[0]).archived_at is not None  # and stay readable


def test_only_sessions_it_started_itself(hub: Starter) -> None:
    """One it delivered to before the owner gave it new sessions was there before it."""
    there = hub.agent("there")
    tid = hub.timer(there)
    hub.at(10)
    hub.over(tid)
    hub.patch(tid, action={"kind": "start", "cwd": str(hub.folder)})
    for n in range(2, 7):
        hub.one(tid, 10 * n)
    assert there in hub.live() and len(hub.live()) == 4


IN_USE: dict[str, dict[str, Any]] = {
    "at work": {"state": AgentState.BUSY},
    "needs the owner": {"state": AgentState.NEEDS_ANSWER},
    "failed": {"state": AgentState.ERROR},
    "asks in its reply": {"summary": TurnSummary.model_construct(needs=True)},
    "pinned": {"pinned": True},
    "a message not sent": {"unsent": UnsentInput(id="u1", at=NOON)},
    "offline": {"offline": True},
}


ALL = [*IN_USE, "the owner wrote", "text in its box", "a task waits", "a timer of its own", "a run that waits",
       "events from outside"]  # fmt: skip


@pytest.mark.parametrize("why", ALL)
def test_one_in_use_is_never_archived(hub: Starter, why: str) -> None:
    tid = hub.starts()
    first = hub.one(tid, 10)
    _comes_in_use(hub, first, why)
    later = [hub.one(tid, 10 * n) for n in range(2, 6)]
    assert first in hub.live() and later[0] not in hub.live()


def _comes_in_use(hub: Starter, sid: str, why: str) -> None:
    if why in IN_USE:
        hub.says(sid, **IN_USE[why])
    elif why == "the owner wrote":
        hub.app.state.directory.owner_wrote(sid)
    elif why == "text in its box":
        box = hub.new.box
        hub.new.box = lambda asked: BoxState.TAKEN if asked == sid else box(asked)
    elif why == "a task waits":
        hub.app.state.team_tasks.add_run(sid, "Look", "label", 0)
    elif why == "a timer of its own":
        _timer_there(hub, sid)
    elif why == "events from outside":
        hub.make(name="outside", action={"kind": "deliver", "to": sid})
    else:
        aimed = hub.timer(sid, "aimed")
        _next(hub, aimed, None)  # it will not go off again by itself
        hub.store.runs.claim(aimed, "aimed", RunBy.NOW, hub.clock, session_id=sid)


@pytest.mark.parametrize("last", [False, True])
@pytest.mark.parametrize("why", ALL)
def test_what_keeps_it_is_asked_again_in_the_moment_it_is_archived(hub: Starter, why: str, last: bool) -> None:
    """Chosen while nothing kept it; then something does, before its conversation is read, or (`last`) after that."""
    tid = hub.starts()
    made = hub.several(tid, 3)
    archive, archiver, chosen = hub.new.archive, hub.app.state.archiver, []

    def in_between(sid: str, still: Any, actor: str) -> None:
        chosen.append(sid)
        if not last:
            _comes_in_use(hub, sid, why)
        archive(sid, still, actor)

    hub.new.archive = in_between
    if last:
        lock = hub.app.state.directory.input_lock

        def locked(sid: str) -> Any:
            if sid in chosen:
                _comes_in_use(hub, sid, why)
            return lock(sid)

        archiver.directory.input_lock = locked
    hub.one(tid, 40)
    assert chosen == [made[0]] and set(made) <= set(hub.live())


def test_what_the_owner_writes_while_it_is_still_being_started_counts(hub: Starter) -> None:
    tid = hub.starts()
    start = hub.new.start

    def slow(args: StartArgs, actor: str, approved: str) -> str:
        sid = start(args, actor, approved)
        hub.app.state.directory.owner_wrote(sid)
        return sid

    hub.new.start = slow
    first = hub.one(tid, 10)
    hub.new.start = start
    for n in range(2, 7):
        hub.one(tid, 10 * n)
    assert first in hub.live() and len(hub.live()) == 4


@pytest.mark.parametrize("over", [{"enabled": False}, None])
def test_events_from_outside_that_no_longer_come_keep_nothing(hub: Starter, over: dict[str, Any] | None) -> None:
    tid = hub.starts()
    first = hub.one(tid, 10)
    outside, _ = hub.make(name="outside", action={"kind": "deliver", "to": first})
    assert hub.new.has_timer(first)
    if over is None:
        with hub.store.db.connect() as conn:
            conn.execute("UPDATE triggers SET approval = 'pending' WHERE id = ?", (outside,))
    else:
        hub.patch(outside, **over)
    assert not hub.new.has_timer(first)


def test_an_archive_is_written_down_as_the_triggers_own(hub: Starter) -> None:
    tid = hub.starts()
    made = hub.several(tid, 4)
    with hub.store.db.connect() as conn:
        rows = conn.execute("SELECT actor, session_id FROM audit_log WHERE action = 'archive'").fetchall()
    assert [tuple(r) for r in rows] == [("trigger morning", made[0])]


def test_on_an_older_machine_anything_after_its_run_counts_as_the_owners(hub: Starter) -> None:
    tid = hub.starts()
    made = hub.several(tid, 3)
    hub.says(made[0], owner_wrote_at=None, updated_at=hub.clock + TEN)
    hub.says(made[1], owner_wrote_at=None, updated_at=NOON)
    hub.one(tid, 40)
    hub.one(tid, 50)
    assert made[0] in hub.live() and made[1] not in hub.live()


def test_a_stop_while_it_is_archived_leaves_it_for_the_next_time(hub: Starter) -> None:
    tid = hub.starts()
    made = hub.several(tid, 3)
    archive = hub.new.archive

    def stops(*_: Any) -> None:
        raise RuntimeError("stopped")

    hub.new.archive = stops
    hub.one(tid, 40)
    assert made[0] in hub.live()
    hub.new.archive = archive
    hub.one(tid, 50)
    assert made[0] not in hub.live() and made[1] not in hub.live()


def test_one_the_owner_goes_on_with_in_a_terminal_is_theirs(hub: Starter) -> None:
    """Its run goes along, and the session in its place is never archived here."""
    tid, new = hub.starts(), hub.agent("pane")
    hub.at(10)
    old = hub.run(tid).session_id
    hub.store.reaim(old, new)
    run = hub.run(tid)
    assert run.session_id == new and run.state is RunState.GOING and hub.store.runs.made(tid) == []


# --- kept, and the way back ---------------------------------------------------------------------------------


def test_a_daemon_from_before_cannot_read_its_plan(hub: Starter) -> None:
    there = hub.agent()
    with_new, plain = hub.starts(), hub.timer(there)
    with hub.store.db.connect() as conn:
        kept = {r["trigger_id"]: json.loads(r["spec"]) for r in conn.execute("SELECT * FROM trigger_plans")}
    assert kept[with_new]["place"] == "new" and "place" not in kept[plain]
    hub.patch(with_new, action={"kind": "deliver", "to": there})
    hub.patch(plain, action={"kind": "start"})
    assert (hub.store.plans.get(with_new).place, hub.store.plans.get(plain).place) == (Place.SESSION, Place.NEW)


@pytest.mark.parametrize("to_new", [True, False])
def test_where_it_goes_changed_by_such_a_daemon_pauses_it_until_the_owner_looks(hub: Starter, to_new: bool) -> None:
    there = hub.agent()
    tid = hub.timer(there) if to_new else hub.starts()
    start, deliver = {"kind": "start", "message": "look"}, {"kind": "deliver", "to": there}
    hub.store.update(tid, TriggerPatch.model_validate({"action": start if to_new else deliver}))
    hub.at(10)
    assert not hub.get(tid).enabled and hub.asked == [] and hub.held() == []
    hub.patch(tid, enabled=True)
    hub.at(30)
    run = hub.store.runs.open_of(tid)
    assert run is not None and run.state in (RunState.GOING, RunState.QUEUED)


def test_a_fresh_start_first_is_for_a_session_that_exists(hub: Starter) -> None:
    assert "new one is empty" in hub.starts(status=400, plan={"fresh": "quiet"})
    tid = hub.timer(hub.agent(), fresh="always")
    assert hub.patch(tid, action={"kind": "start"})["plan"]["fresh"] == "off"


def test_finishes_held_back_are_judged_each_by_its_own_session(hub: Starter) -> None:
    tid, pushed = hub.starts(), []
    results = hub.engine.results
    results.push_held = lambda sid, text: pushed.append((sid, text))
    made = [hub.one(tid, 10), hub.one(tid, 20)]
    with hub.store.db.connect() as conn:
        conn.execute("UPDATE trigger_runs SET held_push = 1")
    results.seen_at = lambda sid: hub.clock + timedelta(minutes=1) if sid == made[1] else None
    results.push_due(hub.clock + timedelta(hours=2))
    assert [sid for sid, _ in pushed] == [made[0]] and "1 run finished" in pushed[0][1]


# --- as the app wires it ------------------------------------------------------------------------------------


def test_one_on_another_machine_in_use_by_now_is_not_even_asked_to_end(hub: Starter) -> None:
    """Nothing there has our lock: asked once more right before."""
    archiver, asked, sid = hub.app.state.archiver, [], hub.agent()
    session = archiver.directory.get(sid)
    source = SimpleNamespace(get=lambda _sid: session, archive=asked.append, archive_for_agent=asked.append)
    archiver.directory.source_of = lambda _sid: source
    with pytest.raises(Conflict, match="in use"):
        archiver.archive(sid, by_agent=True, still=lambda: False)
    assert asked == [] and sid in hub.live()


def test_a_machine_says_itself_which_modes_its_agent_has(hub: Starter) -> None:
    tools = hub.app.state.mcp.session_tools
    tools.machines = lambda: ["build-box"]
    told: list[dict[str, Any]] = [{"name": "claude-code", "permission_modes": [{"id": "plan"}]}]
    tools.reported = lambda node: told if node == "build-box" else ()
    lacks = tools.lacks_mode
    assert [lacks("build-box", "claude", m) for m in ("plan", "auto", "agent", None)] == [False, True, False, True]
    assert [lacks(None, "claude", m) for m in ("plan", "turbo")] == [False, True]
    told.clear()
    assert not lacks("build-box", "claude", "auto")  # it told none: its start says so
    assert not lacks("nowhere", "claude", "auto")


def test_that_a_mode_is_gone_is_said_the_same_way_over_a_link() -> None:
    gone = Conflict("claude removed it", code=ConflictCode.MODE_GONE)
    error = json.loads(protocol.failure(1, gone))["error"]
    back = protocol.error_of(error["status"], error["message"], error["data"])
    assert isinstance(back, Conflict) and back.response.code is ConflictCode.MODE_GONE


def test_a_machine_that_is_not_joined_or_not_connected(hub: Starter) -> None:
    hub.app.state.mcp.session_tools.machines = lambda: ["build-box"]
    online = hub.new.online
    assert (online(None), online("build-box"), online("nowhere")) == (True, False, True)


def test_its_message_names_the_tools_where_its_agent_will_have_them(hub: Starter) -> None:
    hub.starts()
    hub.at(10)
    assert "change_trigger morning nothing_new" in hub.asked[0][0].prompt
    hub.new.has_tools = lambda _action: False
    hub.starts("evening")
    hub.at(20)
    assert "change_trigger" not in hub.asked[-1][0].prompt
