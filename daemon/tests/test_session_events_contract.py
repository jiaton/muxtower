"""What the API says of triggers set off by what sessions do: the shapes, what is refused, and the tables.
Made-up data only."""

import json
from pathlib import Path
from typing import Any, get_args

import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from muxtower.triggers.models import NeedsOwner, Trigger
from muxtower.triggers.plans import EndReason, NewPlan, PausedBy, RunBy, RunReason, TriggerRun
from muxtower.triggers.session_events import SessionEvents, Slowed, Told
from muxtower.triggers.tools import ENDED, PAUSED
from tests.fakes import FakeTmux
from tests.session_triggers import events, made, row_of
from tests.test_triggers_pipeline import Rig
from tests.timers import Hub

EVERY = {"when": {"kind": "every", "seconds": 600}}
REASONS = {
    "previous", "busy", "prompt", "draft", "limit", "offline", "hub_off", "paused", "ended", "no_session", "not_quiet",
    "sessions",
}  # fmt: skip
EVENTS = {"events": {"sessions": ["a"], "on": ["finished"]}}


@pytest.fixture
def rig(app: FastAPI, tmux: FakeTmux) -> Rig:
    return Rig(app, tmux)


def asked(rig: Rig, plan: dict[str, Any], name: str = "tell-me") -> tuple[int, str]:
    body = {"name": name, "instruction": "look", "action": {"kind": "notify"}, "plan": plan}
    answer = rig.client.post("/v1/triggers", headers=rig.auth, json=body)
    return answer.status_code, str(answer.json().get("detail"))


@pytest.mark.parametrize(
    "bad",
    [
        {"on": ["finished"]},
        {"sessions": ["a"], "project": "acme/shop", "on": ["finished"]},
        {"project": "", "on": ["finished"]},
        {"sessions": ["a"], "on": []},
        {"sessions": ["a"]},
        {"sessions": ["a"], "on": ["ended"]},
        {"sessions": [f"s{n}" for n in range(51)], "on": ["finished"]},
    ],
)
def test_events_that_name_nobody_both_or_nothing_are_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        SessionEvents.model_validate(bad)


def test_each_session_and_each_event_counts_once() -> None:
    given = SessionEvents.model_validate({"sessions": ["b", "a", "b"], "on": ["failed", "finished", "failed"]})
    assert given.sessions == ["b", "a"] and [str(e) for e in given.on] == ["finished", "failed"]
    assert SessionEvents.model_validate({"project": "acme/shop", "on": ["finished"]}).sessions == []


@pytest.mark.parametrize("plan", [{}, {**EVERY, **EVENTS}])
def test_a_plan_goes_by_the_clock_or_by_events(rig: Rig, plan: dict[str, Any]) -> None:
    status, why = asked(rig, plan)
    assert status == 400 and "one of `when` and `events`" in why
    assert asked(rig, EVERY)[0] == 201
    made = rig.app.state.triggers.by_name("tell-me")
    answer = rig.client.patch(f"/v1/triggers/{made.id}", headers=rig.auth, json={"plan": plan})
    assert answer.status_code == 400 and rig.app.state.triggers.get(made.id) == made


def test_a_hub_where_they_are_switched_off_makes_none(rig: Rig) -> None:
    rig.service.planner.events_too = False
    level = rig.client.get("/v1/triggers/timers", headers=rig.auth).json()["level"]
    status, why = asked(rig, EVENTS)
    assert (level, status) == (2, 409) and "what sessions do" in why
    assert rig.client.get("/v1/triggers", headers=rig.auth).json() == []
    assert asked(rig, EVERY)[0] == 201
    made = rig.app.state.triggers.by_name("tell-me")
    answer = rig.client.patch(f"/v1/triggers/{made.id}", headers=rig.auth, json={"plan": EVENTS})
    assert answer.status_code == 409 and rig.app.state.triggers.get(made.id) == made
    check = {"action": {"kind": "notify"}, "events": EVENTS["events"]}
    assert rig.client.post("/v1/triggers/check", headers=rig.auth, json=check).status_code == 409


def test_a_timer_has_nothing_to_hold_back(rig: Rig) -> None:
    """Kept, the word would cost a daemon from before the timer's whole plan."""
    status, why = asked(rig, {**EVERY, "hold_back": False})
    assert status == 400 and "`hold_back`" in why
    assert asked(rig, {**EVERY, "hold_back": True})[0] == 201
    assert NewPlan.model_validate(EVERY).hold_back is None


def test_a_timer_tells_none_of_it(rig: Rig) -> None:
    assert asked(rig, EVERY)[0] == 201
    told = rig.client.get("/v1/triggers", headers=rig.auth).json()[0]
    assert (told["plan"]["events"], told["plan"]["hold_back"]) == (None, True)
    assert (told["watched"], told["round_with"], told["runs_24h"], told["slowed"]) == (None, [], None, None)


