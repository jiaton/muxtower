"""A timer whose session starts fresh before each run: after an hour without the owner, cleared once whatever stops in
between, the run going in once its handover is taken in, and said so where it was not cleared. Made-up data only."""

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from muxtower.errors import BoxTaken, Conflict, ConflictCode, NotSent, Unavailable
from muxtower.runtimes.models import AgentState
from muxtower.sessions.fresh_failures import Failed
from muxtower.sessions.models import Capabilities, FreshStartPhase
from muxtower.triggers.messages import NOT_FRESH
from muxtower.triggers.models import TriggerPatch
from muxtower.triggers.plans import Fresh, RunFresh, RunReason, RunState, TriggerRun
from muxtower.triggers.run_store import Clear
from tests.fakes import FakeTmux
from tests.test_fresh_start import Clock, _auth, _hook, _launch
from tests.test_timers_tools import Own
from tests.timers import NOON, Hub

CANNOT = Capabilities(screen=True, conversation=True, keys=[], resize=True, terminate=True, rename=True)
CAN = CANNOT.model_copy(update={"fresh_start": True})


class Fresher(Hub):
    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path) -> None:
        super().__init__(app, tmux, folder)
        self.cleared: list[str] = []
        self.fails: Exception | None = None
        self.engine.fresh.clear = self._clear
        self.sid = self.agent()
        self.wrote = NOON - timedelta(hours=5)
        self.idle()

    def _clear(self, session_id: str) -> None:
        self.cleared.append(session_id)
        if self.fails is not None:
            raise self.fails

    def shows(self, sid: str | None = None, **fields: Any) -> None:
        self.says(sid or self.sid, **{"capabilities": CAN, "owner_wrote_at": self.wrote, **fields})

    def idle(self) -> None:
        self.shows()

    def run(self, trigger_id: str) -> TriggerRun:
        """The one that is open, whatever was skipped since."""
        return self.store.runs.open_of(trigger_id) or super().run(trigger_id)

    def word(self, tid: str) -> Clear | None:
        found: Clear | None = self.store.runs.clear_of(self.run(tid).id)[0]
        return found

    def starts_fresh(self) -> None:
        """Its clear, its new conversation, its handover and that turn."""
        self.shows(fresh_start=FreshStartPhase.CLEARING)
        self.engine.round()
        self.shows(state=AgentState.BUSY)
        self.engine.round()
        self.idle()
        self.engine.round()
        self.seconds += 6

    def fresh_timer(self, **plan: Any) -> str:
        return self.timer(self.sid, **{"fresh": "quiet", **plan})

    def text(self) -> str:
        [task] = self.held()
        return task.text


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Fresher:
    return Fresher(app, tmux, tmp_path)


# --- kept --------------------------------------------------------------------------------------------------


def _kept(hub: Hub, tid: str) -> dict[str, Any]:
    with hub.store.db.connect() as conn:
        found = conn.execute("SELECT spec FROM trigger_plans WHERE trigger_id = ?", (tid,)).fetchone()["spec"]
    spec: dict[str, Any] = json.loads(found)
    return spec


def test_a_plain_plan_is_kept_as_before_and_a_fresh_one_with_a_key_an_older_daemon_does_not_know(hub: Fresher) -> None:
    plain, off = hub.timer(hub.sid, "plain"), hub.timer(hub.sid, "off", fresh="off")
    assert _kept(hub, plain).keys() == _kept(hub, off).keys() == {"when", "ends", "tell"}
    tid = hub.fresh_timer()
    assert _kept(hub, tid)["fresh"] == "quiet" and hub.get(tid).plan.fresh is Fresh.QUIET  # type: ignore[union-attr]


def test_a_change_that_leaves_it_out_keeps_it(hub: Fresher) -> None:
    tid, every = hub.fresh_timer(), {"kind": "every", "seconds": 600}
    assert hub.patch(tid, plan={"when": every, "tell": "needs"})["plan"]["fresh"] == "quiet"
    assert hub.patch(tid, plan={"when": {"kind": "every", "seconds": 900}})["plan"]["fresh"] == "quiet"
    assert hub.patch(tid, plan={"when": every, "fresh": "always"})["plan"]["fresh"] == "always"
    assert hub.patch(tid, plan={"when": every, "fresh": "off"})["plan"]["fresh"] == "off"


