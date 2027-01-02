"""Whose doing a trigger goes by now, and which others it goes round with: as it is listed, and before it is saved. What
a joined computer is told of it. Made-up data only."""

from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.nodes.protocol import EVENTS_SINCE
from muxtower.nodes.store import Joined
from muxtower.triggers import routes
from muxtower.triggers.models import Trigger
from muxtower.triggers.plans import EndReason, PausedBy, RunBy, TriggerRun
from muxtower.triggers.session_events import SessionEvents
from tests.fakes import FakeTmux
from tests.session_doings import Doings
from tests.session_triggers import events, made, row_of, takes_events, waiting
from tests.timers import Hub

SHOP = "acme/shop"


class Shop(Hub):
    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path) -> None:
        super().__init__(app, tmux, folder)
        takes_events(self)
        Doings(self)  # their conversations can be read
        self.pm, self.writer, self.tester = (self.agent(n, n) for n in ("pm", "writer", "tester"))
        for session in (self.pm, self.writer, self.tester):
            app.state.teams.set_project(session, SHOP)

    def told(self, trigger_id: str) -> dict[str, Any]:
        """As the list tells it, which says the same as the trigger alone."""
        listed = self.client.get("/v1/triggers", headers=self.auth).json()
        found: dict[str, Any] = next(t for t in listed if t["id"] == trigger_id)
        assert self.client.get(f"/v1/triggers/{trigger_id}", headers=self.auth).json() == found
        return found

    def first(self, trigger_id: str) -> tuple[int, list[tuple[str, bool]]]:
        watched = self.told(trigger_id)["watched"]
        return watched["count"], [(s["name"], s["gone"]) for s in watched["first"]]

    def all_of(self, trigger_id: str) -> list[str]:
        found = self.client.get(f"/v1/triggers/{trigger_id}/watched", headers=self.auth).json()
        assert all(s["session_id"] and s["machine"] for s in found)
        return [s["name"] for s in found]

    def check(self, action: dict[str, Any], by: SessionEvents, status: int = 200, **more: Any) -> dict[str, Any]:
        body = {"action": action, "events": by.model_dump(mode="json"), **more}
        answer = self.client.post("/v1/triggers/check", headers=self.auth, json=body)
        assert answer.status_code == status, answer.text
        found: dict[str, Any] = answer.json()
        return found

    def look(self) -> None:
        self.app.state.trigger_events.look()


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Shop:
    return Shop(app, tmux, tmp_path)


def to(session: str) -> dict[str, Any]:
    return {"kind": "deliver", "to": session}


# --- whom it means -----------------------------------------------------------------------------------------


def test_named_ones_by_name_and_the_first_three(hub: Shop) -> None:
    more = [hub.agent(f"worker-{n}") for n in range(3)]
    tid = made(hub, hub.pm, events(hub.writer, hub.tester, *more))
    assert hub.first(tid) == (5, [("writer", False), ("tester", False), ("worker-0", False)])
    assert hub.all_of(tid) == ["writer", "tester", "worker-0", "worker-1", "worker-2"]


def test_of_a_project_those_there_now_and_never_its_own(hub: Shop) -> None:
    tid = made(hub, f"pm@{SHOP}", events(project="Acme/Shop"))
    assert hub.first(tid) == (2, [("tester", False), ("writer", False)])
    late = hub.agent("late")
    hub.app.state.teams.set_project(late, SHOP)
    hub.says(hub.writer, hidden=True)
    hub.says(hub.tester, archived_at=hub.clock)
    assert hub.first(tid) == (1, [("late", False)]) and hub.all_of(tid) == ["late"]
    hub.app.state.directory.concierge_id = late
    assert hub.first(tid) == (0, []) and hub.all_of(tid) == []


def test_not_the_one_it_goes_to_though_it_is_named(hub: Shop) -> None:
    """By its role it may come to mean one of them."""
    tid = made(hub, f"writer@{SHOP}", events(hub.writer, hub.tester))
    assert hub.first(tid) == (1, [("tester", False)]) and hub.all_of(tid) == ["tester"]