def test_the_new_routes_answer_for_a_timer_as_the_contract_says(rig: Rig) -> None:
    assert asked(rig, EVERY)[0] == 201
    made = rig.app.state.triggers.by_name("tell-me")
    url = f"/v1/triggers/{made.id}"
    assert rig.client.get(f"{url}/watched", headers=rig.auth).json() == []
    assert rig.client.get("/v1/triggers/nope/watched", headers=rig.auth).status_code == 404
    assert rig.client.post("/v1/triggers/nope/full-pace", headers=rig.auth).status_code == 404
    same = rig.client.post(f"{url}/full-pace", headers=rig.auth)
    assert same.status_code == 200 and rig.app.state.triggers.get(made.id) == made
    rig.client.patch(url, headers=rig.auth, json={"enabled": False})
    assert rig.client.post(f"{url}/full-pace", headers=rig.auth).status_code == 409


@pytest.mark.parametrize(
    ("method", "path"),
    [("get", "/v1/triggers/x/watched"), ("post", "/v1/triggers/check"), ("post", "/v1/triggers/x/full-pace")],
)
def test_the_new_routes_are_a_devices_alone(rig: Rig, method: str, path: str) -> None:
    assert rig.client.request(method, path).status_code == 401


def test_every_reason_has_its_words_for_an_agent() -> None:
    """One without would cost the agent its whole list of triggers."""
    assert ENDED.keys() == set(EndReason) and PAUSED.keys() == set(PausedBy)


def test_the_new_words() -> None:
    assert {"rounds", "away"} <= set(get_args(NeedsOwner)) and {"rounds", "away"} <= set(PausedBy)
    assert RunBy("event")
    with pytest.raises(ValidationError):
        Slowed.model_validate({"gap": 60, "runs": 50})
    assert Trigger.model_fields["slowed"].default is None


def test_a_page_from_before_finds_every_reason_it_looks_up() -> None:
    """It takes these two out of a fixed table, and one it does not know breaks the whole page: a new one may not come
    here, whatever its use. What is new is said in a field of its own (`TriggerRun.stopped`)."""
    assert {str(r) for r in EndReason} == {"once", "done", "runs", "date", "archived"}
    assert {str(r) for r in RunReason} == REASONS
    assert TriggerRun.model_fields["stopped"].default is None and TriggerRun.model_fields["round"].default is None


# --- what a page from before must not do -----------------------------------------------------------------


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Hub:
    return Hub(app, tmux, tmp_path)


def test_it_is_told_beside_the_clock(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer, on=("finished", "failed")))
    plan = hub.client.get(f"/v1/triggers/{tid}", headers=hub.auth).json()["plan"]
    assert (plan["when"], plan["next_at"], plan["hold_back"]) == (None, None, True)
    assert plan["events"] == {"sessions": [writer], "project": None, "on": ["finished", "failed"]}


def test_a_change_from_a_page_that_cannot_show_its_events_is_refused(hub: Hub) -> None:
    """Else a rename there would make a timer of it, by a time the form made up."""
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    was = row_of(hub, tid), hub.get(tid)
    told = hub.patch(tid, 409, name="new-name", plan=EVERY)
    assert told["detail"] == "Reload the page: it cannot show when this trigger goes off"
    assert (row_of(hub, tid), hub.get(tid)) == was
    assert hub.patch(tid, name="new-name")["name"] == "new-name"  # without a plan, as ever
    assert hub.patch(tid, plan={**EVERY, "events": None})["plan"]["events"] is None


def test_what_it_goes_by_must_have_been_shown_as_it_is_approved(hub: Hub) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer), whose="asked", by=writer, approved=False)
    url, body = f"/v1/triggers/{tid}/approve", {"content": hub.get(tid).content}
    refused = hub.client.post(url, headers=hub.auth, json=body)
    assert refused.status_code == 409
    assert refused.json()["detail"] == "Reload the page to see when this trigger goes off"
    assert hub.get(tid).approval.state == "pending"
    yes = hub.client.post(url, headers=hub.auth, json={**body, "events_shown": True})
    assert yes.status_code == 200 and hub.get(tid).approval.state == "approved"


@pytest.mark.parametrize(("what", "fits"), [("finished", True), ("ended", True), (None, True), ("archived", False)])
def test_a_session_that_ended_is_told_as_that(what: str | None, fits: bool) -> None:
    """Told, never asked for: `SessionEvents.on` refuses it (above)."""
    said = {"count": 1, "what": what, "first": [{"session_id": "s", "name": "writer"}]}
    if fits:
        assert Told.model_validate(said).what == what
    else:
        with pytest.raises(ValidationError):
            Told.model_validate(said)


def test_the_tables_are_there_and_one_event_is_one_row(rig: Rig, tmp_path: Path) -> None:
    with rig.app.state.triggers.db.connect() as conn:
        add = (
            "INSERT OR IGNORE INTO trigger_events (trigger_id, session_id, what, at, name, line, chain)"
            " VALUES ('t', 's', 'finished', ?, 'writer', 'x', ?)"
        )
        for at in ("1", "1", "2"):
            conn.execute(add, (at, json.dumps([])))
        rows = [tuple(r) for r in conn.execute("SELECT at, round, run_id, times FROM trigger_events ORDER BY id")]
        assert rows == [("1", 0, None, 1), ("2", 0, None, 1)]
        for table in ("trigger_marks", "session_causes", "trigger_nets"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0  # noqa: S608 - fixed names
        for table, column in (("team_tasks", "chain"), ("trigger_runs", "round"), ("trigger_nets", "names")):
            assert column in [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]
