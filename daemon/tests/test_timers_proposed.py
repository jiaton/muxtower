"""A timer an agent proposes for anywhere but its own session: a teammate, a new session each time, only a push. It asks
the owner with a card, and nothing runs before. Made-up data only."""

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from muxtower.errors import Conflict, Invalid, NotFound
from muxtower.triggers.models import DeliverAction, NotifyAction, StartAction
from muxtower.triggers.plans import EndReason, Ends, PausedBy, RunResult, RunState
from muxtower.triggers.routes import answer
from tests.fakes import FakeTmux
from tests.test_timers_tools import Own

PROJECT = "acme/web"


class Proposer(Own):
    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path) -> None:
        super().__init__(app, tmux, folder)
        self.mate = self.agent("writer", "writer")
        for sid in (self.sid, self.mate):
            app.state.teams.set_project(sid, PROJECT)
        self.cards: list[tuple[Any, ...]] = []
        app.state.push.notify_trigger_approval = lambda *a, **k: self.cards.append(a)
        self.engine.new.aside = lambda act: act()

    def shown(self, tid: str) -> dict[str, Any]:
        found: dict[str, Any] = self.client.get(f"/v1/triggers/{tid}", headers=self.auth).json()
        return found

    def decides(self, tid: str, word: str = "approve", status: int = 200, content: str | None = None) -> Any:
        body = {"content": content or self.shown(tid)["content"]} if word == "approve" else None
        said = self.client.post(f"/v1/triggers/{tid}/{word}", headers=self.auth, json=body)
        assert said.status_code == status, said.text
        return said.json()


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Proposer:
    return Proposer(app, tmux, tmp_path)


PLACES: dict[str, dict[str, Any]] = {
    "a teammate": {"to": "writer"}, "a new session": {"new_session": True}, "a push": {"only_push": True},
}  # fmt: skip


def _seen(hub: Proposer, tid: str) -> int:
    """How often it did something: a message held, a session started, a push."""
    return len(hub.runs(tid))


@pytest.mark.parametrize("place", PLACES)
def test_it_waits_for_the_owner_and_runs_from_their_yes_on(hub: Proposer, place: str) -> None:
    tid = hub.makes(every=10, **PLACES[place])
    made = hub.get(tid)
    assert made.approval.state == "pending" and made.needs_owner == "approval" and len(hub.cards) == 1
    assert made.plan.ends.when_done and made.plan.ends.runs == 50 and "waits for the owner's approval" in hub.told
    for minutes in (10, 20):
        hub.at(minutes)
    assert _seen(hub, tid) == 0 and hub.get(tid).plan.next_at is None and hub.pushes == []
    assert "waiting for approval" in hub.asks("list_triggers")
    panes = len(hub.tmux.panes)
    hub.decides(tid)
    assert hub.get(tid).plan.next_at == hub.clock + timedelta(minutes=10)
    hub.at(25)
    assert _seen(hub, tid) == 0
    hub.at(30)
    assert _seen(hub, tid) == 1 and len(hub.tmux.panes) == panes + (place == "a new session")


def test_a_teammate_is_named_by_role_or_id(hub: Proposer) -> None:
    by_role, by_id = hub.makes("by-role", every=10, to="writer"), hub.makes("by-id", every=10, to=hub.mate)
    assert hub.get(by_role).action == DeliverAction(to=f"writer@{PROJECT}")
    assert hub.get(by_id).action == DeliverAction(to=hub.mate)
    assert hub.shown(by_role)["session_id"] == hub.shown(by_id)["session_id"] == hub.mate
    own = hub.get(hub.makes("own", every=10, to=hub.sid))
    assert own.approval.state == "not_needed" and len(hub.cards) == 2


def test_a_run_says_that_the_owner_approved_it_and_done_ends_it(hub: Proposer) -> None:
    tid = hub.makes(every=10, to="writer")
    hub.decides(tid)
    hub.sid, maker = hub.mate, hub.sid
    hub.starts(tid, 10)
    assert hub.keys[-1].startswith(
        "[trigger check-ci] Run 1, planned 13:10. A trigger the owner approved, every 10 min."
    )
    hub.asks("change_trigger", hub.mate, name="check-ci", action="done")
    assert hub.get(tid).plan.ended.why is EndReason.DONE
    with pytest.raises(NotFound):  # it is not the teammate's to manage
        hub.asks("change_trigger", hub.mate, name="check-ci", action="delete")
    hub.asks("change_trigger", maker, name="check-ci", action="delete")


