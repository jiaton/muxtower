"""An agent's own timers over MCP: made at once and without approval, within their bounds; made again under their name;
paused, and not past the owner's pause; its word on a run it was given. Made-up data only."""

import contextvars
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from muxtower.errors import Conflict, Invalid, NotFound
from muxtower.mcp.caller import CALLER, Caller
from muxtower.nodes.asked import _team_tool
from muxtower.runtimes.models import AgentState
from muxtower.triggers.plan_store import PlanRow
from muxtower.triggers.plans import Daily, EndReason, Ends, Every, Once, PausedBy, RunState, Tell
from muxtower.triggers.tools import ENDED, PAUSED, CreateArgs, TriggerTools
from tests.fakes import FakeTmux
from tests.test_inbox_mcp import _rpc, _token_of
from tests.test_timers_results import Agent
from tests.timers import NOON


class Own(Agent):
    def asks(self, tool: str, _by: str | None = None, **arguments: Any) -> str:
        """As the session `_by` (its agent), by muxtower's tool."""
        found = self.app.state.mcp.tools[tool]
        by = _by or self.sid

        def run() -> str:
            CALLER.set(Caller(f"session {by}", by))
            return str(found.run(found.args.model_validate(arguments)))

        return contextvars.copy_context().run(run)

    def plan(self, name: str) -> PlanRow:
        found: PlanRow | None = self.store.plans.get(self.store.by_name(name).id)
        assert found is not None
        return found

    def makes(self, name: str = "check-ci", **plan: Any) -> str:
        """Its id."""
        self.told = self.asks("create_trigger", name=name, instruction="Look at the CI", **(plan or {"every": 10}))
        return str(self.store.by_name(name).id)


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Own:
    return Own(app, tmux, tmp_path)


def refused(hub: Own, match: str, kind: type[Exception] = Invalid, **plan: Any) -> None:
    with pytest.raises(kind, match=match):
        hub.makes("refused", **plan)
    with pytest.raises(NotFound):
        hub.store.by_name("refused")


# --- made -------------------------------------------------------------------------------------------------


def test_made_at_once_for_itself_without_approval(hub: Own) -> None:
    asked: list[Any] = []
    hub.app.state.push.notify_trigger_approval = lambda *a, **k: asked.append(a)
    made = hub.get(hub.makes(every=10))
    assert made.approval.state == "not_needed" and made.needs_owner is None and asked == []
    assert made.origin.kind == "agent" and made.origin.session_id == hub.sid and made.action.to == hub.sid  # type: ignore[union-attr]
    assert made.rate_per_hour is None and made.dedupe is None and made.plan is not None
    assert (made.plan.when, made.plan.ends) == (Every(seconds=600), Ends(runs=50, on=date(2027, 1, 11)))
    assert hub.told.startswith(
        "Timer check-ci set, every 10 min: first 13:10 Europe/Berlin, in 10 min; ends after 50 runs or on 2027-01-11."
    )
    hub.starts(made.id, 10)
    assert hub.keys[-1].startswith("[trigger check-ci] Run 1, planned 13:10. Your own timer, every 10 min.\n")


def test_nine_from_an_agent_in_another_zone_is_the_owners_nine(hub: Own) -> None:
    hub.makes(daily={"time": "09:00", "days": ["tue"]}, until="never")
    plan = hub.store.by_name("check-ci").plan
    assert plan is not None and plan.when == Daily(time="09:00", days=["tue"]) and plan.ends == Ends()  # type: ignore[list-item]
    assert "first 5 Jan 09:00 Europe/Berlin, in 20 h 0 min; no end" in hub.told
    once = hub.get(hub.makes("leave", at="2027-01-04T16:20"))
    assert isinstance(once.plan.when, Once) and once.plan.next_at == NOON + timedelta(hours=3, minutes=20)  # type: ignore[union-attr]
    assert "once: first 16:20 Europe/Berlin, in 3 h 20 min; ends with it" in hub.told


@pytest.mark.parametrize(("system", "told"), [("UTC", "first 12:10 UTC, in 10 min (the owner's own zone is not known")])
def test_it_says_utc_where_it_is_utc(hub: Own, system: str, told: str) -> None:
    hub.service.planner.setting, hub.service.planner.system = lambda: "", lambda: system
    hub.makes(every=10)
    assert told in hub.told


@pytest.mark.parametrize(
    ("until", "ends"),
    [
        (500, Ends(runs=500)), ("500", Ends(runs=500)), ("2027-09-30", Ends(on=date(2027, 9, 30))),
        ("never", Ends()), (None, Ends(runs=50, on=date(2027, 1, 11))),
    ],
)  # fmt: skip
def test_until(hub: Own, until: Any, ends: Ends) -> None:
    assert hub.get(hub.makes(every=60, until=until)).plan.ends == ends  # type: ignore[union-attr]


