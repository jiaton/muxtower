"""What led to what a session does now: the triggers in the order they came, whichever way a message goes in, and none
once the owner was there. Made-up data only."""

import asyncio
import json
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.errors import Unavailable
from muxtower.infra.bus import EventBus
from muxtower.mcp.caller import CALLER, Caller
from muxtower.nodes.protocol import EVENTS_SINCE, OLDEST, PROTOCOL, Hello
from muxtower.nodes.session import LinkSession
from muxtower.runtimes.models import AgentState
from muxtower.teams.ports import Task
from muxtower.teams.tasks import BOUNCE_LABEL
from muxtower.triggers.causes import TAKES_IT_IN, Causes
from muxtower.triggers.models import StartAction
from muxtower.triggers.plans import RunState
from tests.fakes import FakeTmux
from tests.timers import Hub


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Hub:
    made = Hub(app, tmux, tmp_path)
    causes(made).clock = lambda: made.seconds
    return made


def causes(hub: Hub) -> Causes:
    found: Causes = hub.app.state.session_causes
    return found


def stands(hub: Hub, session_id: str) -> tuple[list[str], bool]:
    found = causes(hub).read(session_id)
    return (found.chain, found.direct) if found else ([], False)


def at(hub: Hub, session_id: str, *chain: str, direct: bool = True) -> None:
    """As if these had led to what it does."""
    causes(hub).look(hub.app.state.directory.list())
    with hub.store.db.connect() as conn:
        conn.execute("UPDATE session_causes SET chain = ?, direct = ? WHERE session_id = ?",
                     (json.dumps(chain), int(direct), session_id))  # fmt: skip


def deliver(hub: Hub) -> None:
    hub.app.state.team_tasks.deliver()
    hub.seconds += TAKES_IT_IN  # and every session has taken in what it got


def send(hub: Hub, sender: str | None, to: str, text: str = "please look", device: str = "phone") -> None:
    hub.app.state.team_tasks.send(sender, device, to, text)


def types(hub: Hub, sender: str | None, to: str, text: str = "go on") -> None:
    CALLER.set(Caller(f"session {sender}", sender) if sender else Caller("phone", device=True))
    tool = hub.app.state.mcp.tools["send_message"]
    tool.run(tool.args(session_id=to, text=text))
    hub.seconds += TAKES_IT_IN


# --- what goes in -----------------------------------------------------------------------------------------


def test_a_run_is_led_to_by_its_trigger(hub: Hub) -> None:
    pm = hub.agent("pm")
    timer = hub.timer(pm)
    at(hub, pm, "trg_old", direct=False)
    hub.at(10)
    assert stands(hub, pm) == (["trg_old"], False)  # handed over, and not typed yet
    deliver(hub)
    assert hub.run(timer).state is RunState.GOING
    assert stands(hub, pm) == ([timer], True)


def test_an_agents_task_brings_its_senders_as_it_was_sent(hub: Hub) -> None:
    pm, writer = hub.agent("pm"), hub.agent("writer")
    at(hub, pm, "trg_a", "trg_b")
    send(hub, pm, writer)
    at(hub, pm)  # its sender is at something else by the time it goes in
    at(hub, writer, "trg_old")
    deliver(hub)
    assert stands(hub, writer) == (["trg_a", "trg_b"], False)


def test_an_agents_message_brings_its_senders(hub: Hub) -> None:
    pm, writer = hub.agent("pm"), hub.agent("writer")
    at(hub, pm, "trg_a")
    types(hub, pm, writer)
    assert stands(hub, writer) == (["trg_a"], False)


def test_into_one_at_work_they_join(hub: Hub) -> None:
    pm, writer = hub.agent("pm"), hub.agent("writer")
    timer = hub.timer(writer)
    for before, direct in ((["trg_a", timer], True), ([timer], False), ([], False)):
        at(hub, writer, *before, direct=direct)
        hub.says(writer, state=AgentState.BUSY)
        causes(hub)._put(writer, hub.app.state.directory.find(writer), [timer, "trg_b"], direct=True)
        assert stands(hub, writer) == (list(dict.fromkeys([*before, timer, "trg_b"])), direct)
        hub.seconds += TAKES_IT_IN
    at(hub, pm, "trg_c")
    at(hub, writer, "trg_a")
    send(hub, pm, writer)
    deliver(hub)
    assert stands(hub, writer) == (["trg_a", "trg_c"], False)