def test_an_agents_timer_is_the_owners_once_they_change_its_fresh_start(hub: Fresher) -> None:
    tid = hub.own_timer(hub.sid)
    plan = {"when": {"kind": "every", "seconds": 600}}
    assert hub.patch(tid, plan={**plan, "tell": "needs"})["origin"]["kind"] == "agent"
    assert hub.patch(tid, plan={**plan, "fresh": "quiet"})["origin"]["kind"] == "owner"


# --- an hour of quiet --------------------------------------------------------------------------------------


def test_it_waits_until_the_owner_has_not_written_for_an_hour(hub: Fresher) -> None:
    tid = hub.fresh_timer()
    hub.wrote = NOON - timedelta(minutes=15)
    hub.idle()
    assert hub.at(10) == NOON + timedelta(minutes=20)  # its next time
    assert hub.run(tid).reason is RunReason.NOT_QUIET and hub.cleared == [] and hub.held() == []
    assert hub.at(41) == NOON + timedelta(minutes=45)  # looked at again just then, with no change to wake it
    assert hub.runs(tid) == [(None, "waiting", None, "not_quiet", 1), (None, "ended", "skipped", "previous", 3)]
    assert hub.cleared == []  # four times came: one run
    hub.at(45)
    assert hub.cleared == [hub.sid]


def test_always_does_not_wait(hub: Fresher) -> None:
    hub.fresh_timer(fresh="always")
    hub.wrote = NOON + timedelta(minutes=9)
    hub.idle()
    hub.at(10)
    assert hub.cleared == [hub.sid]


def test_where_their_words_are_not_kept_its_last_activity_counts(hub: Fresher) -> None:
    tid = hub.fresh_timer()
    hub.shows(owner_wrote_at=None, updated_at=NOON - timedelta(minutes=10))
    hub.at(10)
    assert hub.run(tid).reason is RunReason.NOT_QUIET and hub.cleared == []
    hub.at(50)
    assert hub.cleared == [hub.sid]


def test_it_still_waits_after_a_restart_of_the_hub(hub: Fresher) -> None:
    tid = hub.fresh_timer()
    hub.wrote = NOON
    hub.idle()
    hub.at(10)
    hub.engine._started = False  # its first round clears what an older or a newer daemon left
    hub.at(20)
    assert hub.run(tid).state is RunState.WAITING and hub.run(tid).reason is RunReason.NOT_QUIET
    with hub.store.db.connect() as conn:
        row = conn.execute("SELECT reason, waits FROM trigger_runs WHERE state = 'waiting'").fetchone()
    assert (row["reason"], row["waits"]) == (None, "not_quiet")  # a daemon from before ends one with a new `reason`


# --- Run now -----------------------------------------------------------------------------------------------


def test_run_now_asks_first_and_goes_once_what_was_shown_comes_back(hub: Fresher) -> None:
    tid = hub.fresh_timer()
    hub.wrote = NOON - timedelta(minutes=10, microseconds=-123457)
    hub.idle()
    told = hub.press(tid, 409)  # an old page sends nothing, and reads the words
    assert told["code"] == "owner_wrote" and told["session_id"] == hub.sid and "nothing was done" in told["detail"]
    assert (
        told["only_activity"] is False
        and told["owner_wrote_at"] == hub.app.state.directory.find(hub.sid).model_dump(mode="json")["owner_wrote_at"]
    )
    assert hub.runs(tid) == [] and hub.cleared == []
    for wrong in (hub.wrote + timedelta(microseconds=1), hub.wrote - timedelta(seconds=1), NOON + timedelta(days=1)):
        assert hub.press(tid, 409, owner_wrote_at=wrong.isoformat())["owner_wrote_at"] == told["owner_wrote_at"]
    assert hub.runs(tid) == []
    hub.press(tid, owner_wrote_at=told["owner_wrote_at"])
    hub.at(0)
    assert hub.cleared == [hub.sid]


def test_written_again_since_it_asks_again(hub: Fresher) -> None:
    tid = hub.fresh_timer()
    hub.wrote = NOON - timedelta(minutes=10)
    hub.idle()
    told = hub.press(tid, 409)
    hub.wrote = NOON - timedelta(seconds=5)
    hub.idle()
    again = hub.press(tid, 409, owner_wrote_at=told["owner_wrote_at"])
    assert again["owner_wrote_at"] > told["owner_wrote_at"]
    hub.press(tid, owner_wrote_at=again["owner_wrote_at"])