def test_its_new_sessions_are_as_its_own_in_the_mode_shown(hub: Proposer) -> None:
    tid = hub.makes(every=10, new_session=True)
    action, shown = hub.get(tid).action, hub.shown(tid)
    me = hub.directory.get(hub.sid)
    assert isinstance(action, StartAction) and action.permission_mode
    assert (action.cwd, action.machine, action.runtime, action.project) == (me.folder, None, me.runtime, PROJECT)
    started = shown["started"]
    assert (started["folder"], started["mode"]) == (me.folder, action.permission_mode) and started["machine"]
    assert (started["above_default"], started["mode_there"]) == (False, True)


def test_what_it_starts_is_told_wherever_it_is_shown(hub: Proposer) -> None:
    tid = hub.makes(every=10, new_session=True)
    one = hub.shown(tid)["started"]
    [listed] = [t for t in hub.client.get("/v1/triggers", headers=hub.auth).json() if t["id"] == tid]
    state = hub.app.state
    [nodes] = answer(
        state.triggers, state.trigger_service, state.audit, {"op": "list"}, "build-box", None, state.team_tasks
    )
    assert one and one == listed["started"] == nodes["started"]
    hub.decides(tid)
    assert hub.shown(tid)["started"] == one and hub.patch(tid, name="renamed")["started"] == one
    owners = {"name": "owners", "instruction": "Look", "action": {"kind": "start"}, "plan": {"when": {"kind": "every",
              "seconds": 600}}}  # fmt: skip
    made = hub.client.post("/v1/triggers", headers=hub.auth, json=owners).json()["trigger"]
    assert made["started"]["folder"] and made["started"]["mode"]


def test_the_card_says_when_the_mode_is_above_the_default_or_gone(hub: Proposer) -> None:
    tid = hub.makes(every=10, new_session=True)
    runtime = hub.app.state.sessions.resolve_runtime("claude").config
    highest = runtime.permission_modes[-1]
    told = hub.patch(tid, action={"kind": "start", "runtime": "claude", "permission_mode": highest.id})
    assert told["started"]["above_default"] and told["started"]["mode_label"] == highest.label
    assert told["approval"]["state"] == "pending"
    with hub.store.db.connect() as conn:
        conn.execute("UPDATE triggers SET spec = replace(spec, ?, '\"bygone\"')", (f'"{highest.id}"',))
    assert hub.shown(tid)["started"]["mode_there"] is False


def test_an_approved_one_keeps_its_mode_when_the_default_changes(hub: Proposer) -> None:
    tid = hub.makes(every=10, new_session=True)
    mode = hub.get(tid).action.permission_mode  # type: ignore[union-attr]
    hub.decides(tid)
    hub.app.state.trigger_service.modes.configured = lambda: {"claude": "plan"}
    assert mode != "plan" and hub.get(tid).approval.state == "approved"
    asked: list[str] = []
    real = hub.engine.new.start
    hub.engine.new.start = lambda args, actor, approved: asked.append(approved) or real(args, actor, approved)
    hub.at(10)
    assert asked == [mode]


# --- what the yes is for ------------------------------------------------------------------------------------


def _edits(hub: Proposer) -> dict[str, dict[str, Any]]:
    every = {"kind": "every", "seconds": 600}
    return {
        "text": {"instruction": "Something else"},
        "place": {"action": {"kind": "deliver", "to": hub.sid}},
        "when": {"plan": {"when": {"kind": "every", "seconds": 1200}, "ends": {"runs": 50}}},
        "ends": {"plan": {"when": every, "ends": {"runs": 7}}},
    }


