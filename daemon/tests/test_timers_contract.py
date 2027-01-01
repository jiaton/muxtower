"""What the API says of timers before their engine: the plan's shapes, which session a trigger is aimed at, what
needs the owner, and a newer node on an older hub. Made-up data only."""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from muxtower.errors import Invalid, NotSent
from muxtower.nodes import protocol
from muxtower.nodes.protocol import TIMERS_SINCE
from muxtower.nodes.store import Joined
from muxtower.teams.service import Member, TeamService
from muxtower.triggers import routes
from muxtower.triggers.models import DeliverAction, Origin, TriggerSpec
from muxtower.triggers.plans import Daily, Day, NewPlan, RunBy, RunState, TriggerRun
from tests.fakes import FakeTmux
from tests.test_triggers_pipeline import Rig


@pytest.fixture
def rig(app: FastAPI, tmux: FakeTmux) -> Rig:
    return Rig(app, tmux)


def aims(rig: Rig) -> dict[str, tuple[str | None, str | None]]:
    listed = rig.client.get("/v1/triggers", headers=rig.auth).json()
    return {t["name"]: (t["session_id"], t["no_session"]) for t in listed}


def test_a_trigger_says_which_session_it_is_aimed_at_and_follows_the_role(rig: Rig, tmp_path: Path) -> None:
    first, second = rig.session("first", tmp_path, "buyer"), rig.session("second", tmp_path, "keeper")
    rig.make(name="by-role", action={"kind": "deliver", "to": "Buyer@acme/Deals"})
    rig.make(name="by-id", action={"kind": "deliver", "to": second.id})
    rig.make(name="push", action={"kind": "notify"})
    rig.make(name="starts", action={"kind": "start", "message": "look"})
    assert aims(rig) == {
        "by-role": (first.id, None), "by-id": (second.id, None), "push": (None, None), "starts": (None, None)
    }  # fmt: skip

    teams = rig.app.state.teams
    teams.set_role(second.id, "buyer", None)
    assert aims(rig)["by-role"] == (None, "several")
    teams.set_role(first.id, "keeper", None)
    assert aims(rig)["by-role"] == (second.id, None)  # the role moved, and it follows
    teams.set_role(second.id, None, None)
    assert aims(rig)["by-role"] == (None, "nobody")


def test_a_target_that_is_archived_or_gone_is_said_so(rig: Rig, tmp_path: Path) -> None:
    session = rig.session("first", tmp_path)
    tid, _ = rig.make(name="by-id", action={"kind": "deliver", "to": session.id})
    rig.make(name="on-a-node", action={"kind": "deliver", "to": "build-box~abc"})
    rig.make(name="bare-role", action={"kind": "deliver", "to": "release manager"})
    rig.client.delete(f"/v1/sessions/{session.id}", headers=rig.auth)
    assert aims(rig) == {
        "by-id": (None, "archived"), "on-a-node": (None, "gone"), "bare-role": (None, "nobody")
    }  # fmt: skip
    one = rig.client.get(f"/v1/triggers/{tid}", headers=rig.auth).json()
    assert one["no_session"] == "archived"