def test_two_that_go_in_at_once_join_though_it_is_still_listed_idle(hub: Hub) -> None:
    pm, other, writer = hub.agent("pm"), hub.agent("other"), hub.agent("writer")
    at(hub, pm, "trg_a")
    at(hub, other, "trg_b")
    send(hub, pm, writer)
    send(hub, other, writer)
    deliver(hub)
    assert stands(hub, writer) == (["trg_a", "trg_b"], False)
    at(hub, pm, "trg_c")
    send(hub, pm, writer)
    deliver(hub)
    assert stands(hub, writer) == (["trg_c"], False)


@pytest.mark.parametrize("state", [AgentState.IDLE, AgentState.BUSY])
@pytest.mark.parametrize("way", ["task", "message"])
def test_the_owners_ends_it_also_at_work(hub: Hub, way: str, state: AgentState) -> None:
    writer = hub.agent("writer")
    at(hub, writer, "trg_a")
    hub.says(writer, state=state)
    hub.clock += timedelta(hours=1)
    if way == "task":
        send(hub, None, writer)
        deliver(hub)
    else:
        types(hub, None, writer)
    found = causes(hub).read(writer)
    assert found is not None and (found.chain, found.direct, found.owner_at) == ([], False, hub.clock)


def test_one_that_says_what_became_of_a_task_leaves_it_as_it_was(hub: Hub) -> None:
    writer = hub.agent("writer")
    at(hub, writer, "trg_a")
    hub.app.state.team_tasks.bounce(writer, "Your task 3 was not delivered")
    deliver(hub)
    assert stands(hub, writer) == (["trg_a"], True) and BOUNCE_LABEL == "muxtower event"


@pytest.mark.parametrize("device", [CLI_TOKEN_NAME, "phone"])
def test_one_from_the_command_line_has_none_and_is_no_sign_of_the_owner(hub: Hub, device: str) -> None:
    """An agent may have used that one. One of the owner's own devices is a sign of them."""
    writer = hub.agent("writer")
    at(hub, writer, "trg_a")
    hub.clock += timedelta(minutes=5)
    send(hub, None, writer, device=device)
    deliver(hub)
    after = causes(hub).read(writer)
    assert after and (after.chain, after.owner_at) == ([], hub.clock if device == "phone" else None)


def test_what_did_not_go_in_is_not_written_and_what_may_have_is(hub: Hub) -> None:
    pm, writer, directory = hub.agent("pm"), hub.agent("writer"), hub.app.state.directory
    at(hub, pm, "trg_a")
    send(hub, pm, writer)
    directory.send_if_no_dialog = lambda *_, **__: False  # it waits on a prompt
    deliver(hub)
    assert stands(hub, writer) == ([], False)

    def no_answer(*_: Any, **__: Any) -> bool:
        raise Unavailable("its computer did not answer")

    directory.send_if_no_dialog = no_answer
    deliver(hub)
    assert stands(hub, writer) == (["trg_a"], False)


def test_one_whose_enter_was_not_taken_is_written_once_it_went(hub: Hub) -> None:
    pm, writer, state = hub.agent("pm"), hub.agent("writer"), hub.app.state
    at(hub, pm, "trg_a")
    send(hub, pm, writer)
    state.directory.sent_after = lambda *_: False
    state.directory.typed_id = lambda _sid: "typed-1"
    deliver(hub)
    assert stands(hub, writer) == ([], False)
    state.team_tasks.proved("typed-1")
    deliver(hub)
    assert stands(hub, writer) == (["trg_a"], False)