def test_words_written_after_it_was_confirmed_are_not_cleared_away(hub: Fresher) -> None:
    """It waits while its session works, and the owner writes there meanwhile."""
    tid = hub.fresh_timer()
    hub.wrote = NOON - timedelta(minutes=10)
    hub.idle()
    told = hub.press(tid, 409)
    hub.shows(state=AgentState.BUSY)
    hub.press(tid, owner_wrote_at=told["owner_wrote_at"])
    hub.at(1)
    hub.wrote = NOON + timedelta(minutes=2)
    hub.idle()
    hub.at(3)
    assert hub.cleared == [] and hub.run(tid).reason is RunReason.NOT_QUIET


def test_what_was_confirmed_is_compared_as_it_is_marked(hub: Fresher) -> None:
    """The owner writes once the round has read its session, a moment before the clear."""
    tid = hub.fresh_timer()
    ready = hub.engine.fresh.ready

    def writes(run: Any, trigger: Any, plan: Any, session: Any, now: Any) -> bool:
        hub.wrote = NOON + timedelta(minutes=10)
        hub.idle()
        return bool(ready(run, trigger, plan, session, now))

    hub.engine.fresh.ready = writes
    hub.at(10)
    assert hub.cleared == []
    hub.at(10.1)
    assert hub.cleared == [] and hub.run(tid).reason is RunReason.NOT_QUIET


def test_a_run_that_waits_for_anything_else_is_not_let_go(hub: Fresher) -> None:
    tid = hub.fresh_timer()
    hub.wrote = NOON
    hub.shows(state=AgentState.BUSY)
    hub.at(10)
    assert hub.run(tid).reason is RunReason.BUSY
    told = hub.press(tid, 409, owner_wrote_at=hub.wrote.isoformat())
    assert "code" not in told and "waits or goes already" in told["detail"]


def test_a_run_that_waits_for_the_quiet_goes_by_a_run_now(hub: Fresher) -> None:
    tid = hub.fresh_timer()
    hub.wrote = NOON + timedelta(minutes=5)
    hub.idle()
    hub.at(10)
    waits = hub.run(tid)
    told = hub.press(tid, 409)
    assert told["code"] == "owner_wrote" and hub.run(tid) == waits
    assert hub.press(tid, owner_wrote_at=told["owner_wrote_at"])["id"] == waits.id
    hub.at(10.1)
    assert hub.cleared == [hub.sid] and len(hub.runs(tid)) == 1
    assert "code" not in hub.press(tid, 409)  # under way: there is nothing to confirm


@pytest.mark.parametrize("why", ["long ago", "always", "off", "cannot"])
def test_run_now_asks_nothing_where_there_is_nothing_to_ask(hub: Fresher, why: str) -> None:
    hub.wrote = NOON - timedelta(minutes=61 if why == "long ago" else 10)
    hub.shows(capabilities=CANNOT if why == "cannot" else CAN)
    tid = hub.fresh_timer(fresh=why if why in ("always", "off") else "quiet")
    hub.press(tid)
    hub.at(0)
    assert hub.cleared == ([hub.sid] if why in ("long ago", "always") else [])
    assert hub.run(tid).reason is not RunReason.NOT_QUIET


def test_where_only_activity_is_known_the_question_does_not_go_round_in_circles(hub: Fresher) -> None:
    tid = hub.fresh_timer()

    def active(seconds: int, **more: Any) -> None:
        hub.shows(owner_wrote_at=None, updated_at=NOON + timedelta(seconds=seconds), **more)

    active(-20)
    told = hub.press(tid, 409)
    assert told["only_activity"] is True and told["detail"].startswith("something happened in")
    active(-10, state=AgentState.BUSY)
    later = (NOON - timedelta(seconds=9)).isoformat()
    assert hub.press(tid, 409, owner_wrote_at=later)["code"] == "owner_wrote"
    long_ago = (NOON - timedelta(hours=2)).isoformat()
    assert hub.press(tid, 409, owner_wrote_at=long_ago)["code"] == "owner_wrote"
    hub.press(tid, owner_wrote_at=told["owner_wrote_at"])
    hub.at(1)
    active(90)  # its turn ended
    hub.at(2)
    assert hub.cleared == [hub.sid]


