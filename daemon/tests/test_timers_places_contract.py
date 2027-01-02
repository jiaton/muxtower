"""What the API says of step 2's timers (a fresh start first, a new session each time, only a push, the concierge's for
others) before they are built, and what peers from before them are spared. Made-up data only."""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.errors import HubOutdated, Invalid, NotSent, Unavailable
from muxtower.nodes import protocol
from muxtower.nodes.protocol import EVENTS_SINCE, PLACES_SINCE, TIMERS_SINCE
from muxtower.nodes.store import Joined
from muxtower.notify.models import MAX_PUSHED
from muxtower.triggers import routes
from muxtower.triggers.models import (
    DeliverAction,
    Origin,
    StartAction,
    Trigger,
    TriggerPatch,
    TriggerSpec,
)
from muxtower.triggers.planning import _mode_kept
from muxtower.triggers.plans import Fresh, NewPlan, PausedBy, RunBy, RunFresh, RunReason, RunState, Timers, TriggerRun
from muxtower.triggers.store import NO_MESSAGE, _content_of
from muxtower.triggers.tools import CreateArgs
from tests.fakes import FakeTmux
from tests.test_triggers_pipeline import Rig

EVERY = {"when": {"kind": "every", "seconds": 600}}


@pytest.fixture
def rig(app: FastAPI, tmux: FakeTmux) -> Rig:
    return Rig(app, tmux)


@pytest.fixture
def joined(make_app: Callable[..., FastAPI], tmp_path: Path) -> FastAPI:
    app = make_app(state_dir=tmp_path / "node")
    hub = app.state.hub
    hub.store.save(Joined(url="https://hub.example", name="build-box", token="t"))
    hub.connected, hub._loop, hub.hub_protocol = True, object(), protocol.PROTOCOL
    return app


def test_the_hub_says_which_timers_it_has(rig: Rig) -> None:
    told = rig.client.get("/v1/triggers/timers", headers=rig.auth).json()
    assert told["level"] == 3


def asked(rig: Rig, **more: Any) -> tuple[int, str]:
    body = {"name": "check", "instruction": "look", "action": {"kind": "notify"}, **more}
    answer = rig.client.post("/v1/triggers", headers=rig.auth, json=body)
    return answer.status_code, str(answer.json().get("detail"))


def test_a_plan_without_a_fresh_start_says_so(rig: Rig, tmp_path: Path) -> None:
    session = rig.session("first", tmp_path)
    deliver = {"kind": "deliver", "to": session.id}
    assert asked(rig, action=deliver, plan={**EVERY, "fresh": "off"})[0] == 201
    made = rig.client.get("/v1/triggers", headers=rig.auth).json()[0]
    assert made["plan"]["fresh"] == "off" and made["origin"]["concierge"] is False


def test_a_trigger_from_outside_takes_no_mode_of_its_own(rig: Rig) -> None:
    start = {"kind": "start", "message": "look"}
    status, why = asked(rig, action={**start, "permission_mode": "plan"})
    assert status == 409 and "triggers.start_mode" in why
    assert asked(rig, action=start)[0] == 201
    made = rig.client.get("/v1/triggers", headers=rig.auth).json()[0]
    change = {"action": {**start, "permission_mode": "plan"}}
    assert rig.client.patch(f"/v1/triggers/{made['id']}", headers=rig.auth, json=change).status_code == 409


def test_a_timer_has_one_text_and_a_trigger_from_outside_needs_its_message(rig: Rig, tmp_path: Path) -> None:
    start = {"kind": "start", "message": "look"}
    status, why = asked(rig, action=start, plan=EVERY)
    assert status == 400 and "text is its instruction" in why
    status, why = asked(rig, action={"kind": "start"})
    assert status == 422 and "needs its new session's `message`" in why
    assert rig.client.get("/v1/triggers", headers=rig.auth).json() == []

    asked(rig, action=start)
    outside = rig.client.get("/v1/triggers", headers=rig.auth).json()[0]
    assert outside["action"]["message"] == "look"
    change = {"action": {"kind": "start"}}
    answer = rig.client.patch(f"/v1/triggers/{outside['id']}", headers=rig.auth, json=change)
    assert answer.status_code == 400 and "needs its new session's `message`" in answer.json()["detail"]
    deliver = {"kind": "deliver", "to": rig.session("first", tmp_path).id}
    assert asked(rig, name="timer", action=deliver, plan=EVERY)[0] == 201
    timer = rig.app.state.triggers.by_name("timer")
    answer = rig.client.patch(f"/v1/triggers/{timer.id}", headers=rig.auth, json={"action": start})
    assert answer.status_code == 400 and "text is its instruction" in answer.json()["detail"]