def test_the_first_words_of_a_session_an_agent_starts(hub: Hub, tmp_path: Path) -> None:
    pm, state = hub.agent("pm"), hub.app.state
    at(hub, pm, "trg_a")
    tool = state.mcp.tools["start_session"]
    for caller, chain in ((Caller(f"session {pm}", pm), ["trg_a"]), (Caller("phone", device=True), [])):
        CALLER.set(caller)
        tool.run(tool.args(runtime="claude", cwd=str(tmp_path), name="helper", prompt=f"Look at this {len(chain)}"))
        new = next(s.id for s in state.directory.list() if s.name == "helper")
        assert stands(hub, new) == (chain, False)
        state.sessions.forget(new)


def test_a_run_that_starts_its_session_or_is_found_in_one(hub: Hub) -> None:
    pm, new = hub.agent("pm"), hub.agent("new")
    timer = hub.timer(pm)
    hub.at(10)
    run = hub.run(timer)
    hub.store.approved_mode = lambda *_: "default"  # type: ignore[method-assign]
    hub.engine.new.start = lambda *_: new
    hub.engine.new._start(run, hub.get(timer), StartAction(runtime="claude"), "Look at the CI")
    assert stands(hub, new) == ([timer], True)
    hub.taken()  # an older daemon took it
    assert hub.engine.metre.look(run.id) is True
    assert stands(hub, pm) == ([timer], True)


# --- the owner --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("ahead", [-1, 0, 1])
def test_the_owners_writing_is_another_value_whatever_the_clock_there_says(hub: Hub, ahead: int) -> None:
    writer, there = hub.agent("writer"), hub.app.state.directory
    off = timedelta(hours=ahead)
    hub.says(writer, owner_wrote_at=hub.clock + off)
    at(hub, writer, "trg_a")
    began = causes(hub).read(writer)
    hub.clock += timedelta(minutes=5)
    causes(hub).look(there.list())
    assert causes(hub).read(writer) == began  # the same value: nobody wrote
    hub.says(writer, owner_wrote_at=hub.clock + off)
    hub.app.state.trigger_events.look()  # as the hub does by itself
    found = causes(hub).read(writer)
    assert found is not None and (found.chain, found.direct, found.owner_at) == ([], False, hub.clock)


def test_they_are_seen_to_have_written_also_just_before_a_message(hub: Hub) -> None:
    """The hub had not looked since: what it brings is not the owner's to end."""
    pm, writer = hub.agent("pm"), hub.agent("writer")
    hub.says(writer, owner_wrote_at=hub.clock)
    hub.says(pm, owner_wrote_at=hub.clock)
    at(hub, pm, "trg_a")
    hub.clock += timedelta(minutes=5)
    hub.says(writer, owner_wrote_at=hub.clock)
    send(hub, pm, writer)
    deliver(hub)
    causes(hub).look(hub.app.state.directory.list())
    assert stands(hub, writer) == (["trg_a"], False)
    hub.says(pm, owner_wrote_at=hub.clock)  # the sender's was the owner's turn by then
    send(hub, pm, writer)
    deliver(hub)
    assert stands(hub, writer) == ([], False)


def test_a_computer_that_begins_to_say_when_is_no_writing(hub: Hub) -> None:
    writer, directory = hub.agent("writer"), hub.app.state.directory
    hub.says(writer, owner_wrote_at=None)
    at(hub, writer, "trg_a")
    hub.says(writer, owner_wrote_at=hub.clock)
    causes(hub).look(directory.list())
    assert stands(hub, writer) == (["trg_a"], True)
    hub.says(writer, owner_wrote_at=None)  # not said for a moment
    causes(hub).look(directory.list())
    assert stands(hub, writer) == (["trg_a"], True)


def test_where_nobody_says_when_a_later_turn_is_not_the_runs(hub: Hub) -> None:
    writer, loop = hub.agent("writer"), hub.app.state.trigger_events
    hub.says(writer, owner_wrote_at=None)
    timer = hub.timer(writer)
    hub.at(10)
    deliver(hub)
    loop.look()
    assert stands(hub, writer) == ([timer], True)  # its run still goes
    hub.over(timer)
    loop.finder.waits, look = True, loop.finder.look
    loop.finder.look = lambda _sessions, _now: False  # a finish there is not told yet
    loop.look()
    assert stands(hub, writer) == ([timer], True)
    loop.finder.look = look
    loop.look()
    assert stands(hub, writer) == ([timer], False)