@pytest.mark.parametrize("what", ["text", "place", "when", "ends"])
def test_the_yes_is_for_what_the_owner_saw(hub: Proposer, what: str) -> None:
    """Changed on another device meanwhile: nothing is approved. And a change is no approval."""
    tid = hub.makes(every=10, to="writer")
    seen = hub.shown(tid)["content"]
    told = hub.patch(tid, **_edits(hub)[what])
    assert told["content"] != seen and told["approval"]["state"] == "pending" and told["origin"]["kind"] == "agent"
    hub.decides(tid, status=409, content=seen)
    hub.at(40)
    assert _seen(hub, tid) == 0
    hub.decides(tid)
    assert hub.get(tid).approval.state == "approved"


@pytest.mark.parametrize("what", ["text", "place", "when", "ends"])
def test_once_approved_the_owners_change_stays_approved_and_makes_it_theirs(hub: Proposer, what: str) -> None:
    tid = hub.makes(every=10, to="writer")
    hub.decides(tid)
    told = hub.patch(tid, **_edits(hub)[what])
    assert told["approval"]["state"] == "approved" and told["origin"]["kind"] == "owner"
    with pytest.raises(Conflict, match="the owner changed"):
        hub.asks("change_trigger", name="check-ci", action="delete")


def test_a_name_or_its_pushes_changed_it_stays_the_agents_and_approved(hub: Proposer) -> None:
    tid = hub.makes(every=10, to="writer")
    hub.decides(tid)
    when = hub.shown(tid)["plan"]
    told = hub.patch(tid, name="renamed", plan={"when": when["when"], "ends": when["ends"], "tell": "needs"})
    assert told["approval"]["state"] == "approved" and told["origin"]["kind"] == "agent"


def test_made_again_it_asks_again_and_runs_no_more_until_then(hub: Proposer) -> None:
    tid = hub.makes(every=10, to="writer")
    hub.decides(tid)
    assert hub.makes(every=20, to="writer") == tid
    hub.at(40)
    assert hub.get(tid).approval.state == "pending" and _seen(hub, tid) == 0 and len(hub.cards) == 2


def test_from_its_own_to_a_teammates_and_back_it_is_as_the_last_word(hub: Proposer) -> None:
    tid = hub.makes(every=10)
    hub.makes(every=10, to="writer")
    assert hub.get(tid).approval.state == "pending"
    hub.at(10)
    assert _seen(hub, tid) == 0
    hub.makes(every=10)
    assert hub.get(tid).approval.state == "not_needed" and hub.get(tid).action == DeliverAction(to=hub.sid)


def test_a_time_that_passed_while_it_waited_is_not_approved(hub: Proposer) -> None:
    tid = hub.makes(at="2027-01-04T13:30", only_push=True)
    hub.at(31)
    assert "its time has passed" in str(hub.decides(tid, status=409))
    assert hub.get(tid).approval.state == "pending" and hub.get(tid).plan.ended is None
    hub.patch(tid, plan={"when": {"kind": "once", "at": "2027-01-04T14:00:00+01:00"}})
    hub.decides(tid)
    hub.at(60)
    assert hub.get(tid).action == NotifyAction() and hub.pushes == [("check-ci", "Look at the CI")]


def test_paused_while_it_waited_it_stays_paused(hub: Proposer) -> None:
    tid = hub.makes(every=10, to="writer")
    hub.asks("change_trigger", name="check-ci", action="pause")
    hub.decides(tid)
    hub.at(20)
    assert _seen(hub, tid) == 0 and hub.get(tid).paused_by is PausedBy.AGENT
    hub.asks("change_trigger", name="check-ci", action="resume")
    hub.at(30)
    assert _seen(hub, tid) == 1


def test_rejected_it_never_runs_and_is_not_asked_for_again_under_its_name(hub: Proposer) -> None:
    tid = hub.makes(every=10, to="writer")
    hub.decides(tid, "reject")
    hub.at(20)
    assert _seen(hub, tid) == 0 and hub.get(tid).approval.state == "rejected"
    with pytest.raises(Conflict, match="the owner rejected check-ci"):
        hub.makes(every=10, to="writer")
    with pytest.raises(Conflict, match="the owner rejected check-ci"):
        hub.makes(every=10)