def test_aimed_elsewhere_what_was_confirmed_counts_no_more(hub: Fresher) -> None:
    tid, other = hub.fresh_timer(), hub.agent("mate")
    hub.wrote = NOON - timedelta(minutes=10)
    hub.idle()
    told = hub.press(tid, 409)
    hub.press(tid, owner_wrote_at=told["owner_wrote_at"])
    hub.wrote = NOON - timedelta(minutes=30)
    hub.shows(other)
    hub.patch(tid, action={"kind": "deliver", "to": other})
    hub.at(1)
    assert hub.cleared == [] and hub.run(tid).reason is RunReason.NOT_QUIET


# --- cleared once, then the run ----------------------------------------------------------------------------


def test_it_is_cleared_and_the_run_follows_its_handover(hub: Fresher) -> None:
    tid = hub.fresh_timer()
    hub.at(10)
    assert hub.cleared == [hub.sid] and hub.held() == [] and hub.run(tid).state is RunState.WAITING
    hub.at(10.2)
    assert hub.held() == []  # its handover is not taken in yet
    hub.starts_fresh()
    hub.at(10.6)
    assert hub.cleared == [hub.sid] and NOT_FRESH not in hub.text()
    run = hub.run(tid)
    assert (run.state, run.fresh, run.late) == (RunState.QUEUED, RunFresh.CLEARED, False)
    hub.over(tid)
    hub.at(20)
    assert hub.cleared == [hub.sid] * 2  # the next one anew


@pytest.mark.parametrize("seen", [True, False])
def test_a_stop_between_the_mark_and_the_clear_never_clears_twice(hub: Fresher, seen: bool) -> None:
    """Killed there, nobody knows whether it was typed: seen under way it was, else the run says it may not have."""
    tid = hub.fresh_timer()

    def killed(session_id: str) -> None:
        hub.cleared.append(session_id)
        raise SystemExit

    hub.engine.fresh.clear = killed
    with pytest.raises(SystemExit):
        hub.at(10)
    assert hub.word(tid) is Clear.CLEARING
    hub.engine.fresh.clear = hub._clear
    hub.engine.fresh._idle.clear()
    if seen:
        hub.starts_fresh()
        hub.at(10.4)
    else:
        assert hub.at(10.1) == NOON + timedelta(minutes=10.5)
        assert hub.held() == []
        hub.at(10.5)
    assert hub.cleared == [hub.sid]
    assert (NOT_FRESH in hub.text()) is not seen
    assert hub.run(tid).fresh is (RunFresh.CLEARED if seen else RunFresh.FAILED)


def test_a_machine_that_did_not_answer_is_not_asked_again(hub: Fresher) -> None:
    tid, hub.fails = hub.fresh_timer(), Unavailable("no answer")
    hub.at(10)
    assert hub.word(tid) is Clear.CLEARING
    hub.at(10.3)
    hub.at(10.6)
    assert hub.cleared == [hub.sid] and NOT_FRESH in hub.text()


@pytest.mark.parametrize(
    ("fails", "reason"),
    [
        (BoxTaken("its input box holds text"), RunReason.DRAFT), (NotSent("the link is down"), RunReason.OFFLINE),
        (Conflict("it is at work"), RunReason.BUSY),
    ],
)  # fmt: skip
def test_refused_before_anything_was_typed_it_is_asked_again(hub: Fresher, fails: Exception, reason: RunReason) -> None:
    tid, hub.fails = hub.fresh_timer(), fails
    hub.at(10)
    assert hub.word(tid) is None and hub.run(tid).reason is reason
    hub.fails = None
    hub.at(10.5)
    assert hub.cleared == [hub.sid] * 2 and hub.word(tid) is Clear.STARTED


def test_refused_for_long_the_run_goes_in_without_but_never_past_a_draft(hub: Fresher) -> None:
    tid, hub.fails = hub.fresh_timer(), BoxTaken("its input box holds text")
    hub.at(10)
    hub.seconds += 1000
    hub.at(11)
    assert hub.held() == [] and hub.word(tid) is None
    hub.fails = Conflict("nothing to clear yet")
    hub.at(12)
    assert hub.held() == []  # counted from here: a draft stood there before
    hub.seconds += 121
    hub.at(13)
    assert NOT_FRESH in hub.text() and hub.run(tid).fresh is RunFresh.FAILED


def test_a_session_nobody_has_used_yet_gets_its_run_at_once(hub: Fresher) -> None:
    """Nothing is there to clear: no wait, and neither word of a fresh start in the run. Told by its code alone."""
    tid, hub.fails = hub.fresh_timer(), Conflict("made-up words", code=ConflictCode.NOTHING_TO_CLEAR)
    hub.at(10)
    assert hub.cleared == [hub.sid] and hub.word(tid) is Clear.NEEDLESS
    assert NOT_FRESH not in hub.text() and hub.run(tid).fresh is None