def test_nor_those_it_started(hub: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    tid = made(hub, None, events(project=SHOP))
    start = {"kind": "start", "project": SHOP}
    assert hub.patch(tid, action=start)["watched"]["count"] == 3
    run = waiting(hub, tid).model_copy(update={"session_id": hub.tester})
    monkeypatch.setattr(hub.store.runs, "made", lambda _tid: [run])
    assert hub.all_of(tid) == ["pm", "writer"]


@pytest.mark.parametrize("state", ["on", "paused", "waits", "ended"])
def test_whatever_its_state(hub: Shop, state: str) -> None:
    asked = {"whose": "asked", "by": hub.pm, "approved": False} if state == "waits" else {}
    tid = made(hub, hub.pm, events(hub.writer), **asked)  # type: ignore[arg-type]
    if state == "paused":
        hub.patch(tid, enabled=False)
    if state == "ended":
        hub.store.plans.end(tid, hub.clock, EndReason.DONE)
    assert hub.first(tid) == (1, [("writer", False)])


def test_one_that_is_gone_stays_by_its_last_name_and_is_marked(hub: Shop) -> None:
    other = made(hub, hub.pm, events(hub.writer, hub.tester), name="paused-one")
    hub.patch(other, enabled=False)
    tid = made(hub, hub.pm, events(hub.writer, hub.tester))
    hub.says(hub.writer, name="the writer")
    hub.look()
    hub.says(hub.writer, name="the writer", archived_at=hub.clock)
    for one in (tid, other):
        assert hub.first(one) == (2, [("the writer", True), ("tester", False)])
        assert hub.all_of(one) == ["the writer", "tester"]
        assert row_of(hub, one).when == events(hub.writer, hub.tester)


@pytest.mark.parametrize("enabled", [True, False])
def test_one_that_is_not_listed_has_the_name_it_had_last(hub: Shop, enabled: bool) -> None:
    tid = made(hub, hub.pm, events(hub.writer))
    hub.patch(tid, enabled=enabled)
    hub.says(hub.writer, name="the writer")
    hub.look()
    hub.unlisted.add(hub.writer)
    assert hub.first(tid) == (1, [("the writer", False)])  # missing alone does not say that it is gone


def test_one_whose_computer_is_away_is_not_gone_and_one_taken_off_is(hub: Shop) -> None:
    finder = hub.app.state.trigger_events.finder
    far = "build-box~abc"
    tid = made(hub, hub.pm, events(far, hub.writer))
    hub.store.runs.events.call(tid, {far: "builder"})
    finder.here = lambda: {"build-box": False}
    assert hub.first(tid) == (2, [("builder", False), ("writer", False)])
    finder.here = dict
    assert hub.first(tid) == (2, [("builder", True), ("writer", False)])


def test_one_that_goes_on_as_another_is_not_gone(hub: Shop) -> None:
    hub.app.state.trigger_events.finder.goes_on = lambda sid: sid == hub.writer
    tid = made(hub, hub.pm, events(hub.writer))
    hub.says(hub.writer, archived_at=hub.clock)
    assert hub.first(tid) == (1, [("writer", False)])


def test_the_whole_list_has_all_that_are_counted_also_one_gone_beyond_the_first_three(hub: Shop) -> None:
    named = [hub.agent(f"worker-{n}") for n in range(5)]
    tid = made(hub, hub.pm, events(*reversed(named)))
    hub.says(named[0], archived_at=hub.clock)
    hub.look()
    told = hub.told(tid)["watched"]
    every = hub.client.get(f"/v1/triggers/{tid}/watched", headers=hub.auth).json()
    assert told["count"] == len(every) == 5
    assert [(s["session_id"], s["gone"]) for s in every] == [(sid, sid == named[0]) for sid in reversed(named)]
    assert [{k: s[k] for k in ("session_id", "name", "gone")} for s in every[:3]] == told["first"]


def test_a_timer_and_one_from_outside_have_none(hub: Shop) -> None:
    told = hub.told(hub.timer(hub.pm))
    assert (told["watched"], told["round_with"]) == (None, [])


def test_the_sessions_are_read_once_for_the_whole_list(hub: Shop) -> None:
    for n in range(4):
        made(hub, f"pm@{SHOP}", events(project=SHOP), name=f"tell-{n}")
    # After a change the first list of sessions reads the triggers once too, for approvals that wait (`store.asks`).
    hub.client.get("/v1/triggers", headers=hub.auth)
    directory, read = hub.app.state.directory, []
    listed = directory.list
    directory.list = lambda *a, **k: read.append(1) or listed(*a, **k)
    counted, today = [], hub.store.nets.today
    hub.store.nets.today = lambda tid, now: counted.append(tid) or today(tid, now)  # type: ignore[method-assign,func-returns-value]
    hub.client.get("/v1/triggers", headers=hub.auth)
    assert len(read) == 1 and len(counted) == 4  # and the triggers too


# --- changed by the owner, with one of them gone ------------------------------------------------------------


def test_a_change_with_one_gone_is_taken_and_it_stays_marked(hub: Shop) -> None:
    tid = made(hub, hub.pm, events(hub.writer, hub.tester), whose="asked", by=hub.pm)
    hub.look()
    hub.says(hub.writer, archived_at=hub.clock)
    hub.look()
    hub.clock += timedelta(minutes=1)
    assert hub.patch(tid, name="new-name")["approval"]["state"] == "approved"
    plan = hub.told(tid)["plan"]
    sent = {"events": plan["events"], "ends": plan["ends"]}
    assert hub.patch(tid, plan=sent)["approval"]["state"] == "approved"
    assert hub.get(tid).origin.kind == "agent"  # nothing of what it does changed
    for change in ({"instruction": "Look again"}, {"plan": {**sent, "events": {**sent["events"], "on": ["failed"]}}}):
        told = hub.patch(tid, **change)
        assert told["plan"]["events"]["sessions"] == [hub.writer, hub.tester]
        assert told["watched"]["first"][0] == {"session_id": hub.writer, "name": "writer", "gone": True}
        assert told["approval"]["state"] == "approved"
    hub.look()
    told_again = [e.what for e in hub.store.runs.events.waiting(tid)]
    assert told_again == []  # its end is not told a second time


def test_all_gone_and_ended_one_that_is_there_starts_it_anew(hub: Shop) -> None:
    tid = made(hub, hub.pm, events(hub.writer))
    hub.look()
    hub.says(hub.writer, archived_at=hub.clock)
    hub.look()
    hub.engine.round()
    hub.over(tid)
    hub.engine.round()
    ended = hub.told(tid)
    assert ended["plan"]["ended"]["why"] == "archived" and ended["watched"]["first"][0]["gone"] is True
    both = events(hub.writer, hub.tester).model_dump(mode="json")
    told = hub.patch(tid, plan={"events": both})
    assert (told["plan"]["ended"], told["enabled"], told["plan"]["runs"]) == (None, True, 0)
    assert [s["gone"] for s in told["watched"]["first"]] == [True, False]
    hub.look()
    assert hub.store.runs.events.waiting(tid) == []


# --- round ---------------------------------------------------------------------------------------------------


def test_two_that_face_each_other_go_round(hub: Shop) -> None:
    one = made(hub, hub.writer, events(hub.tester), name="tell-writer")
    two = made(hub, f"tester@{SHOP}", events(project=SHOP), name="tell-tester")
    apart = made(hub, hub.pm, events(hub.agent("other")), name="apart")
    assert [hub.told(t)["round_with"] for t in (one, two, apart)] == [["tell-tester"], ["tell-writer"], []]


def test_of_three_the_shortest_way_back(hub: Shop) -> None:
    first = made(hub, hub.writer, events(hub.pm), name="a-first")
    made(hub, hub.tester, events(hub.writer), name="b-second")
    made(hub, hub.pm, events(hub.tester), name="c-third")
    assert hub.told(first)["round_with"] == ["b-second", "c-third"]
    made(hub, hub.pm, events(hub.writer), name="d-short")
    assert hub.told(first)["round_with"] == ["d-short"]


@pytest.mark.parametrize("why", ["paused", "waits", "ended", "push"])
def test_one_that_does_not_go_off_or_wakes_nobody_closes_no_circle(hub: Shop, why: str) -> None:
    one = made(hub, hub.writer, events(hub.tester), name="tell-writer")
    asked = {"whose": "asked", "by": hub.pm, "approved": False} if why == "waits" else {}
    to_whom = None if why == "push" else hub.tester
    two = made(hub, to_whom, events(hub.writer), name="tell-tester", **asked)  # type: ignore[arg-type]
    if why == "paused":
        hub.patch(two, enabled=False)
    if why == "ended":
        hub.store.plans.end(two, hub.clock, EndReason.DONE)
    assert hub.told(one)["round_with"] == hub.told(two)["round_with"] == []


def test_new_sessions_of_a_project_wake_what_goes_by_it(hub: Shop) -> None:
    starts = made(hub, None, events(hub.pm), name="starts")
    hub.patch(starts, action={"kind": "start", "project": "Acme/shop"})
    back = made(hub, hub.pm, events(project=SHOP), name="back")
    assert (hub.told(starts)["round_with"], hub.told(back)["round_with"]) == (["back"], ["starts"])
    hub.patch(starts, action={"kind": "start", "project": "acme/else"})
    assert hub.told(back)["round_with"] == []


# --- before it is saved --------------------------------------------------------------------------------------


def test_a_check_says_what_it_would_go_round_with(hub: Shop) -> None:
    one = made(hub, hub.writer, events(hub.tester), name="tell-writer")
    before = hub.store.all()
    assert hub.check(to(hub.tester), events(hub.writer)) == {"round_with": ["tell-writer"], "itself": False}
    assert hub.check(to(hub.pm), events(hub.writer)) == {"round_with": [], "itself": False}
    # The one that is changed is not there as it was.
    assert hub.check(to(hub.tester), events(hub.writer), id=one) == {"round_with": [], "itself": False}
    assert hub.check({"kind": "notify"}, events(hub.writer)) == {"round_with": [], "itself": False}
    assert hub.store.all() == before


def test_a_check_says_that_saving_is_refused(hub: Shop) -> None:
    assert hub.check(to(hub.writer), events(hub.writer, hub.tester))["itself"] is True
    body = {"name": "x", "instruction": "x", "action": to(hub.writer)}
    plan = {"events": events(hub.writer, hub.tester).model_dump(mode="json")}
    assert hub.client.post("/v1/triggers", headers=hub.auth, json={**body, "plan": plan}).status_code == 400
    # By its role it is not refused, and never set off by itself.
    assert hub.check(to(f"writer@{SHOP}"), events(hub.writer)) == {"round_with": [], "itself": False}
    nobody = hub.check(to("nobody@acme/shop"), events(hub.writer))
    assert nobody == {"round_with": [], "itself": False}


def test_a_joined_computer_checks_nothing(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> None:
    app = make_app(state_dir=tmp_path / "node")
    hub = Shop(app, tmux, tmp_path)
    app.state.hub.store.save(Joined(url="https://hub.example", name="build-box", token="t"))
    assert "on the hub" in hub.check(to(hub.pm), events(hub.writer), status=409)["detail"]


# --- what a joined computer is told ---------------------------------------------------------------------------


def _asks(hub: Shop, op: str, version: int) -> Any:
    state, params = hub.app.state, {"op": op, "session": "abc"}
    return routes.answer(state.triggers, state.trigger_service, state.audit, params, "build-box", state.teams,
                         state.team_tasks, version)  # fmt: skip


def test_a_computer_knows_its_own_sessions_by_its_own_ids(hub: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    mine, other = "build-box~abc", "mac~abc"
    tid = made(hub, hub.pm, events(mine, other))
    hub.store.runs.events.add(tid, mine, "finished", "2027-01-04T11:00:00+00:00", "builder", "line")
    hub.store.runs.events.add(tid, other, "failed", "2027-01-04T11:00:00+00:00", "keeper", "line")
    run = hub.store.runs.claim(tid, "tell-me", RunBy.EVENT, hub.clock)
    assert isinstance(run, TriggerRun)
    hub.store.runs.events.take(run.id, [e.id for e in hub.store.runs.events.waiting(tid)])
    told = _asks(hub, "list", EVENTS_SINCE)[0]
    assert told["plan"]["events"]["sessions"] == ["abc", other]
    assert [s["session_id"] for s in told["watched"]["first"]] == ["abc", other]
    assert [s["session_id"] for s in told["run"]["told"]["first"]] == ["abc", other]
    monkeypatch.setattr(hub.service, "runs_in", lambda *_: [hub.run(tid).model_copy(update={"session_id": mine})])
    there = _asks(hub, "runs", EVENTS_SINCE)[0]
    assert [s["session_id"] for s in there["told"]["first"]] == ["abc", other] and there["session_id"] == "abc"
    assert hub.get(tid).plan.events == events(mine, other)  # type: ignore[union-attr]


@pytest.mark.parametrize("by", [PausedBy.ROUNDS, PausedBy.AWAY])
def test_an_older_one_is_told_no_word_it_cannot_read(hub: Shop, by: PausedBy, monkeypatch: pytest.MonkeyPatch) -> None:
    """One would cost it the whole list."""
    tid = made(hub, hub.pm, events(hub.writer))
    waiting(hub, tid)
    monkeypatch.setattr(hub.service, "runs_in", lambda *_: [hub.run(tid)])
    old, new = _asks(hub, "list", EVENTS_SINCE - 1)[0], _asks(hub, "list", EVENTS_SINCE)[0]
    assert (old["run"]["by"], new["run"]["by"]) == ("plan", "event")
    assert [_asks(hub, "runs", v)[0]["by"] for v in (EVENTS_SINCE - 1, EVENTS_SINCE)] == ["plan", "event"]
    hub.engine.round()
    hub.over(tid)
    assert _asks(hub, "list", EVENTS_SINCE - 1)[0]["last_run"]["by"] == "plan"
    with hub.store.db.connect() as conn:
        conn.execute("UPDATE triggers SET enabled = 0")
    hub.store.plans.save(tid, replace(row_of(hub, tid), paused_by=by))
    old, new = _asks(hub, "list", EVENTS_SINCE - 1)[0], _asks(hub, "list", EVENTS_SINCE)[0]
    assert (old["paused_by"], old["needs_owner"], old["enabled"]) == (None, None, False)
    assert (new["paused_by"], new["needs_owner"]) == (str(by), str(by)) and Trigger.model_validate(new)