def test_its_session_archived_one_that_waits_is_rejected_and_an_approved_one_goes_on(hub: Proposer) -> None:
    waits, runs = hub.makes("waits", every=10, to="writer"), hub.makes("runs", every=10, to="writer")
    hub.decides(runs)
    hub.app.state.archiver.archive(hub.sid)
    hub.at(10)
    assert hub.get(waits).approval.state == "rejected" and _seen(hub, runs) == 1


def test_its_teammate_archived_it_pauses(hub: Proposer) -> None:
    tid = hub.makes(every=10, to=hub.mate)
    hub.decides(tid)
    hub.app.state.archiver.archive(hub.mate)
    hub.at(10)
    assert hub.get(tid).paused_by is PausedBy.ARCHIVED and hub.get(tid).plan.ended is None


@pytest.mark.parametrize("how", ["a project renamed", "a session goes on as another"])
def test_what_is_approved_stays_so_when_muxtower_changes_a_name_in_it(hub: Proposer, how: str) -> None:
    tid = hub.makes(every=10, to=hub.mate if how.startswith("a session") else "writer")
    hub.decides(tid)
    if how.startswith("a session"):
        hub.store.reaim(hub.mate, hub.agent("other"))
    else:
        hub.store.rename_project(PROJECT, "acme/site")
    assert hub.get(tid).approval.state == "approved" and hub.get(tid).action != DeliverAction(to=hub.mate)


# --- refused ------------------------------------------------------------------------------------------------


def _no(hub: Proposer, match: str, **plan: Any) -> None:
    with pytest.raises((Conflict, Invalid, NotFound, ValidationError), match=match):
        hub.asks("create_trigger", **{"name": "refused", "instruction": "Look", "every": 10, **plan})
    with pytest.raises(NotFound):
        hub.store.by_name("refused")
    assert hub.cards == []


def test_what_an_agent_cannot_propose(hub: Proposer) -> None:
    stranger = hub.agent("stranger", "stranger")
    hub.app.state.teams.set_project(stranger, "acme/other")
    _no(hub, "not your project", to=stranger)
    _no(hub, "no role 'nobody'", to="nobody")
    _no(hub, "give one of", to="writer", new_session=True)
    _no(hub, "give one of", only_push=True, new_session=True)
    _no(hub, "give one of", fresh=True, to="writer")
    _no(hub, "30 seconds", every=0.1, to="writer")
    _no(hub, "shell", to="writer", instruction="Look\n!rm x")
    _no(hub, "shell", new_session=True, instruction="Look\n!rm x")
    for place in PLACES.values():
        _no(hub, "", every=None, **place)
    hub.app.state.archiver.archive(hub.mate)
    _no(hub, "archived|no role|no session", to=hub.mate)


def test_three_wait_at_most_and_they_are_not_its_own_timers(hub: Proposer) -> None:
    for n in range(3):
        hub.makes(f"t{n}", every=10, only_push=True)
    with pytest.raises(Invalid, match="3 triggers are waiting"):
        hub.makes("t3", every=10, only_push=True)
    with pytest.raises(Invalid, match="3 triggers are waiting"):
        hub.asks("create_trigger", name="mail", instruction="Read it")
    hub.makes("t0", every=20, only_push=True)  # one of the three, again
    for n in range(10):
        hub.makes(f"own{n}", every=10)
    with pytest.raises(Invalid, match="10 timers already"):
        hub.makes("own10", every=10)


def test_never_is_as_it_says_and_done_does_not_end_it(hub: Proposer) -> None:
    assert hub.get(hub.makes(every=10, to="writer", until="never")).plan.ends == Ends()


def test_a_daemon_from_before_cannot_read_its_plan(hub: Proposer) -> None:
    """It would take one for a teammate for the agent's own, which needs no approval."""
    hub.makes(every=10, to="writer")
    with hub.store.db.connect() as conn:
        assert conn.execute("SELECT whose FROM trigger_plans").fetchone()["whose"] == "asked"


def test_runs_of_a_new_session_end_as_the_owners(hub: Proposer) -> None:
    tid = hub.makes(every=10, new_session=True)
    hub.decides(tid)
    hub.at(10)
    assert hub.run(tid).state is RunState.GOING
    hub.engine.end(hub.run(tid), RunResult.FINISHED)
    assert json.loads(json.dumps(hub.shown(tid)))["last_run"]["result"] == "finished"