@pytest.mark.parametrize("why", ["busy", "not quiet"])
def test_refused_once_and_again_after_it_waited_for_something_else_is_not_refused_for_long(
    hub: Fresher, why: str
) -> None:
    tid, hub.fails = hub.fresh_timer(), Conflict("it is at work")
    hub.at(10)
    hub.seconds += 60
    hub.wrote = NOON + timedelta(minutes=10) if why == "not quiet" else hub.wrote
    hub.shows(state=AgentState.BUSY if why == "busy" else AgentState.IDLE)
    hub.at(11)
    hub.seconds += 3600
    hub.idle()
    hub.at(71)
    assert len(hub.cleared) == 2 and hub.held() == [] and hub.word(tid) is None


def test_one_that_cannot_start_fresh_gets_its_run_at_once_and_hears_of_it(hub: Fresher) -> None:
    tid = hub.fresh_timer()
    hub.wrote = NOON + timedelta(minutes=9)
    hub.shows(capabilities=CANNOT)
    hub.at(10)
    assert hub.cleared == [] and NOT_FRESH in hub.text() and hub.run(tid).fresh is RunFresh.FAILED


def test_a_clear_that_fails_is_said_in_the_run_and_pushes_nothing(hub: Fresher) -> None:
    tid = hub.fresh_timer()
    pushed: list[Any] = []
    push = hub.app.state.push
    push._to_all = lambda *a, **k: pushed.append(a)
    hub.at(10)
    hub.shows(fresh_start=FreshStartPhase.CLEARING)
    hub.at(10.1)
    hub.idle()
    failed = Failed("it did not show a new conversation in time", hub.clock, hub.clock)
    push.notify_fresh_start_failed("another", failed)
    assert len(pushed) == 1  # anybody else's is told
    push.notify_fresh_start_failed(hub.sid, Failed("long ago", NOON - timedelta(hours=3), NOON))
    assert len(pushed) == 2 and hub.word(tid) is Clear.STARTED
    push.notify_fresh_start_failed(hub.sid, failed)
    assert len(pushed) == 2
    hub.at(10.2)
    assert NOT_FRESH in hub.text() and hub.run(tid).fresh is RunFresh.FAILED and hub.cleared == [hub.sid]


def test_paused_or_changed_meanwhile_nothing_is_cleared(hub: Fresher) -> None:
    tid = hub.fresh_timer()
    may_go, planner = hub.engine.fresh.may_go, hub.service.planner

    def pauses(trigger: Any) -> bool:
        planner.change(tid, TriggerPatch(enabled=False), "phone")
        return bool(may_go(trigger))

    hub.engine.fresh.may_go = pauses
    hub.at(10)
    assert hub.cleared == []


def test_two_rounds_at_once_clear_it_once(hub: Fresher) -> None:
    hub.fresh_timer()
    may_go = hub.engine.fresh.may_go

    def other_round_first(trigger: Any) -> bool:
        hub.engine.fresh.may_go = may_go
        hub.engine.round()
        return bool(may_go(trigger))

    hub.engine.fresh.may_go = other_round_first
    hub.at(10)
    assert hub.cleared == [hub.sid]


def test_aimed_elsewhere_after_the_clear_the_new_session_is_cleared_too(hub: Fresher) -> None:
    tid, other = hub.fresh_timer(), hub.agent("mate")
    hub.at(10)
    hub.shows(other)
    hub.patch(tid, action={"kind": "deliver", "to": other})
    hub.at(11)
    assert hub.cleared == [hub.sid, other] and hub.run(tid).session_id == other


# --- its handover is no news -------------------------------------------------------------------------------


def _passes(hub: Fresher, *finished: str) -> list[str]:
    """One pass of the turn watcher in which these sessions' turns finished: those it tells of."""
    hub.seconds += 1
    hub.engine.results.observe(hub.app.state.directory.list(), hub.seconds)
    return [sid for sid in finished if not hub.engine.results.takes(sid)]