def test_its_bounds(hub: Own) -> None:
    refused(hub, "every 30 seconds at most", every=0.4)
    refused(hub, "once an hour or less often", every=59, until="never")
    refused(hub, "1 or more", every=10, until=0)
    refused(hub, "last day is over.*it is 2027-01-04 13:00 in Europe/Berlin", every=10, until="2027-01-03")
    refused(hub, "that time has passed.*it is 2027-01-04 13:00 in Europe/Berlin", at="2027-01-04T12:59")
    refused(hub, "ends with it", at="2027-01-04T14:00", until=3)
    refused(hub, "one of `at`, `every` and `daily`", every=10, daily={"time": "09:00"})
    refused(hub, "one of `at`, `every` and `daily`", until=3)
    hub.makes(every=0.5)
    for bad in ({"every": 0}, {"daily": {"time": "9am"}}, {"until": "soon", "every": 10}, {"every": 1e9}):
        with pytest.raises(ValidationError):
            CreateArgs.model_validate({"name": "x", "instruction": "y", **bad})


def test_ten_active_ones_a_session(hub: Own) -> None:
    for n in range(10):
        hub.makes(f"timer-{n}", every=10)
    refused(hub, "you have 10 timers already", every=10)
    hub.makes("timer-3", every=20)  # its own again
    other = hub.agent("other")
    hub.asks("create_trigger", _by=other, name="others", instruction="Look", every=10)
    hub.asks("change_trigger", name="timer-1", action="pause")
    refused(hub, "you have 10 timers already", every=10)
    hub.store.plans.end(hub.store.by_name("timer-1").id, NOON, EndReason.RUNS)
    hub.makes("eleventh", every=10)
    with hub.store.db.connect() as conn:  # a no by an older daemon's card
        conn.execute("UPDATE triggers SET approval = 'rejected' WHERE name = 'timer-2'")
    hub.makes("twelfth", every=10)
    refused(hub, "you have 10 timers already", every=10)
    hub.patch(hub.store.by_name("timer-3").id, enabled=False)  # the owner's pause, which it cannot clear away
    hub.makes("thirteenth", every=10)
    refused(hub, "you have 10 timers already", every=10)
    hub.store.plans.save(hub.store.by_name("timer-4").id, replace(hub.plan("timer-4"), paused_by=PausedBy.FAILURES))
    refused(hub, "you have 10 timers already", every=10)


def test_an_event_trigger_still_waits_for_the_owner(hub: Own) -> None:
    told = hub.asks("create_trigger", name="releases", instruction="Read the notes")
    made = hub.store.by_name("releases")
    assert "waits for the owner's approval" in told and made.plan is None and made.approval.state == "pending"
    with pytest.raises(Conflict, match="already named"):
        hub.asks("create_trigger", name="releases", instruction="Look", every=10)


# --- made again under its name ----------------------------------------------------------------------------


def test_made_again_it_is_the_same_one_and_its_history_goes_on(hub: Own) -> None:
    tid = hub.makes(every=10, until=1)
    hub.patch(tid, plan={"when": {"kind": "every", "seconds": 600}, "ends": {"runs": 1}, "tell": "needs"})
    hub.turn(tid, 10)
    assert hub.get(tid).plan.ended is not None  # type: ignore[union-attr]
    assert hub.makes(daily={"time": "15:00"}) == tid
    made = hub.get(tid)
    assert made.plan.ended is None and made.plan.runs == 0 and made.plan.tell is Tell.NEEDS  # type: ignore[union-attr]
    hub.turn(tid, 120)
    assert hub.run(tid).number == 2 and len(hub.runs(tid)) == 2


def test_made_again_in_its_own_run_that_run_goes_on(hub: Own) -> None:
    tid = hub.makes(every=10, until=1)
    hub.starts(tid, 10)
    assert hub.makes(every=10, until=1) == tid and hub.result(tid) == "going"
    hub.shows(AgentState.BUSY, 4)
    hub.asks("change_trigger", name="check-ci", action="nothing_new")
    hub.shows(AgentState.IDLE, 8)
    assert hub.result(tid) == "nothing_new" and hub.get(tid).plan.ended is None  # type: ignore[union-attr]


def test_made_again_while_a_run_of_the_old_plan_waits(hub: Own) -> None:
    tid = hub.makes(every=10)
    hub.at(10)
    assert hub.run(tid).state is RunState.QUEUED
    hub.makes(every=30)
    assert hub.runs(tid) == [(None, "ended", "skipped", "ended", 1)] and hub.held() == []
    assert hub.get(tid).plan.runs == 0  # type: ignore[union-attr]