def test_a_start_without_a_message_is_kept_as_a_daemon_from_before_can_read_it(rig: Rig) -> None:
    """It needs one of a character or more in every start action: one without would cost it its whole list."""
    store = rig.app.state.triggers
    spec = TriggerSpec(name="nightly", instruction="look", action=StartAction(permission_mode="plan"))
    made, _ = store.create(spec, approved_by="phone")
    with store.db.connect() as conn:
        kept = json.loads(conn.execute("SELECT spec FROM triggers").fetchone()["spec"])["action"]
    assert kept["message"] == NO_MESSAGE and 1 <= len(NO_MESSAGE) <= 4000
    assert store.get(made.id).action == spec.action and store.get(made.id).approval.state == "approved"
    assert store.update(made.id, TriggerPatch(instruction="look again")).action.message is None
    with store.db.connect() as conn:
        assert json.loads(conn.execute("SELECT spec FROM triggers").fetchone()["spec"])["action"] == kept


def test_a_push_says_as_much_of_its_text_as_the_contract_says(rig: Rig) -> None:
    told: list[str] = []
    rig.app.state.push._to_all = lambda kind, title, body, **_: told.append(body)
    rig.app.state.push.notify_trigger("nightly", "x" * 4000)
    assert [len(t) for t in told] == [MAX_PUSHED]
    assert f"cut after {MAX_PUSHED} characters" in str(TriggerSpec.model_fields["instruction"].description)


def test_a_mode_counts_for_an_approval_only_where_there_is_one() -> None:
    def content(mode: str | None) -> str:
        return _content_of(TriggerSpec(name="check", action=StartAction(message="look", permission_mode=mode)))

    assert len({content(None), content("plan"), content("auto")}) == 3


def test_a_plan_that_leaves_the_fresh_start_out_says_nothing_of_it() -> None:
    assert NewPlan.model_validate(EVERY).fresh is None
    assert NewPlan.model_validate({**EVERY, "fresh": "quiet"}).fresh is Fresh.QUIET


def test_a_change_that_names_no_mode_keeps_the_one_it_has() -> None:
    """An app page from before sends the whole action, and does not know the field."""
    was = StartAction(message="look", runtime="claude", permission_mode="plan")
    new = StartAction(message="look again", runtime="claude")
    assert _mode_kept(was, new) == new.model_copy(update={"permission_mode": "plan"})
    named = new.model_copy(update={"permission_mode": "auto"})
    assert _mode_kept(was, named) == named
    other = new.model_copy(update={"runtime": "codex"})
    assert _mode_kept(was, other) == other  # its own, of that day
    assert _mode_kept(DeliverAction(to="abc"), new) == new


def test_what_a_node_refuses_for_an_older_hub_is_none_where_it_is_not_given() -> None:
    """Any other default, and an older hub would get no plain timer from a node either."""
    fields = CreateArgs.model_fields
    new = protocol.PLACE_ARGS | protocol.TIMER_ARGS | protocol.EVENT_ARGS
    assert new <= fields.keys() and {fields[name].default for name in new} == {None}


# --- peers from before ------------------------------------------------------------------------------------