def test_the_handovers_own_turn_is_silent_and_the_next_one_is_not(hub: Fresher) -> None:
    tid, results = hub.fresh_timer(), hub.engine.results
    assert _passes(hub, hub.sid) == [hub.sid]
    hub.at(10)
    assert _passes(hub, hub.sid, "another") == ["another"]
    assert results.quieting(hub.sid) and hub.word(tid) is Clear.CLEARED
    hub.at(10.1)
    assert hub.run(tid).state is RunState.QUEUED  # that turn is over: nothing to wait for
    assert _passes(hub, hub.sid) == [hub.sid]  # a teammate's, before the run
    assert results.quieting(hub.sid)
    hub.over(tid)
    _passes(hub)
    assert not results.quieting(hub.sid)


def test_what_the_owner_wrote_into_it_is_told_as_always(hub: Fresher) -> None:
    hub.fresh_timer()
    hub.at(10)
    hub.wrote = NOON + timedelta(minutes=10, seconds=20)
    hub.idle()
    assert _passes(hub, hub.sid) == [hub.sid] and not hub.engine.results.quieting(hub.sid)


def test_unread_before_it_stays_unread(hub: Fresher) -> None:
    tid = hub.fresh_timer()
    hub.shows(unread=True)
    hub.at(10)
    _passes(hub)
    assert not hub.engine.results.quieting(hub.sid)
    hub.starts_fresh()
    hub.at(10.5)
    assert hub.store.runs.was_unread(hub.run(tid).id)


def test_the_mark_its_handover_left_counts_for_nothing(hub: Fresher) -> None:
    tid = hub.fresh_timer()
    hub.at(10)
    hub.starts_fresh()
    hub.shows(unread=True)  # its own machine's flag, from the handover's turn
    hub.at(10.5)
    assert hub.run(tid).state is RunState.QUEUED and not hub.store.runs.was_unread(hub.run(tid).id)


# --- an agent's own ----------------------------------------------------------------------------------------


@pytest.fixture
def own(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Own:
    return Own(app, tmux, tmp_path)


def test_an_agent_asks_to_start_fresh_for_its_own_timer(own: Own, monkeypatch: pytest.MonkeyPatch) -> None:
    own.said[own.sid] = {"capabilities": CANNOT}
    with pytest.raises(Conflict, match="cannot be started fresh"):
        own.makes("nightly", every=60, fresh=True)
    own.said[own.sid] = {"capabilities": CAN}
    tid = own.makes("nightly", every=60, fresh=True)
    assert own.get(tid).plan.fresh is Fresh.QUIET and "start fresh, with an empty conversation" in own.told  # type: ignore[union-attr]
    assert own.get(own.makes("nightly", every=60)).plan.fresh is Fresh.OFF  # type: ignore[union-attr]  # made anew
    assert "Each run comes to you" in own.told
    with pytest.raises(ValidationError, match="`fresh` is for a timer"):
        own.asks("create_trigger", name="mail", instruction="Read it", fresh=True)


# --- with a real fresh start -------------------------------------------------------------------------------


def test_cleared_handed_over_and_then_the_run_all_typed_in_that_order(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path
) -> None:
    clock = Clock()
    sid, pane, headers = _launch(app, tmux, tmp_path, clock)
    starts, engine = app.state.sessions.fresh_starts, app.state.timer_engine
    app.state.trigger_service.now = clock
    auth = {**_auth(app)}
    plan = {"when": {"kind": "every", "seconds": 600}, "fresh": "always"}
    body = {"name": "nightly", "instruction": "Look at it", "action": {"kind": "deliver", "to": sid}, "plan": plan}
    assert TestClient(app).post("/v1/triggers", headers=auth, json=body).status_code == 201

    def rounds() -> None:
        app.state.monitor.tick()
        starts.tick()
        engine.round()
        app.state.team_tasks.deliver()

    def typed() -> list[str]:
        return [text for kind, text in pane.sent if kind != "key"]

    engine.round()
    clock.advance(601)
    rounds()
    rounds()
    assert typed() == ["/clear"]
    clock.advance(1)
    _hook(app, headers, hook_event_name="SessionStart", source="clear", session_id="conv-b")
    rounds()
    assert len(typed()) == 2 and not typed()[1].startswith("[trigger")
    _hook(app, headers, hook_event_name="UserPromptSubmit", prompt=typed()[1])
    rounds()
    assert len(typed()) == 2
    _hook(app, headers, hook_event_name="Stop", last_assistant_message="Ready.")
    seconds = engine.clock
    rounds()
    engine.clock = lambda: seconds() + 6
    rounds()
    assert typed()[2].startswith("[trigger nightly] Run 1,") and NOT_FRESH not in typed()[2] and len(typed()) == 3