def test_one_the_owner_rejected_stays_so(hub: Own) -> None:
    """On an older daemon, which shows a card for it."""
    tid = hub.makes(every=10)
    with hub.store.db.connect() as conn:
        conn.execute("UPDATE triggers SET approval = 'rejected' WHERE id = ?", (tid,))
    with pytest.raises(Conflict, match="the owner rejected check-ci: it stays as it is"):
        hub.makes(every=20)
    for action in ("resume", "delete"):
        with pytest.raises(Conflict, match="the owner rejected check-ci: only they"):
            hub.asks("change_trigger", name="check-ci", action=action)
    assert hub.get(tid).approval.state == "rejected"


def test_once_the_owner_changed_it_it_is_not_replaced(hub: Own) -> None:
    tid = hub.makes(every=10)
    hub.patch(tid, instruction="Look at the release")
    with pytest.raises(Conflict, match="the owner changed check-ci, and it is theirs now"):
        hub.makes(every=20)
    made = hub.get(tid)
    assert made.instruction == "Look at the release" and made.plan.when == Every(seconds=600)  # type: ignore[union-attr]
    assert "the owner's now" in hub.asks("list_triggers")
    with pytest.raises(Conflict, match="the owner changed check-ci: only they delete it"):
        hub.asks("change_trigger", name="check-ci", action="delete")
    assert hub.get(tid).enabled


def test_anothers_name_is_taken(hub: Own) -> None:
    hub.timer(hub.sid, "owners")
    hub.asks("create_trigger", _by=hub.agent("other"), name="others", instruction="Look", every=10)
    for name in ("owners", "others"):
        with pytest.raises(Conflict, match="already named"):
            hub.makes(name, every=10)


# --- who may change what ----------------------------------------------------------------------------------


def test_it_pauses_and_resumes_its_own(hub: Own) -> None:
    tid = hub.makes(every=10)
    hub.at(10)
    hub.asks("change_trigger", name="check-ci", action="pause")
    assert hub.get(tid).paused_by is PausedBy.AGENT and hub.held() == [] and hub.get(tid).plan.runs == 0  # type: ignore[union-attr]
    hub.at(25)
    told = hub.asks("change_trigger", name="check-ci", action="resume")
    assert told == "Trigger check-ci resumed, next 13:30 Europe/Berlin, in 5 min."
    hub.at(30)
    assert len(hub.held()) == 1 and hub.get(tid).plan.runs == 1  # type: ignore[union-attr]
    hub.asks("change_trigger", name="check-ci", action="delete")
    with pytest.raises(NotFound):
        hub.get(tid)


def test_not_past_the_owners_pause(hub: Own) -> None:
    tid = hub.makes(every=10)
    hub.patch(tid, enabled=False)
    with pytest.raises(Conflict, match="the owner paused check-ci"):
        hub.asks("change_trigger", name="check-ci", action="resume")
    with pytest.raises(Conflict, match="the owner paused check-ci"):
        hub.makes(every=10)
    with pytest.raises(Conflict, match="the owner paused check-ci: only they delete it"):
        hub.asks("change_trigger", name="check-ci", action="delete")
    hub.asks("change_trigger", name="check-ci", action="pause")  # still the owner's
    assert hub.get(tid).paused_by is PausedBy.OWNER and "paused by the owner" in hub.asks("list_triggers")


def test_it_resumes_one_that_paused_itself_but_not_one_that_ended(hub: Own) -> None:
    hub.tries_again()
    tid = hub.makes(every=10)
    for minute in (10, 20, 30):
        hub.starts(tid, minute)
        hub.fails()
    assert "paused by itself, after failed runs" in hub.asks("list_triggers")
    hub.asks("change_trigger", name="check-ci", action="resume")
    assert hub.get(tid).enabled
    hub.store.plans.end(tid, NOON, EndReason.DATE)
    with pytest.raises(Conflict, match="create_trigger with the same name"):
        hub.asks("change_trigger", name="check-ci", action="resume")


def test_anothers_timer_is_out_of_reach(hub: Own) -> None:
    hub.makes(every=10)
    other = hub.agent("other")
    assert hub.asks("list_triggers", _by=other) == "You have no triggers."
    for action in ("pause", "resume", "delete"):
        with pytest.raises(NotFound, match="you have no trigger named"):
            hub.asks("change_trigger", _by=other, name="check-ci", action=action)


# --- its word on a run ------------------------------------------------------------------------------------