def test_a_session_muxtower_knew_is_gone_and_no_role_nobody_holds(
    rig: Rig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = rig.session("first", tmp_path, "buyer")
    rig.make(name="by-id", action={"kind": "deliver", "to": session.id})
    directory = rig.app.state.directory
    monkeypatch.setattr(directory, "list", lambda: [])
    monkeypatch.setattr(directory, "find", lambda sid: None)
    assert aims(rig) == {"by-id": (None, "gone")}


def test_the_members_are_read_once_for_many_triggers(rig: Rig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rig.session("first", tmp_path, "buyer")
    for n in range(5):
        rig.make(name=f"t{n}", action={"kind": "deliver", "to": "buyer@acme/deals"})
    read, members = [], TeamService.members

    def counted(self: TeamService) -> list[Member]:
        read.append(1)
        return members(self)

    monkeypatch.setattr(TeamService, "members", counted)
    assert len(aims(rig)) == 5 and len(read) == 1


def test_listing_sessions_never_works_out_a_target(rig: Rig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = rig.session("first", tmp_path, "buyer")
    spec = TriggerSpec(name="asks", instruction="look", action=DeliverAction(to="buyer@acme/deals"))
    rig.app.state.triggers.create(spec, Origin(kind="agent", session_id=session.id))
    monkeypatch.setattr(rig.app.state.team_tasks, "receiver", lambda *a: pytest.fail("worked out while listing"))
    listed = rig.client.get("/v1/sessions", headers=rig.auth).json()
    assert [a["name"] for s in listed for a in s["trigger_approvals"]] == ["asks"]


def test_a_trigger_that_waits_for_approval_needs_the_owner(rig: Rig, tmp_path: Path) -> None:
    session = rig.session("first", tmp_path)
    spec = TriggerSpec(name="asks", instruction="look", action=DeliverAction(to=session.id))
    made, _ = rig.app.state.triggers.create(spec, Origin(kind="agent", session_id=session.id))
    url = f"/v1/triggers/{made.id}"
    assert rig.client.get(url, headers=rig.auth).json()["needs_owner"] == "approval"
    assert rig.client.post(f"{url}/reject", headers=rig.auth).json()["needs_owner"] is None


def test_a_node_reads_its_own_session_by_its_own_id(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    rig.make(name="push", action={"kind": "notify"})
    state = rig.app.state
    run = TriggerRun(id=1, trigger_id="t", name="push", by=RunBy.PLAN, planned_at=datetime(2027, 1, 4, tzinfo=UTC),
                     state=RunState.GOING, session_id="build-box~abc")  # fmt: skip
    sessions = {"session_id": "build-box~abc", "run": run, "last_run": run.model_copy(update={"session_id": None})}
    found = state.triggers.all()[0].model_copy(update=sessions)
    monkeypatch.setattr(routes, "aimed", lambda triggers, tasks: [found])

    def asked(node: str) -> Any:
        told = routes.answer(
            state.triggers, state.trigger_service, state.audit, {"op": "list"}, node, state.teams, state.team_tasks
        )[0]
        return told["session_id"], told["run"]["session_id"], told["last_run"]["session_id"]

    assert asked("build-box") == ("abc", "abc", None)
    assert asked("other-box") == ("build-box~abc", "build-box~abc", None)

    pages: list[tuple[str, int, int | None]] = []

    def runs_in(session_id: str, limit: int, before: int | None) -> list[TriggerRun]:
        pages.append((session_id, limit, before))
        return [run]

    monkeypatch.setattr(state.trigger_service, "runs_in", runs_in)
    asks = {"op": "runs", "session": "abc", "limit": 9, "before": 4}
    told = routes.answer(state.triggers, state.trigger_service, state.audit, asks, "build-box")
    assert [r["session_id"] for r in told] == ["abc"] and pages == [("build-box~abc", 9, 4)]


# --- the plan's shapes ------------------------------------------------------------------------------------


def test_the_days_are_told_in_order_and_all_seven_are_every_day() -> None:
    def days(*given: str) -> list[Day]:
        return Daily.model_validate({"kind": "daily", "time": "09:00", "days": given}).days

    assert days("fri", "mon", "fri") == [Day.MON, Day.FRI]
    assert days(*Day) == [] == days()


@pytest.mark.parametrize(
    "bad",
    [
        {"when": {"kind": "daily", "time": "24:00"}},
        {"when": {"kind": "daily", "time": "9:00"}},
        {"when": {"kind": "every", "seconds": 0}},
        {"when": {"kind": "every", "seconds": 600}, "ends": {"runs": 0}},
        {"when": {"kind": "cron"}},
    ],
)
def test_a_plan_that_makes_no_sense_is_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        NewPlan.model_validate(bad)


@pytest.mark.parametrize("zone", ["Etc/Unknown", "Nowhere/Town", "../etc", "x" * 5000, " ", "", None])
def test_a_browsers_zone_the_hub_does_not_know_counts_as_none(zone: str | None) -> None:
    given = NewPlan.model_validate({"when": {"kind": "every", "seconds": 600}, "browser_zone": zone})
    assert given.browser_zone is None
    known = NewPlan.model_validate({"when": {"kind": "every", "seconds": 600}, "browser_zone": " Europe/Berlin "})
    assert known.browser_zone == "Europe/Berlin"


# --- until the engine is here -----------------------------------------------------------------------------


def test_a_plan_is_refused_whole_until_there_are_timers(rig: Rig) -> None:
    timers = rig.client.get("/v1/triggers/timers", headers=rig.auth).json()
    assert timers == {"available": False, "zone": None}
    plan = {"when": {"kind": "every", "seconds": 600}}
    body = {"name": "check-ci", "instruction": "look", "action": {"kind": "deliver", "to": "buyer@acme/deals"}}
    refused = rig.client.post("/v1/triggers", headers=rig.auth, json={**body, "plan": plan})
    assert refused.status_code == 400 and "no timers yet" in refused.json()["detail"]
    assert rig.client.get("/v1/triggers", headers=rig.auth).json() == []
    tid, _ = rig.make(**body)
    assert rig.client.patch(f"/v1/triggers/{tid}", headers=rig.auth, json={"plan": plan}).status_code == 400
    assert rig.client.get(f"/v1/triggers/{tid}/runs", headers=rig.auth).json() == []
    assert rig.client.get("/v1/triggers/runs?session_id=builder1", headers=rig.auth).json() == []
    with rig.app.state.triggers.db.connect() as conn:  # the body's `plan` is no part of the kept spec
        assert "plan" not in json.loads(conn.execute("SELECT spec FROM triggers").fetchone()["spec"])
    assert rig.client.post(f"/v1/triggers/{tid}/run", headers=rig.auth).status_code == 409


# --- a newer node on an older hub -------------------------------------------------------------------------


@pytest.fixture
def node(make_app: Callable[..., FastAPI], tmp_path: Path) -> FastAPI:
    app = make_app(state_dir=tmp_path / "node")
    hub = app.state.hub
    hub.store.save(Joined(url="https://hub.example", name="build-box", token="t"))
    hub.connected, hub._loop, hub.hub_protocol = True, object(), protocol.PROTOCOL
    return app


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        *(("create_trigger", {"name": "check-ci", "instruction": "look", field: 10}) for field in protocol.TIMER_ARGS),
        *(("change_trigger", {"name": "check-ci", "action": action}) for action in protocol.TIMER_ACTIONS),
    ],
)
def test_a_node_refuses_a_timer_its_hub_would_take_for_another_trigger(
    node: FastAPI, tool: str, arguments: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    hub, sent = node.state.hub, []

    def call(method: str, params: dict[str, Any], timeout: float) -> Any:
        sent.append(params)
        raise Invalid("sent")

    hub._session = SimpleNamespace(hub_protocol=TIMERS_SINCE - 1, asks=SimpleNamespace(call=call))
    with pytest.raises(NotSent, match="the hub must be updated for timers"):
        hub.team_tool(tool, arguments, "worker")
    assert sent == []
    with pytest.raises(Invalid, match="sent"):  # what it knew before still goes, and a hub with timers gets them
        hub.team_tool("create_trigger", {"name": "check-ci", "instruction": "look", "at": None}, "worker")
    hub._session.hub_protocol = TIMERS_SINCE
    with pytest.raises(Invalid, match="sent"):
        hub.team_tool(tool, arguments, "worker")


def test_a_node_of_an_older_hub_says_there_are_no_timers(node: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    def older(method: str, params: dict[str, Any], timeout: float) -> Any:
        raise Invalid(f"unknown triggers request {params['op']}")

    monkeypatch.setattr(node.state.hub, "ask", older)
    _, token = node.state.tokens.create("phone")
    answer = TestClient(node).get("/v1/triggers/timers", headers={"Authorization": f"Bearer {token}"})
    assert answer.json() == {"available": False, "zone": None}
    runs = TestClient(node).get("/v1/triggers/runs?session_id=abc", headers={"Authorization": f"Bearer {token}"})
    assert (runs.status_code, runs.json()) == (200, [])
