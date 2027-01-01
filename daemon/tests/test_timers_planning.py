"""Timers made and changed by the owner's devices: the plan taken whole, whose it is, paused, run now, its zone, and
what a plan kept by a newer daemon is taken for. Made-up data only."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.runtimes.models import AgentState
from muxtower.triggers.clock import known_zone, owners_zone
from muxtower.triggers.plans import EndReason, Every, PausedBy
from tests.fakes import FakeTmux
from tests.timers import NOON, TEN, Hub

EVERY = {"kind": "every", "seconds": 600}
DAILY = {"kind": "daily", "time": "09:00"}


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Hub:
    return Hub(app, tmux, tmp_path)


def refused(hub: Hub, status: int, **body: Any) -> str:
    spec = {"name": "check-ci", "instruction": "look", "action": {"kind": "deliver", "to": "a1"}, **body}
    said = hub.client.post("/v1/triggers", headers=hub.auth, json=spec)
    assert said.status_code == status, said.text
    return str(said.json()["detail"])


# --- made -------------------------------------------------------------------------------------------------


def test_what_a_timer_cannot_be_is_refused(hub: Hub) -> None:
    plan = {"when": EVERY}
    assert "session that exists" in refused(hub, 409, plan=plan, action={"kind": "notify"})
    assert "session that exists" in refused(hub, 409, plan=plan, action={"kind": "start", "message": "go"})
    assert "no filter" in refused(hub, 409, plan=plan, dedupe={"days": 1})
    assert "no filter" in refused(hub, 409, plan=plan, filter=[{"field": "a", "op": "equals", "value": "b"}])
    assert "text" in refused(hub, 400, plan=plan, instruction=None)
    assert "has passed" in refused(hub, 400, plan={"when": {"kind": "once", "at": "2027-01-04T12:59:00"}})
    assert "before it starts" in refused(hub, 400, plan={"when": EVERY, "ends": {"on": "2027-01-03"}})
    for edge in (
        {"when": {"kind": "once", "at": "0001-01-01T00:00:00+14:00"}},
        {"when": EVERY, "ends": {"on": "9999-12-31"}},
    ):
        assert "years 2000 to 2999" in refused(hub, 400, plan=edge)
    assert hub.store.all() == []


def test_a_timer_takes_no_events_and_has_no_secret(hub: Hub) -> None:
    tid = hub.timer(hub.agent())
    hub.store.by_name("check-ci")
    for path, body in (
        (f"/v1/triggers/{tid}/test", {"payload": 1}),
        (f"/v1/triggers/{tid}/secret", None),
        ("/v1/triggers/fire-by-name", {"name": "check-ci"}),
    ):
        assert hub.client.post(path, headers=hub.auth, json=body).status_code == 409
    secret = hub.store.rotate(tid)  # as an older daemon could
    fired = hub.client.post(f"/v1/triggers/{tid}/fire/{secret}", json={"id": 1})
    assert fired.status_code == 409 and hub.held() == [] and hub.store.firings(tid) == []


def test_a_node_keeps_none(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hub.service, "keeps_timers", lambda: False)
    assert "kept on the hub" in refused(hub, 409, plan={"when": EVERY})


# --- its zone ---------------------------------------------------------------------------------------------


def test_utc_by_name_is_what_a_container_says_and_not_the_owners_zone() -> None:
    names = ("UTC", "UCT", "Zulu", "Universal", "Greenwich", "GMT", "GMT0", "GMT+0", "GMT-0")
    for name in [*names, *(f"Etc/{n}" for n in names)]:
        assert owners_zone("", name) is None, name
        if known_zone(name):  # not every machine has all of them
            assert owners_zone(name, "Europe/Berlin") == name  # set by the owner: so it is
    for place in ("Europe/London", "Africa/Abidjan", "Etc/GMT+5"):
        assert owners_zone("", place) == place
    assert owners_zone("Europe/Paris", "Europe/Berlin") == "Europe/Paris" and owners_zone("", None) is None


@pytest.mark.parametrize(
    ("setting", "system", "browser", "told", "kept"),
    [
        ("Europe/Paris", "UTC", "Asia/Tokyo", "Europe/Paris", "Europe/Paris"),
        ("UTC", "Europe/Berlin", "Asia/Tokyo", "UTC", "UTC"),
        ("", "Europe/Berlin", "Asia/Tokyo", "Europe/Berlin", "Europe/Berlin"),
        ("", "Etc/UTC", "Asia/Tokyo", None, "Asia/Tokyo"),
        ("", "Etc/UTC", None, None, "Etc/UTC"),
        ("", None, "Asia/Tokyo", None, "Asia/Tokyo"),
        ("", None, None, None, None),
    ],
)
def test_the_zone_told_is_the_zone_kept(
    hub: Hub, setting: str, system: str | None, browser: str | None, told: str | None, kept: str | None
) -> None:
    planner = hub.service.planner
    planner.setting, planner.system = lambda: setting, lambda: system
    timers = hub.client.get("/v1/triggers/timers", headers=hub.auth).json()
    assert timers == {"available": True, "zone": told, "level": 1}
    plan = {"when": DAILY, "browser_zone": browser}
    if kept is None:
        assert "which time zone" in refused(hub, 400, plan=plan)
        return
    assert hub.get(hub.timer(hub.agent(), **plan)).plan.zone == kept  # type: ignore[union-attr]


# --- changed ----------------------------------------------------------------------------------------------


def test_the_same_when_keeps_its_grid_its_next_time_and_its_count(hub: Hub) -> None:
    tid = hub.timer(hub.agent(), ends={"runs": 5})
    hub.at(10), hub.over(tid)
    hub.clock = NOON + timedelta(minutes=13)
    plan = hub.patch(tid, plan={"when": EVERY, "ends": {"runs": 3}, "tell": "needs"})["plan"]
    assert (plan["runs"], plan["next_at"], plan["ends"]["runs"], plan["tell"]) == (
        1,
        "2027-01-04T12:20:00Z",
        3,
        "needs",
    )
    plan = hub.patch(tid, plan={"when": {**EVERY, "seconds": 300}})["plan"]
    assert (plan["runs"], plan["next_at"]) == (0, "2027-01-04T12:18:00Z")  # another: a new grid from now


def test_an_end_that_is_over_is_refused_and_a_later_one_goes_on(hub: Hub) -> None:
    tid = hub.timer(hub.agent(), ends={"runs": 2})
    hub.at(10), hub.over(tid), hub.at(20)
    assert hub.get(tid).plan.next_at is None  # type: ignore[union-attr]
    assert "end at once" in hub.patch(tid, 400, plan={"when": EVERY, "ends": {"runs": 1}})["detail"]
    assert hub.patch(tid, plan={"when": EVERY, "ends": {"runs": 2}, "tell": "needs"})["plan"]["next_at"] is None
    assert hub.patch(tid, plan={"when": EVERY, "ends": {"runs": 9}})["plan"]["next_at"] == "2027-01-04T12:30:00Z"


def test_an_ended_one_sent_a_plan_starts_anew_and_its_numbers_go_on(hub: Hub) -> None:
    tid = hub.timer(hub.agent(), ends={"runs": 1})
    hub.at(10), hub.over(tid)
    assert "has ended" in hub.patch(tid, 409, enabled=True)["detail"] and "has ended" in hub.press(tid, 409)["detail"]
    plan = hub.patch(tid, plan={"when": EVERY, "ends": {"runs": 1}})["plan"]
    assert (plan["runs"], plan["ended"], plan["next_at"]) == (0, None, "2027-01-04T12:20:00Z")
    hub.at(20)
    assert hub.run(tid).number == 2


def test_another_when_drops_the_old_plans_run_that_still_waits(hub: Hub) -> None:
    agent = hub.agent()
    tid = hub.timer(agent, when={"kind": "once", "at": "2027-01-04T13:10:00"})
    hub.says(agent, state=AgentState.BUSY)
    hub.at(10)
    hub.patch(tid, plan={"when": {"kind": "once", "at": "2027-01-04T18:00:00"}})
    hub.says(agent)
    hub.at(11)
    assert hub.runs(tid) == [(None, "ended", "skipped", "ended", 1)] and hub.held() == []


def test_a_plan_is_for_timers_and_events_for_the_others(hub: Hub) -> None:
    agent = hub.agent()
    outside, _ = hub.make(name="outside", action={"kind": "deliver", "to": agent})
    assert "events from outside" in hub.patch(outside, 409, plan={"when": EVERY})["detail"]
    hub.press(outside, 409)
    tid = hub.timer(agent)
    for body in ({"dedupe": {"days": 1}}, {"filter": [{"field": "a", "op": "equals", "value": "b"}]},
                 {"action": {"kind": "notify"}}, {"action": {"kind": "start", "message": "go"}}):  # fmt: skip
        hub.patch(tid, 409, **body)
    assert hub.patch(tid, 400, instruction="")["detail"].startswith("a timer needs its text")
    assert hub.patch(tid, rate_per_hour=5)["rate_per_hour"] is None


@pytest.mark.parametrize(
    ("body", "owners"),
    [
        ({"instruction": "Look at the release"}, True),
        ({"plan": {"when": DAILY}}, True),
        ({"plan": {"when": EVERY, "ends": {"runs": 9}}}, True),
        ({"action": {"kind": "deliver", "to": "other1"}}, True),
        ({"plan": {"when": EVERY, "ends": {"runs": 50}, "tell": "needs"}}, False),
        ({"instruction": "Look at the CI"}, False),
        ({"name": "renamed"}, False),
        ({"enabled": False}, False),
    ],
)
def test_an_agents_timer_the_owner_changes_is_the_owners(hub: Hub, body: dict[str, Any], owners: bool) -> None:
    agent = hub.agent()
    tid = hub.own_timer(agent, runs=50)
    told = hub.patch(tid, **body)
    assert told["origin"] == {"kind": "owner" if owners else "agent", "session_id": agent, "concierge": False}
    assert told["approval"]["state"] == ("approved" if owners else "not_needed")
    with hub.store.db.connect() as conn:
        kept = conn.execute("SELECT approval FROM triggers WHERE id = ?", (tid,)).fetchone()["approval"]
        whose = conn.execute("SELECT whose FROM trigger_plans").fetchone()["whose"]
    assert (kept, whose) == (("approved", "owner") if owners else ("pending", "agent"))


def test_run_now_does_not_make_it_the_owners_nor_move_its_plan(hub: Hub) -> None:
    tid = hub.own_timer(hub.agent(), runs=1)
    run = hub.press(tid)
    assert (run["by"], run["state"]) == ("now", "waiting")
    assert "waits or goes" in hub.press(tid, 409)["detail"]
    hub.at(3)
    assert "] Run 1, asked for now. Your own timer" in hub.held()[0].text and "last run" not in hub.held()[0].text
    hub.over(tid)
    timer = hub.get(tid)
    assert timer.origin.kind == "agent" and timer.plan.runs == 0 and timer.plan.next_at == NOON + TEN  # type: ignore[union-attr]
    hub.at(10)
    assert "This is the last run (1 of 1)." in hub.held()[0].text


# --- paused -----------------------------------------------------------------------------------------------


def test_paused_nothing_runs_and_what_was_missed_is_not_run_on_resume(hub: Hub) -> None:
    agent = hub.agent()
    tid = hub.timer(agent)
    hub.says(agent, state=AgentState.BUSY)
    hub.at(10)
    paused = hub.patch(tid, enabled=False)
    assert (paused["paused_by"], paused["plan"]["next_at"], paused["run"]) == (PausedBy.OWNER, None, None)
    assert "is paused" in hub.press(tid, 409)["detail"]
    hub.says(agent)
    hub.at(40)
    assert hub.runs(tid) == [(None, "ended", "skipped", "paused", 1)]
    hub.clock = NOON + timedelta(minutes=42)
    on = hub.patch(tid, enabled=True)
    assert (on["paused_by"], on["plan"]["next_at"]) == (None, "2027-01-04T12:50:00Z")
    hub.at(43)
    assert len(hub.runs(tid)) == 1 and hub.held() == []


def test_switched_on_when_it_is_on_changes_nothing(hub: Hub) -> None:
    tid = hub.timer(hub.agent())
    hub.clock = NOON + timedelta(minutes=10, seconds=1)  # due, not acted on yet
    assert hub.patch(tid, enabled=True)["plan"]["next_at"] == "2027-01-04T12:10:00Z"


def test_a_single_time_that_passed_while_paused_asks_for_a_new_one(hub: Hub) -> None:
    tid = hub.timer(hub.agent(), when={"kind": "once", "at": "2027-01-04T13:10:00"})
    hub.patch(tid, enabled=False)
    hub.at(30)
    assert "passed while it was paused" in hub.patch(tid, 409, enabled=True)["detail"]
    assert not hub.get(tid).enabled
    new = {"when": {"kind": "once", "at": "2027-01-04T18:00:00"}}
    assert hub.patch(tid, enabled=True, plan=new)["plan"]["next_at"] == "2027-01-04T17:00:00Z"


def test_made_paused_it_waits_for_its_switch(hub: Hub) -> None:
    body = {"name": "later", "instruction": "look", "enabled": False, "plan": {"when": EVERY},
            "action": {"kind": "deliver", "to": hub.agent()}}  # fmt: skip
    tid = hub.client.post("/v1/triggers", headers=hub.auth, json=body).json()["trigger"]["id"]
    hub.at(10)
    assert hub.get(tid).paused_by is PausedBy.OWNER and hub.runs(tid) == []


# --- what a newer daemon keeps ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "more",
    [{"quiet": True}, {"when": {"kind": "every", "seconds": 600, "jitter": 5}},
     {"ends": {"when_done": False, "runs": None, "on": None, "merged": True}}],
)  # fmt: skip
def test_a_key_not_known_here_makes_the_plan_unreadable_not_half_read(hub: Hub, more: dict[str, Any]) -> None:
    tid = hub.timer(hub.agent())
    with hub.store.db.connect() as conn:
        spec = json.loads(conn.execute("SELECT spec FROM trigger_plans").fetchone()["spec"])
        conn.execute("UPDATE trigger_plans SET spec = ?", (json.dumps({**spec, **more}),))
    hub.at(10)
    told = hub.get(tid)
    assert told.plan.when is None and not told.enabled and hub.runs(tid) == []  # type: ignore[union-attr]
    assert "newer muxtower" in hub.patch(tid, 409, enabled=True)["detail"]
    given = hub.patch(tid, plan={"when": EVERY})  # a new plan makes it this daemon's again
    assert given["enabled"] and given["plan"]["next_at"] == "2027-01-04T12:20:00Z"


def test_a_column_a_later_version_adds_is_left_alone(hub: Hub) -> None:
    tid = hub.timer(hub.agent())
    with hub.store.db.connect() as conn:
        conn.execute("ALTER TABLE trigger_plans ADD COLUMN fresh TEXT")
        conn.execute("UPDATE trigger_plans SET fresh = 'first'")
    hub.at(10), hub.over(tid), hub.patch(tid, plan={"when": DAILY})
    hub.store.plans.end(tid, datetime(2027, 1, 5, tzinfo=UTC), EndReason.DONE)
    with hub.store.db.connect() as conn:
        assert conn.execute("SELECT fresh FROM trigger_plans").fetchone()["fresh"] == "first"


def test_every_kept_form_is_read_back(hub: Hub) -> None:
    agent = hub.agent()
    whens = [EVERY, DAILY, {**DAILY, "days": ["fri", "mon"]}, {"kind": "once", "at": "2027-06-01T10:00:00Z"},
             {"kind": "once", "at": "2027-06-01T10:00:00.25"}]  # fmt: skip
    for n, when in enumerate(whens):
        tid = hub.timer(agent, f"t{n}", when=when, ends={"on": "2027-12-01", "runs": 3, "when_done": True})
        assert hub.get(tid).plan.when is not None  # type: ignore[union-attr]
    assert hub.get(hub.own_timer(agent, when=Every(seconds=30))).plan.when == Every(seconds=30)  # type: ignore[union-attr]