def test_where_it_is_said_a_turn_without_a_message_stays_the_runs(hub: Hub) -> None:
    writer = hub.agent("writer")
    hub.says(writer, owner_wrote_at=hub.clock)
    at(hub, writer, "trg_a")
    hub.app.state.trigger_events.look()
    assert stands(hub, writer) == (["trg_a"], True)


def test_nothing_is_written_while_nothing_changes(hub: Hub) -> None:
    for name in ("writer", "pm"):
        hub.agent(name)
    sessions = hub.app.state.directory.list()
    causes(hub).look(sessions)
    with hub.store.db.connect() as conn:
        conn.set_trace_callback(lambda q: counted.append(q) if q.split()[0] in ("INSERT", "UPDATE", "DELETE") else None)
    counted: list[str] = []
    causes(hub).look(sessions)
    causes(hub).settle(sessions)
    with hub.store.db.connect() as conn:
        conn.set_trace_callback(None)
    assert counted == []


# --- carried, and gone -------------------------------------------------------------------------------------


def test_it_goes_on_with_a_session_that_goes_on_as_another(hub: Hub) -> None:
    writer, new = hub.agent("writer"), hub.agent("writer-2")
    hub.says(writer, owner_wrote_at=hub.clock)
    at(hub, writer, "trg_a")
    began = causes(hub).read(writer)
    hub.clock += timedelta(minutes=5)
    hub.says(new, owner_wrote_at=hub.clock)
    causes(hub).look(hub.app.state.directory.list())
    hub.store.reaim(writer, new)
    causes(hub).look([s for s in hub.app.state.directory.list() if s.id == new])
    assert causes(hub).read(new) == began


def test_one_that_is_gone_is_kept_for_thirty_days(hub: Hub) -> None:
    writer = hub.agent("writer")
    at(hub, writer, "trg_a")
    sessions = hub.app.state.directory.list()
    for days, gone in ((0, []), (29, []), (0, sessions), (2, []), (29, [])):
        hub.clock += timedelta(days=days)
        causes(hub).look(gone)
        assert stands(hub, writer) == (["trg_a"], True)
    hub.clock += timedelta(days=1)
    causes(hub).look([])
    assert causes(hub).read(writer) is None


# --- a joined computer -------------------------------------------------------------------------------------


@pytest.fixture
def attic(hub: Hub) -> Callable[[str], str]:
    """Sessions of a joined computer, as the hub lists them."""
    directory, there = hub.app.state.directory, {}
    find = directory.find
    directory.find = lambda sid: there.get(sid) or find(sid)
    like = find(hub.agent("like"))

    def add(name: str, node: str = "attic") -> str:
        there[f"{node}~{name}"] = like.model_copy(update={"id": f"{node}~{name}", "node": node, "state": "idle"})
        return f"{node}~{name}"

    return add


def test_it_tells_who_wrote_to_whom_among_its_own(hub: Hub, attic: Callable[[str], str]) -> None:
    writer, pm = attic("writer"), attic("pm")
    causes(hub)._put(pm, None, ["trg_a"], direct=True)

    async def told() -> None:
        hub.app.state.nodes.on_event("attic", "wrote_to", {"from": "pm", "to": "writer"})
        async with asyncio.timeout(5):
            while stands(hub, writer) == ([], False):
                await asyncio.sleep(0.01)

    asyncio.run(told())
    assert stands(hub, writer) == (["trg_a"], False)


def test_it_is_believed_of_its_own_alone(hub: Hub, attic: Callable[[str], str]) -> None:
    writer, pm = attic("writer"), hub.agent("pm")
    at(hub, pm, "trg_a")
    hub.app.state.directory.find(writer)
    attic("odd")
    for data in ({"from": pm, "to": "writer"}, {"from": "writer"}, {"from": 1, "to": "writer"}, None, [], "writer"):
        causes(hub).told("attic", data)
    causes(hub).told("cellar", {"from": "writer", "to": "odd"})
    assert stands(hub, writer) == ([], False) and stands(hub, "attic~odd") == ([], False)


