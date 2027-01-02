"""Triggers that go by what sessions do, across a restart of the concierge: those it made go on with the new one, those
that name it go by the new one, and what led to what the old one did is not the new one's. Made-up data only."""

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import ConversationItemKind
from muxtower.triggers.models import DeliverAction
from muxtower.triggers.plans import RunState
from tests.fakes import FakeTmux
from tests.session_doings import Doings
from tests.session_triggers import events, made, row_of
from tests.test_concierge_handing import _goes, _takes_over
from tests.test_concierge_timers import Assistant
from tests.test_session_causes import at, causes, stands

pytestmark = pytest.mark.usefixtures("signed_in")
WAYS = ["restart", "archived", "ended"]


@pytest.fixture
def hub(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> Assistant:
    app = make_app(**{"concierge.enabled": True, "concierge.cwd": tmp_path / "home"})
    return Assistant(app, tmux, tmp_path)


@pytest.fixture
def do(hub: Assistant) -> Doings:
    return Doings(hub)


def marked_gone(hub: Assistant, trigger_id: str) -> list[bool]:
    watched = hub.client.get(f"/v1/triggers/{trigger_id}", headers=hub.auth).json()["watched"]
    return [s["gone"] for s in watched["first"]]


# --- it made them ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("way", WAYS)
def test_what_it_made_goes_on_with_the_new_one_approved_or_waiting_as_it_was(hub: Assistant, way: str) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    yes, asked = (
        made(hub, pm, events(writer), name=n, whose="asked", by=hub.sid, approved=ok)
        for n, ok in (("yes", True), ("asked", False))
    )
    _goes(hub, way)
    _takes_over(hub)
    for tid, state in ((yes, "approved"), (asked, "pending")):
        now = hub.get(tid)
        assert now.approval.state == state and now.origin is not None and now.origin.session_id == hub.sid
        assert (now.action, row_of(hub, tid).when) == (DeliverAction(to=pm), events(writer))
        assert row_of(hub, tid).ended is None


def test_a_run_typed_into_the_old_one_stays_there_and_what_was_kept_is_told_to_the_new_one(
    hub: Assistant, do: Doings
) -> None:
    writer = hub.agent("writer")
    hub.calls("create_trigger", name="own", instruction="Look", when_session=[writer])
    tid = hub.store.by_name("own").id
    do.look()
    do.finishes(writer, "chapter one")
    do.look()
    hub.engine.round()
    hub.tasks.deliver()
    assert hub.run(tid).state is RunState.GOING and "chapter one" in hub.keys[-1]
    do.works(hub.sid)
    do.finishes(writer, "chapter two")
    do.look()
    assert do.kept(tid) == [("writer", "finished")]
    _goes(hub, "restart")
    _takes_over(hub)
    assert hub.result(tid) == "not_known"
    hub.says(hub.sid)
    for _ in range(3):
        do.look()
        hub.engine.round()
        hub.tasks.deliver()
    typed = [k for k in hub.keys if k.startswith("[trigger own]")]
    assert [("chapter one" in k, "chapter two" in k) for k in typed] == [(True, False), (False, True)]
    assert hub.run(tid).session_id == hub.sid and hub.get(tid).approval.state == "not_needed"
    assert do.kept(tid) == []


# --- they name it ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("alone", [True, False])
def test_what_names_it_goes_by_the_new_one_and_is_never_told_that_it_ended(
    hub: Assistant, do: Doings, way: str, alone: bool
) -> None:
    others = [] if alone else [hub.agent("writer")]
    tid = made(hub, hub.agent("pm"), events(hub.sid, *others), whose="asked", by=hub.other)
    do.look()
    _goes(hub, way)
    for _ in range(2):  # before another has its place
        do.look(40)
        hub.engine.round()
        assert do.kept(tid) == [] and row_of(hub, tid).ended is None and not any(marked_gone(hub, tid))
    _takes_over(hub)
    for _ in range(2):
        do.look(40)
        hub.engine.round()
    assert row_of(hub, tid).when == events(hub.sid, *others) and row_of(hub, tid).ended is None
    assert do.kept(tid) == [] and hub.runs(tid) == [] and not any(marked_gone(hub, tid))
    assert hub.get(tid).approval.state == "approved"


def test_nor_while_the_hand_over_did_not_work_yet(hub: Assistant, do: Doings) -> None:
    tid = made(hub, hub.agent("pm"), events(hub.sid))
    do.look()
    concierge, old = hub.app.state.concierge, hub.sid
    carry = concierge.starts.carry

    def breaks(_old: str, _new: str) -> None:
        raise RuntimeError("the disk is full")

    concierge.starts.carry = breaks
    _goes(hub, "restart")
    assert concierge.state.handing == [old]
    for _ in range(2):
        do.look(40)
        hub.engine.round()
        assert do.kept(tid) == [] and row_of(hub, tid).ended is None and marked_gone(hub, tid) == [False]
    concierge.starts.carry = carry
    _takes_over(hub)
    do.look(40)
    hub.engine.round()
    assert row_of(hub, tid).when == events(hub.sid) and row_of(hub, tid).ended is None
    assert do.kept(tid) == [] and hub.runs(tid) == [] and marked_gone(hub, tid) == [False]


@pytest.mark.parametrize("told", [True, False])
def test_what_the_old_one_finished_is_told_once_and_not_again_as_the_new_ones(
    hub: Assistant, do: Doings, told: bool
) -> None:
    tid = made(hub, hub.agent("pm"), events(hub.sid))
    do.look()
    do.finishes(hub.sid, "the release is out")
    do.look()
    if told:
        assert "the release is out" in do.told(tid)
    _goes(hub, "restart")
    _takes_over(hub)
    for _ in range(3):
        do.look()
    if not told:
        assert do.told(tid).count("the release is out") == 1
    for _ in range(3):
        do.look()
        hub.engine.round()
    assert do.kept(tid) == [] and len(hub.runs(tid)) == 1


# --- what led to it ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["its greeting", "the owner, before a look", "the owner, after the greeting"])
def test_what_led_to_the_old_one_is_not_what_leads_to_the_new_one(hub: Assistant, do: Doings, first: str) -> None:
    """Neither to its greeting, which no message begins, nor to what the owner writes in its terminal: a first look that
    finds them there already takes that for no change."""
    tid = made(hub, hub.agent("pm"), events(hub.sid), name="round")
    do.look()
    at(hub, hub.sid, tid, "trg_other")  # by way of another trigger's run, straight into it
    _goes(hub, "restart")
    _takes_over(hub)
    if first != "the owner, before a look":
        do.works(hub.sid, "You were started again")
        do.look()
        do.replies(hub.sid, "Here I am")
        do.look()
    if first != "its greeting":
        hub.store.runs.events.drop(tid)
        do.item(hub.sid, ConversationItemKind.PROMPT, "How is the release?")
        wrote = do.later()
        hub.says(hub.sid, state=AgentState.BUSY, owner_wrote_at=wrote)
        do.look()
        do.item(hub.sid, ConversationItemKind.REPLY, "It is out")
        hub.says(hub.sid, state=AgentState.IDLE, last_message="It is out", owner_wrote_at=wrote)
        do.look()
    kept = [(e.session_id, e.what, e.chain, e.came_round) for e in hub.store.runs.events.waiting(tid)]
    assert kept == [(hub.sid, "finished", [], False)] and hub.runs(tid) == []


def test_when_the_owner_was_last_there_goes_along(hub: Assistant) -> None:
    at(hub, hub.sid, "trg_a")
    causes(hub).owner(hub.sid, None)
    was = causes(hub).read(hub.sid)
    at(hub, hub.sid, "trg_a")
    _goes(hub, "restart")
    old = _takes_over(hub)
    now = causes(hub).read(hub.sid)
    assert was is not None and now is not None and now.owner_at == was.owner_at is not None
    assert stands(hub, hub.sid) == ([], False) and causes(hub).read(old) is None


def test_of_one_that_goes_on_in_a_terminal_it_goes_along(hub: Assistant) -> None:
    writer, new = hub.agent("writer"), hub.agent("writer-2")
    at(hub, writer, "trg_a")
    hub.store.reaim(writer, new)
    assert stands(hub, new) == (["trg_a"], True)