def test_an_older_node_is_told_no_word_it_cannot_read(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """One would cost it the whole list."""
    rig.make(name="push", action={"kind": "notify"})
    state = rig.app.state
    run = TriggerRun(id=1, trigger_id="t", name="push", by=RunBy.PLAN, planned_at=datetime(2027, 1, 4, tzinfo=UTC),
                     state=RunState.WAITING, session_id="build-box~abc", reason=RunReason.NOT_QUIET,
                     fresh=RunFresh.FAILED)  # fmt: skip
    found = state.triggers.all()[0].model_copy(update={
        "run": run, "last_run": run.model_copy(update={"reason": RunReason.SESSIONS}), "paused_by": PausedBy.MODE,
        "needs_owner": "mode", "action": StartAction(permission_mode="plan"),
        "origin": Origin(kind="agent", session_id="build-box~abc", concierge=True),
    })  # fmt: skip
    monkeypatch.setattr(routes, "aimed", lambda triggers, *_: [found])
    monkeypatch.setattr(
        state.trigger_service, "runs_in", lambda *a: [run, run.model_copy(update={"reason": RunReason.BUSY})]
    )

    def told(op: str, version: int) -> Any:
        return routes.answer(state.triggers, state.trigger_service, state.audit, {"op": op, "session": "abc"},
                             "build-box", state.teams, state.team_tasks, version)  # fmt: skip

    old, new = told("list", TIMERS_SINCE)[0], told("list", PLACES_SINCE)[0]
    assert (old["run"]["reason"], old["last_run"]["reason"], old["paused_by"], old["needs_owner"]) == (None,) * 4
    assert (new["run"]["reason"], new["last_run"]["reason"]) == ("not_quiet", "sessions")
    assert (new["paused_by"], new["needs_owner"]) == ("mode", "mode")
    assert (old["action"]["message"], new["action"]["message"]) == (NO_MESSAGE, None)
    assert Trigger.model_validate(new) and old["run"]["session_id"] == new["run"]["session_id"] == "abc"
    assert [r["reason"] for r in told("runs", TIMERS_SINCE)] == [None, "busy"]
    assert [r["reason"] for r in told("runs", PLACES_SINCE)] == ["not_quiet", "busy"]


@pytest.mark.parametrize("field", sorted(protocol.PLACE_ARGS))
def test_a_node_refuses_what_its_hub_would_make_a_plain_timer_of(joined: FastAPI, field: str) -> None:
    hub, sent = joined.state.hub, []

    def call(method: str, params: dict[str, Any], timeout: float) -> Any:
        sent.append(params)
        raise Invalid("sent")

    hub._session = SimpleNamespace(hub_protocol=PLACES_SINCE - 1, asks=SimpleNamespace(call=call))
    given = {"name": "check-ci", "instruction": "look", "every": 10}
    with pytest.raises(NotSent, match=f"must be updated.*{field}.*nothing was made"):
        hub.team_tool("create_trigger", {**given, field: True}, "worker")
    assert sent == []
    with pytest.raises(Invalid, match="sent"):  # a plain timer still goes
        hub.team_tool("create_trigger", {**given, field: None}, "worker")
    hub._session.hub_protocol = PLACES_SINCE
    with pytest.raises(Invalid, match="sent"):
        hub.team_tool("create_trigger", {**given, field: True}, "worker")


def test_nor_does_one_without_session_events_get_a_trigger_by_them(joined: FastAPI) -> None:
    hub, sent = joined.state.hub, []

    def call(method: str, params: dict[str, Any], timeout: float) -> Any:
        sent.append(params)
        raise Invalid("sent")

    hub._session = SimpleNamespace(hub_protocol=EVENTS_SINCE - 1, asks=SimpleNamespace(call=call))
    given = {"name": "tell-me", "instruction": "look", "when_session": ["a"], "on": ["failed"], "only_push": True}
    with pytest.raises(NotSent, match="must be updated before a trigger can take on, when_session: nothing was made"):
        hub.team_tool("create_trigger", given, "worker")
    with pytest.raises(NotSent, match="can take when_session: nothing"):  # none at all is no less asked for
        hub.team_tool("create_trigger", {**given, "when_session": [], "on": None}, "worker")
    assert sent == []
    hub._session.hub_protocol = EVENTS_SINCE
    with pytest.raises(Invalid, match="sent"):
        hub.team_tool("create_trigger", given, "worker")


@pytest.mark.parametrize(
    ("speaks", "more", "told"),
    [
        (PLACES_SINCE - 1, {"only_push": True}, "the hub must be updated before a trigger can take only_push: nothing"),
        (TIMERS_SINCE - 1, {}, "the hub must be updated for timers: nothing was made or changed."),
        (1, {}, "this machine is a node of the hub https://hub.example, which runs an older muxtower"),
    ],
)  # fmt: skip
def test_an_agent_is_told_to_update_the_hub_and_not_that_it_is_away(
    joined: FastAPI, speaks: int, more: dict[str, Any], told: str
) -> None:
    """Trying again would change nothing. A link that is down is told as it was."""
    hub, create = joined.state.hub, joined.state.mcp.tools["create_trigger"]
    hub._session, hub.hub_protocol = SimpleNamespace(hub_protocol=speaks), speaks
    given = CreateArgs.model_validate({"name": "check-ci", "instruction": "look", "every": 60, **more})
    with pytest.raises(Unavailable) as refused:
        create.run(given)
    assert str(refused.value).startswith(told)
    assert "unreachable" not in str(refused.value) and "try again" not in str(refused.value)
    hub.connected, hub.started = False, float("-inf")
    with pytest.raises(Unavailable, match="^the hub keeps triggers and is unreachable now .*: try again later$"):
        create.run(given)


@pytest.mark.parametrize(
    ("tool", "given"),
    [
        ("approve", {"session_id": "a"}),
        ("start_session", {"model": "opus"}),
    ],
)
def test_what_else_an_older_hub_cannot_take_is_told_as_its_age(
    joined: FastAPI, tool: str, given: dict[str, Any]
) -> None:
    hub = joined.state.hub
    hub._session, hub.hub_launch_prefs, hub.hub_accounts = SimpleNamespace(hub_protocol=2), False, False
    with pytest.raises(HubOutdated):
        hub.team_tool(tool, given, "worker")


def test_an_older_hub_has_the_first_timers_alone() -> None:
    assert Timers.model_validate({"available": True, "zone": None}).level == 1
