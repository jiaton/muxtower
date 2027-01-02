"""An agent's own triggers that go off by what other sessions do: whom it may name without approval, what waits for the
owner, and what it cannot have. Made-up data only."""

import contextvars
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from muxtower.errors import Conflict, Invalid, NotFound
from muxtower.mcp.caller import CALLER, Caller
from muxtower.sessions.models import Session
from muxtower.triggers.models import DeliverAction, NotifyAction, StartAction, Trigger
from muxtower.triggers.plans import Ends, Fresh, PausedBy
from muxtower.triggers.session_events import MAX_NAMED, SessionEvent, SessionEvents
from muxtower.triggers.tool_events import asked_for
from tests.fakes import FakeTmux
from tests.session_doings import Doings
from tests.session_triggers import events, made, row_of, takes_events
from tests.test_concierge_timers import Assistant
from tests.timers import Hub

PROJECT = "acme/web"


class Agents(Hub):
    """`pm` makes them; `writer` and `tester` are of its project, `other` is not."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path) -> None:
        super().__init__(app, tmux, folder)
        takes_events(self)
        self.pm, self.writer, self.tester, self.other = (
            self.agent(name, name) for name in ("pm", "writer", "tester", "other")
        )
        for session in (self.pm, self.writer, self.tester):
            app.state.teams.set_project(session, PROJECT)
        app.state.teams.set_project(self.other, "acme/else")
        self.cards: list[Any] = []
        app.state.push.notify_trigger_approval = lambda *a, **k: self.cards.append(a)

    def asks(self, tool: str, by: str | None = None, **arguments: Any) -> str:
        found, by = self.app.state.mcp.tools[tool], by or self.pm

        def run() -> str:
            CALLER.set(Caller(f"session {by}", by))
            return str(found.run(found.args.model_validate(arguments)))

        return contextvars.copy_context().run(run)

    def makes(self, by: str | None = None, /, name: str = "tell-me", **given: Any) -> Trigger:
        given = {"when_session": [self.writer], **given}
        self.answer = self.asks("create_trigger", by, name=name, instruction="Look at what it says", **given)
        return self.get(self.store.by_name(name).id)

    def refused(self, match: str, kind: type[Exception] = Invalid, by: str | None = None, **given: Any) -> None:
        before = self.store.all()
        with pytest.raises(kind, match=match):
            self.makes(by, name="refused", **given)
        assert self.store.all() == before and self.cards == []


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Agents:
    return Agents(app, tmux, tmp_path)


# --- for itself, by sessions it names ------------------------------------------------------------------------


def test_by_sessions_it_names_at_once_and_without_approval(hub: Agents) -> None:
    trigger = hub.makes(when_session=[hub.writer, hub.tester, hub.writer])
    assert trigger.approval.state == "not_needed" and hub.cards == []
    assert trigger.action == DeliverAction(to=hub.pm) and trigger.plan is not None
    assert trigger.plan.events == SessionEvents(sessions=[hub.writer, hub.tester], on=[SessionEvent.FINISHED])
    assert (trigger.plan.when, trigger.plan.next_at, trigger.plan.hold_back) == (None, None, True)
    assert trigger.plan.ends == Ends(runs=50, on=date(2027, 1, 11))
    assert hub.answer == (
        "Trigger tell-me set, when writer or tester finishes; ends after 50 runs or on 2027-01-11. No approval needed. "
        "Each run comes to you as a message once you are idle."
    )


def test_it_goes_off_as_any_other(hub: Agents) -> None:
    do = Doings(hub)
    trigger = hub.makes(on=["needs_owner", "finished"])
    do.look()
    do.finishes(hub.tester, "Not of this one")
    do.finishes(hub.writer, "The chapter is done")
    do.look()
    told = do.told(trigger.id)
    assert ". Your own, when writer finishes or needs the owner.\nLook at what it says\n" in told
    assert "The chapter is done" in told and "Not of this one" not in told


def test_one_id_alone_is_taken_as_well(hub: Agents) -> None:
    plan = hub.makes(when_session=f" {hub.writer} ", on=["failed"]).plan
    assert plan is not None and plan.events == events(hub.writer, on=("failed",))


def test_what_watch_session_takes_from_it_and_nothing_else(hub: Agents) -> None:
    """A session of any project, as there."""
    watches = hub.app.state.mcp.tools["watch_session"]

    def watched(session: str) -> str:
        return hub.asks("watch_session", session_id=session)

    assert watches and "Watching other" in watched(hub.other)
    assert hub.makes(when_session=[hub.other]).approval.state == "not_needed"
    for session, kind, match in ((hub.pm, Invalid, "does not watch itself"), ("nobody", NotFound, "nobody")):
        with pytest.raises(kind, match=match):
            watched(session)
        hub.refused(match, kind, when_session=[hub.writer, session])


def test_no_role_and_none_that_is_archived(hub: Agents) -> None:
    hub.refused("no session 'writer'.* ids, no roles", NotFound, when_session=["writer"])
    hub.refused("no session 'writer@acme/web'", NotFound, when_session=[f"writer@{PROJECT}"])
    hub.app.state.archiver.archive(hub.writer)
    hub.refused("writer is archived", when_session=[hub.tester, hub.writer])


@pytest.mark.parametrize(
    ("given", "match"),
    [
        ({"when_session": []}, "names no session"),
        ({"when_session": ["a", " "]}, "names no session"),
        ({"when_session": ""}, "names no session"),
        ({"on": []}, "`on` is empty: give any of finished, needs_owner, failed"),
        ({"when_session": [f"s{n}" for n in range(MAX_NAMED + 1)]}, "50 sessions at most"),
        ({"until": "never"}, "may not go on for ever"),
        ({"until": 0}, "a number of runs"),
        ({"until": "2027-01-03"}, "its last day is over"),
    ],
)
def test_its_bounds(hub: Agents, given: dict[str, Any], match: str) -> None:
    hub.refused(match, **given)


def test_a_time_or_sessions_and_never_a_plain_trigger_by_mistake(hub: Agents) -> None:
    for time in ({"every": 10}, {"at": "2027-01-04T16:20"}, {"daily": {"time": "09:00"}}):
        hub.refused("`when_session` or a time, not both", ValidationError, **time)
    hub.refused("`on` is for `when_session`", ValidationError, when_session=None, on=["failed"])
    hub.refused("`on` is for `when_session`", ValidationError, when_session=None, every=10, on=["failed"])
    hub.refused("give one of `to` and `only_push`", ValidationError, to="writer", only_push=True)


def test_ten_together_with_its_timers_and_its_end(hub: Agents) -> None:
    for n in range(5):
        hub.makes(name=f"by-{n}", until=3)
        hub.asks("create_trigger", name=f"clock-{n}", instruction="Look", every=10)
    hub.refused("you have 10 timers already")
    again = hub.makes(name="by-0", until="2027-02-01", on=["failed"])  # one of the ten, made again
    assert again.plan is not None and again.plan.ends == Ends(on=date(2027, 2, 1))


def test_a_timer_and_back_under_the_same_name_is_one_trigger(hub: Agents) -> None:
    first = hub.makes()
    hub.asks("create_trigger", name="tell-me", instruction="Look", every=10)
    plan = hub.get(first.id).plan
    assert plan is not None and plan.events is None and plan.when is not None
    plan = hub.makes(on=["failed"]).plan
    assert hub.store.by_name("tell-me").id == first.id
    assert plan is not None and plan.events == events(hub.writer, on=("failed",)) and plan.next_at is None


def test_fresh_as_for_a_timer(hub: Agents) -> None:
    hub.says(hub.pm, capabilities=hub.app.state.directory.get(hub.pm).capabilities.model_copy(
        update={"fresh_start": False}))  # fmt: skip
    hub.refused("cannot be started fresh", Conflict, fresh=True)
    hub.says(hub.pm, capabilities=hub.app.state.directory.get(hub.pm).capabilities.model_copy(
        update={"fresh_start": True}))  # fmt: skip
    assert row_of(hub, hub.makes(fresh=True).id).fresh is Fresh.QUIET
    assert "Before each run you start fresh" in hub.answer
    asked = hub.makes(name="of-all", when_session=f"project:{PROJECT}", fresh=True)
    assert row_of(hub, asked.id).fresh is Fresh.QUIET and asked.approval.state == "pending"


def test_listed_paused_and_resumed(hub: Agents) -> None:
    hub.makes()
    line = hub.asks("list_triggers")
    assert line.startswith("tell-me · when writer finishes · on · ends after 50 runs") and "timer" not in line
    assert hub.asks("change_trigger", name="tell-me", action="pause") == "Trigger tell-me paused."
    assert hub.asks("change_trigger", name="tell-me", action="resume") == "Trigger tell-me resumed."


def test_not_past_our_own_pause(hub: Agents) -> None:
    trigger = hub.makes()
    hub.engine._pause(trigger, row_of(hub, trigger.id), PausedBy.ROUNDS, hub.clock)
    for action in ("resume", "delete"):
        with pytest.raises(Conflict, match="ran a lot without the owner"):
            hub.asks("change_trigger", name="tell-me", action=action)
    with pytest.raises(Conflict, match="ran a lot without the owner.*Use another name"):
        hub.makes(on=["failed"])
    assert hub.get(trigger.id).paused_by is PausedBy.ROUNDS


# --- what the owner approves ------------------------------------------------------------------------------------


def test_any_of_a_project_waits_for_the_owner_also_for_itself(hub: Agents) -> None:
    trigger = hub.makes(when_session="project: Acme/Web ", on=["failed"])
    assert trigger.approval.state == "pending" and len(hub.cards) == 1 and trigger.action == DeliverAction(to=hub.pm)
    assert trigger.plan is not None and trigger.plan.events == events(project=PROJECT, on=("failed",))
    assert hub.answer.startswith(
        "Trigger tell-me proposed, when a session of acme/web fails, to you; ends after 50 runs"
    )
    assert "It waits for the owner's approval" in hub.answer
    do = Doings(hub)
    do.look()
    do.fails(hub.writer)
    do.look()
    assert do.kept(trigger.id) == []  # nothing is even listened to before
    hub.service.planner.approve(trigger.id, "phone", trigger.content, events_shown=True)
    do.look()
    do.fails(hub.tester)
    do.look()
    assert "tester" in do.told(trigger.id)


@pytest.mark.parametrize("where", ["to", "new_session", "only_push"])
def test_anywhere_but_itself_waits_too(hub: Agents, where: str) -> None:
    trigger = hub.makes(**{where: "tester" if where == "to" else True})
    assert trigger.approval.state == "pending" and len(hub.cards) == 1
    kinds = {"to": DeliverAction, "new_session": StartAction, "only_push": NotifyAction}
    assert isinstance(trigger.action, kinds[where])
    if isinstance(trigger.action, DeliverAction):
        assert trigger.action.to == f"tester@{PROJECT}"
    assert trigger.plan is not None and trigger.plan.ends.when_done


def test_what_is_approved_is_bound_to_whose_doing_and_what(hub: Agents) -> None:
    def content(**given: Any) -> str:
        return str(hub.makes(only_push=True, **given).content)

    shown = [content(), content(when_session=[hub.tester]), content(on=["failed"]),
             content(when_session=f"project:{PROJECT}"), content(when_session="project:acme/else")]  # fmt: skip
    assert len(set(shown)) == 5 and content() == shown[0]
    with pytest.raises(Conflict):
        hub.service.planner.approve(hub.store.by_name("tell-me").id, "phone", shown[1], events_shown=True)
    assert hub.store.by_name("tell-me").approval.state == "pending"


def test_a_project_there_is_and_one_alone(hub: Agents) -> None:
    hub.refused("no session is in a project 'acme/wob'", NotFound, when_session="project:acme/wob")
    hub.refused("one project:<name>", when_session=[f"project:{PROJECT}", hub.writer])
    hub.refused("one project:<name>", when_session=[f"project:{PROJECT}", "project:acme/else"])
    assert hub.makes(when_session=[f"project:{PROJECT}"]).approval.state == "pending"


def test_a_folders_name_is_no_project() -> None:
    members: Any = [SimpleNamespace(project="tmp", project_source="folder")]
    with pytest.raises(NotFound, match="project 'tmp'"):
        asked_for("project:tmp", None, None, None, lambda: members)  # type: ignore[arg-type]


# --- itself -----------------------------------------------------------------------------------------------------


def test_to_a_session_it_names_is_refused_for_an_agent_and_for_the_owner(hub: Agents) -> None:
    match = "goes to a session it names itself"
    hub.refused(match, to=hub.tester, when_session=[hub.writer, hub.tester])
    body = {"name": "owners", "instruction": "Look", "action": {"kind": "deliver", "to": hub.writer},
            "plan": {"when": None, "events": events(hub.writer).model_dump(mode="json")}}  # fmt: skip
    answer = hub.client.post("/v1/triggers", headers=hub.auth, json=body)
    assert answer.status_code == 400 and match in answer.text and hub.store.all() == []


def test_a_role_that_one_it_names_has_now_is_refused_too(hub: Agents) -> None:
    for role in ("tester", f"Tester@{PROJECT}"):
        hub.refused("goes to a session it names itself", to=role, when_session=[hub.writer, hub.tester])
    trigger = hub.makes(to="tester")
    assert trigger.action == DeliverAction(to=f"tester@{PROJECT}")
    assert hub.makes(name="of-all", to="tester", when_session=f"project:{PROJECT}").plan is not None


def test_nor_does_the_owners_change_make_it_so(hub: Agents) -> None:
    tid = made(hub, hub.pm, events(hub.writer))
    before = hub.get(tid)
    hub.patch(tid, 400, action={"kind": "deliver", "to": hub.writer})
    hub.patch(tid, 400, plan={"when": None, "events": events(hub.writer, hub.pm).model_dump(mode="json")})
    after = hub.get(tid)
    assert (after.action, after.plan) == (before.action, before.plan)
    hub.store.reaim(hub.pm, hub.writer)  # a session that goes on as another: left out as it happens
    hub.patch(tid, name="other-name")  # and its name can still be changed
    assert hub.get(tid).name == "other-name"


# --- an agent of a joined computer, the concierge, a hub that has none ----------------------------------------------


def test_an_agent_of_a_joined_computer_may_give_its_own_ids(hub: Agents) -> None:
    here = hub.app.state.directory.get(hub.writer)

    def there(*ids: str) -> Any:
        known: dict[str, Session] = {i: here.model_copy(update={"id": i}) for i in ids}

        def get(session_id: str) -> Session:
            if session_id not in known:
                raise NotFound(f"unknown session {session_id}")
            return known[session_id]

        return SimpleNamespace(find=known.get, get=get)

    def named(directory: Any, *given: str, me: str = "laptop~me") -> list[str]:
        caller = here.model_copy(update={"id": me})
        return asked_for(list(given), None, caller, directory, list).sessions

    both = there("laptop~abc", "abc", "other-box~x", "laptop~me")
    assert named(both, "abc") == ["laptop~abc"]  # as its own computer knows it, before the hub's
    assert named(both, "laptop~abc", "other-box~x") == ["laptop~abc", "other-box~x"]
    assert named(both, "abc", me="me") == ["abc"]
    assert named(there("abc"), "abc") == ["abc"]
    for itself in ("me", "laptop~me"):
        with pytest.raises(Invalid, match="does not watch itself"):
            named(both, itself)


@pytest.mark.usefixtures("signed_in")
def test_the_concierge_for_itself_at_once_and_for_others_by_approval(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    hub = Assistant(make_app(**{"concierge.enabled": True, "concierge.cwd": tmp_path / "home"}), tmux, tmp_path)
    takes_events(hub)
    writer = hub.agent("writer", "writer")
    hub.app.state.teams.set_project(hub.other, PROJECT)
    given = {"instruction": "Look", "when_session": [writer]}
    assert "Trigger own set, when writer finishes" in hub.calls("create_trigger", name="own", **given)
    assert hub.store.by_name("own").approval.state == "not_needed"
    said = hub.calls("create_trigger", name="theirs", to=hub.other, **given)
    theirs = hub.store.by_name("theirs")
    assert "waits for the owner's approval" in said and theirs.approval.state == "pending"
    assert theirs.action == DeliverAction(to=hub.other) and not theirs.origin.concierge
    hub.calls("create_trigger", name="itself", to=hub.sid, **given)
    hub.app.state.teams.set_project(writer, PROJECT)
    for to in (writer, f"writer@{PROJECT}"):
        answer = hub.rpc("tools/call", name="create_trigger", arguments={**given, "name": "round", "to": to})
        assert "goes to a session it names itself" in str(answer)
    answer = hub.rpc("tools/call", name="set_timer_for", arguments={**given, "name": "x", "to": hub.other, "every": 9})
    assert "create_trigger with `when_session`" in str(answer)
    assert {t.name for t in hub.store.all()} == {"own", "theirs"}


def test_a_hub_without_them_says_so(hub: Agents) -> None:
    hub.service.planner.events_too = False
    hub.refused("no triggers that go off by what sessions do yet", Conflict)
    hub.refused("no triggers that go off by what sessions do yet", Conflict, only_push=True)