def test_a_joined_computer_tells_its_hub_and_keeps_none(hub: Hub) -> None:
    pm, writer, state = hub.agent("pm"), hub.agent("writer"), hub.app.state
    at(hub, pm, "trg_a")
    at(hub, writer, "trg_b")
    heard: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    state.bus.subscribe("wrote_to", heard)
    for loop in (state.trigger_events, causes(hub)):
        loop.is_hub = lambda: False
    types(hub, pm, writer, "the secret words")
    types(hub, None, writer, "the owner's")
    assert heard.get_nowait() == ("wrote_to", {"from": pm, "to": writer}) and heard.empty()
    assert stands(hub, writer) == (["trg_b"], True)


def test_its_link_sends_that_and_nothing_more() -> None:
    sent: list[dict[str, Any]] = []

    class Socket:
        async def send(self, frame: str) -> None:
            sent.append(json.loads(frame))

        def __aiter__(self) -> "Socket":
            return self

        async def __anext__(self) -> str:
            await asyncio.Event().wait()
            raise StopAsyncIteration

    local = SimpleNamespace(fresh_starts=None, account_infos=list)
    api = SimpleNamespace(
        directory=SimpleNamespace(local=local), sessions=list, running=list, usage=lambda: None, plans=None,
        incidents=None, offers=None,
    )  # fmt: skip

    async def run() -> None:
        bus = EventBus()
        hello = Hello(name="attic", version="1", protocol=PROTOCOL)
        link = LinkSession(Socket(), api, None, bus, lambda: hello)  # type: ignore[arg-type]
        task = asyncio.create_task(link.run())
        try:
            async with asyncio.timeout(5):
                while not any(f.get("event") == "sessions" for f in sent):
                    await asyncio.sleep(0.01)
                bus.publish("wrote_to", {"from": "pm", "to": "writer"})
                while not any(f.get("event") == "wrote_to" for f in sent):
                    await asyncio.sleep(0.01)
        finally:
            task.cancel()

    asyncio.run(run())
    told = [f for f in sent if f.get("event") == "wrote_to"]
    assert told == [{"event": "wrote_to", "data": {"from": "pm", "to": "writer"}}]


def test_no_computer_has_to_update() -> None:
    assert EVENTS_SINCE == 18 <= PROTOCOL and OLDEST == 1


# --- a message never waits for it --------------------------------------------------------------------------


def test_whatever_goes_wrong_here_the_message_goes(hub: Hub, caplog: pytest.LogCaptureFixture) -> None:
    pm, writer, state = hub.agent("pm"), hub.agent("writer"), hub.app.state
    timer = hub.timer(writer)
    with hub.store.db.connect() as conn:
        conn.execute("DROP TABLE session_causes")
    send(hub, pm, writer, "by task")
    deliver(hub)
    types(hub, pm, writer, "by hand")
    types(hub, None, writer, "the owner's")
    hub.at(10)
    deliver(hub)
    typed = "\n".join(hub.typed(state.sessions.get(writer)))
    assert all(words in typed for words in ("by task", "by hand", "the owner's", "Look at the CI"))
    assert hub.run(timer).state is RunState.GOING and "is not kept" in caplog.text
    state.trigger_events.look()


def test_a_chain_that_cannot_be_read_holds_up_no_task(hub: Hub) -> None:
    pm, writer, state = hub.agent("pm"), hub.agent("writer"), hub.app.state
    send(hub, pm, writer, "by task")
    with hub.store.db.connect() as conn:
        conn.execute("UPDATE team_tasks SET chain = '{not'")
    deliver(hub)
    assert "by task" in "\n".join(hub.typed(state.sessions.get(writer)))


def test_a_task_keeps_its_chain(hub: Hub) -> None:
    pm, writer = hub.agent("pm"), hub.agent("writer")
    at(hub, pm, "trg_a")
    send(hub, pm, writer)
    [task] = hub.held()
    assert isinstance(task, Task) and task.chain == ["trg_a"]
    send(hub, writer, pm)
    assert hub.held()[1].chain is None