def test_nothing_new_and_done_by_its_tool(hub: Own) -> None:
    tid = hub.makes(every=10)
    hub.starts(tid, 10)
    told = hub.asks("change_trigger", name="check-ci", action="nothing_new")
    assert told == "Noted: nothing new in Run 1 of check-ci. End your turn now, without a report."
    hub.shows(AgentState.BUSY, 4)
    hub.shows(AgentState.IDLE, 8)
    hub.starts(tid, 20)
    with pytest.raises(Conflict, match="went to another session"):
        hub.asks("change_trigger", _by=hub.agent("other"), name="check-ci", action="done")
    assert hub.asks("change_trigger", name="check-ci", action="done") == "check-ci has ended: it goes off no more."
    assert hub.get(tid).plan.ended.why is EndReason.DONE  # type: ignore[union-attr]


def test_done_leaves_the_owners_pause(hub: Own) -> None:
    """Paused while the run goes: ended, the timer could be made anew."""
    tid = hub.makes(every=10)
    hub.starts(tid, 10)
    hub.patch(tid, enabled=False)
    told = hub.asks("change_trigger", name="check-ci", action="done")
    assert told == "Noted. The owner paused check-ci: it stays paused, and only they start it again."
    with pytest.raises(Conflict, match="the owner paused check-ci"):
        hub.makes(every=10)
    hub.shows(AgentState.BUSY, 4)
    hub.shows(AgentState.IDLE, 8)
    made = hub.get(tid)
    assert hub.result(tid) == "finished" and made.plan.ended is None  # type: ignore[union-attr]
    assert not made.enabled and made.paused_by is PausedBy.OWNER


def test_the_owners_timer_takes_its_word_too_and_goes_on(hub: Own) -> None:
    tid = hub.timer(hub.sid, "owners")
    hub.starts(tid, 10)
    told = hub.asks("change_trigger", name="owners", action="done")
    assert "the owner's and goes on" in told and hub.get(tid).plan.ended is None  # type: ignore[union-attr]
    for action in ("pause", "resume", "delete"):
        with pytest.raises(NotFound):
            hub.asks("change_trigger", name="owners", action=action)


# --- listed -----------------------------------------------------------------------------------------------


def test_listed_with_its_next_time_and_last_result(hub: Own) -> None:
    tid = hub.makes(every=10)
    assert hub.asks("list_triggers") == (
        "check-ci · timer, every 10 min · on · next 13:10 Europe/Berlin, in 10 min · ends after 50 runs or on "
        "2027-01-11 · no run yet · Look at the CI"
    )
    hub.turn(tid, 10, say="nothing_new")
    assert "next 13:20 Europe/Berlin, in 10 min" in hub.asks("list_triggers")
    assert "Run 1 nothing new 13:10" in hub.asks("list_triggers")
    hub.store.plans.end(tid, NOON, EndReason.RUNS)
    assert "ended (its number of runs)" in hub.asks("list_triggers")


# --- over the wire ----------------------------------------------------------------------------------------


def test_over_mcp_and_from_a_node(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    hub = Own(app, tmux, tmp_path)
    session = app.state.sessions.record(hub.sid)
    arguments = {"name": "check-ci", "instruction": "Look at the CI", "every": 10, "until": "2027-02-01"}
    said = _rpc(TestClient(app), _token_of(tmux, session.tmux_session), "tools/call",
                {"name": "create_trigger", "arguments": arguments}).json()["result"]  # fmt: skip
    assert not said["isError"] and "Timer check-ci set" in said["content"][0]["text"]
    assert hub.store.by_name("check-ci").plan.ends == Ends(on=date(2027, 2, 1))
    with pytest.raises(NotFound, match="build-box~abc"):  # its caller is the node's own session, never another
        contextvars.copy_context().run(
            _team_tool,
            app.state.mcp,
            "build-box",
            {"tool": "create_trigger", "arguments": arguments, "session_id": "abc"},
        )


def test_what_a_node_sends_its_hub_is_json_without_what_was_not_given(hub: Own) -> None:
    sent: list[dict[str, Any]] = []

    def forward(name: str, arguments: dict[str, Any], session_id: str | None) -> str:
        sent.append(arguments)
        return "ok"

    state = hub.app.state
    made = TriggerTools(
        hub.store, hub.tasks, state.audit, lambda *_: None, state.trigger_service.planner, hub.results, forward
    )
    tools = {t.name: t for t in made.tools()}
    args = {"name": "x", "instruction": "y"}
    for extra in ({}, {"at": "2027-01-04T16:20:00"}, {"every": 10, "until": "2027-02-01"}):
        tools["create_trigger"].run(CreateArgs.model_validate(args | extra))
    assert sent == [args, args | {"at": "2027-01-04T16:20:00"}, args | {"every": 10.0, "until": "2027-02-01"}]


def test_every_reason_of_a_pause_and_of_an_end_has_its_words() -> None:
    """A timer of an agent's paused for one without them, and `list_triggers` failed for that agent."""
    assert [why for why in PausedBy if not PAUSED.get(why)] == []
    assert [why for why in EndReason if not ENDED.get(why)] == []
