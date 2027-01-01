"""A fresh start that fails on a node is told on its hub, whatever the link does meanwhile: over a real WebSocket,
between a hub that runs and a node's own client. The owner gets a push, the teammate who asked a task."""

import asyncio
import json
import logging
import sqlite3
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI

from muxtower.errors import Conflict, Unavailable
from muxtower.nodes import protocol, routes
from muxtower.nodes import session as link_session
from muxtower.nodes.store import Joined
from tests.fakes import FakeTmux
from tests.test_fresh_start import Clock, _launch

ENDED = "it ended before its handover"
NO_SIGNAL = "it did not show a new conversation in time"


async def until(true: Callable[[], Any], what: str = "", seconds: float = 8.0) -> None:
    for _ in range(int(seconds / 0.02)):
        if true():
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"never: {what}")


class World:
    """A hub with a teammate on it, and a node joined to it with one session, idle."""

    def __init__(self, make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> None:
        self.hub_clock, self.clock = Clock(), Clock()
        self.clock.now += timedelta(hours=5)  # the two machines' clocks need not agree
        self.make_app, self.tmux, self.tmp_path = make_app, tmux, tmp_path
        self.node = make_app(state_dir=tmp_path / "node")
        self.sid, self.pane, _ = _launch(self.node, tmux, tmp_path, self.clock)
        self.hub = make_app(state_dir=tmp_path / "hub")
        self.me, _, _ = _launch(self.hub, tmux, tmp_path, self.hub_clock)
        self.name, self.token = self.hub.state.nodes.claim("build-box")
        self.listed = f"{self.name}~{self.sid}"
        self.starts = self.node.state.sessions.fresh_starts
        self.pushes = self.pushed(self.hub)
        self.frames: list[tuple[str, Any]] = []  # what the node told and asked the hub, in order

    @staticmethod
    def pushed(app: FastAPI) -> list[tuple[str, str]]:
        found: list[tuple[str, str]] = []

        def to_all(_kind: str, title: str, body: str, **_: Any) -> int:
            found.append((title, body))
            return 1

        app.state.push._to_all = to_all
        return found

    def ask(self, app: FastAPI | None = None, sender: str | None = "me") -> None:
        """A teammate on the hub has it started fresh."""
        by = self.me if sender == "me" else sender
        (app or self.hub).state.directory.fresh_start(self.listed, False, sender=by)
        self.pane.sent.clear()

    def fail(self) -> None:
        """No new conversation shows in time."""
        self.pass_time(31)
        self.starts.tick()
        assert self.starts.repo.list() == []

    def pass_time(self, seconds: float) -> None:
        self.clock.advance(seconds)
        self.hub_clock.advance(seconds)

    def tasks(self) -> list[Any]:
        return list(self.hub.state.team_tasks.repo.held())

    def kept(self) -> int:
        with self.starts.repo.db.connect() as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'fresh_failures'").fetchone():
                return 0
            return int(conn.execute("SELECT count(*) FROM fresh_failures").fetchone()[0])

    @asynccontextmanager
    async def serving(self, app: FastAPI | None = None, port: int = 0) -> AsyncIterator[int]:
        app = app or self.hub
        config = uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", log_level="error", ws="websockets")
        server = uvicorn.Server(config)
        server.install_signal_handlers = lambda: None  # type: ignore[attr-defined]
        running = asyncio.create_task(server.serve())
        pushing = asyncio.create_task(app.state.push.run_loop(app.state.bus))
        try:
            await until(lambda: server.started, "the hub runs")
            yield int(server.servers[0].sockets[0].getsockname()[1])
        finally:
            for node in app.state.nodes.all().values():
                if node.link is not None:
                    node.link.close()
            server.should_exit = server.force_exit = True
            await running
            pushing.cancel()

    @asynccontextmanager
    async def linked(self, port: int, name: str | None = None, token: str | None = None) -> AsyncIterator[Any]:
        client = self.node.state.hub
        client.store.save(Joined(url=f"http://127.0.0.1:{port}", name=name or self.name, token=token or self.token))
        loop = asyncio.create_task(client.run_loop())
        try:
            await until(lambda: client.connected, "linked")
            yield client
        finally:
            loop.cancel()
            await asyncio.gather(loop, return_exceptions=True)


@pytest.fixture
def world(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[World]:
    monkeypatch.setattr(link_session, "RESEND_SECONDS", 0.2)
    monkeypatch.setattr(link_session, "DEBOUNCE_SECONDS", 0.01)
    found = World(make_app, tmux, tmp_path)
    real_event, real_request = protocol.event, protocol.request

    def event(kind: str, data: Any) -> str:
        found.frames.append((kind, data))
        return real_event(kind, data)

    def request(request_id: int, method: str, params: dict[str, Any]) -> str:
        found.frames.append((method, params))
        return real_request(request_id, method, params)

    monkeypatch.setattr(protocol, "event", event)
    monkeypatch.setattr(protocol, "request", request)
    yield found


async def asked_while_linked(world: World, port: int) -> None:
    async with world.linked(port):
        # For the hub too: a session it knows from a link before is listed also while its node is offline.
        node = world.hub.state.nodes.node(world.name)
        await until(lambda: node.online and world.hub.state.directory.find(world.listed), "listed")
        await asyncio.to_thread(world.ask)


async def told_once(world: World) -> str:
    """One push, one task, nothing kept; and none more after a few further reports. The task's words."""
    await until(lambda: world.pushes and world.tasks() and not world.kept(), "told")
    await asyncio.sleep(0.6)
    [(title, body)], [task] = world.pushes, world.tasks()
    assert title.startswith("Fresh start: ") and task.to_id == world.me and world.listed in task.text
    assert body in task.text and world.kept() == 0
    return body


async def test_with_the_link_up_it_is_told(world: World) -> None:
    async with world.serving() as port, world.linked(port):
        await until(lambda: world.hub.state.directory.find(world.listed), "listed")
        await asyncio.to_thread(world.ask)
        await asyncio.to_thread(world.fail)
        said = await told_once(world)
        assert said.startswith(NO_SIGNAL) and "ago" not in said


async def test_while_the_link_is_down_it_waits_for_it(world: World) -> None:
    async with world.serving() as port:
        await asked_while_linked(world, port)
        await asyncio.to_thread(world.fail)
        assert world.pushes == []
        async with world.linked(port):
            assert (await told_once(world)).startswith(NO_SIGNAL)


async def test_a_node_off_for_two_hours_mid_way_still_tells_who_asked_and_how_long_ago(world: World) -> None:
    async with world.serving() as port:
        await asked_while_linked(world, port)
        world.pass_time(31)
        await asyncio.to_thread(world.starts.settle)  # as it starts again
        world.pass_time(7200)
        async with world.linked(port):
            assert "(2 h ago)" in await told_once(world)


@pytest.mark.parametrize("step", [1, 15])
async def test_a_node_whose_clock_was_put_forward_meanwhile_still_tells_who_asked(world: World, step: int) -> None:
    async with world.serving() as port:
        await asked_while_linked(world, port)
        world.pass_time(31)
        await asyncio.to_thread(world.starts.settle)
        world.clock.advance(step)  # its own alone: set right between the typing and the telling
        world.pass_time(7200)
        async with world.linked(port):
            assert "(2 h ago)" in await told_once(world)


async def test_a_minutes_old_one_says_so(world: World) -> None:
    async with world.serving() as port:
        await asked_while_linked(world, port)
        await asyncio.to_thread(world.fail)
        world.pass_time(12 * 60)
        async with world.linked(port):
            assert "(12 min ago)" in await told_once(world)


async def test_the_words_go_out_only_after_a_report_made_since_the_failure(world: World) -> None:
    async with world.serving() as port:
        await asked_while_linked(world, port)
        await asyncio.to_thread(world.fail)
        world.frames.clear()
        async with world.linked(port):
            await told_once(world)
    kinds = [kind for kind, _ in world.frames]
    assert "sessions" in kinds[: kinds.index("fresh_start_failed")]


async def test_a_link_dead_and_not_noticed_loses_nothing(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The hub never sees the frame; and where it did, but its answer was lost, it is told once all the same."""
    real, answers = routes._reply, []

    async def deaf(ws: Any, tools: Any, name: str, frame: dict[str, Any], version: int) -> None:
        if frame["method"] == "fresh_start_failed" and len(answers) < 2:
            answers.append(frame["params"]["id"])
            if len(answers) == 2:  # handled, and the answer lost

                async def lost(_text: str) -> None: ...

                await real(SimpleNamespace(app=ws.app, send_text=lost), tools, name, frame, version)  # type: ignore[arg-type]
            await ws.close()
            return
        await real(ws, tools, name, frame, version)

    monkeypatch.setattr(routes, "_reply", deaf)
    async with world.serving() as port, world.linked(port) as client:
        await until(lambda: world.hub.state.directory.find(world.listed), "listed")
        await asyncio.to_thread(world.ask)
        await asyncio.to_thread(world.fail)
        for n in (1, 2):
            await until(lambda n=n: len(answers) >= n and not client.connected, "cut")
            client._wake.set()
        await told_once(world)
    assert len(answers) == 2 and answers[0] == answers[1]


async def test_a_resend_while_the_first_is_handled_is_one_push_and_one_task(world: World) -> None:
    async with world.serving() as port:
        await asked_while_linked(world, port)
        await asyncio.to_thread(world.fail)
        bounce, asked = world.hub.state.team_tasks.bounce, []

        def slow(to_id: str, text: str) -> None:
            asked.append(to_id)
            time.sleep(0.5)
            bounce(to_id, text)

        world.hub.state.team_tasks.bounce = slow
        async with world.linked(port) as client:
            await until(lambda: asked, "the first is handled")
            await client._session.ws.close()
            await until(lambda: not client.connected, "cut")
            client._wake.set()
            await told_once(world)
        assert asked == [world.me]


async def test_one_the_hub_failed_to_handle_is_taken_the_next_time(world: World) -> None:
    async with world.serving() as port:
        await asked_while_linked(world, port)
        await asyncio.to_thread(world.fail)
        bounce, tries = world.hub.state.team_tasks.bounce, []

        def once(to_id: str, text: str) -> None:
            tries.append(to_id)
            if len(tries) == 1:
                raise RuntimeError("made-up failure")
            bounce(to_id, text)

        world.hub.state.team_tasks.bounce = once
        async with world.linked(port):
            await told_once(world)
        assert tries == [world.me] * 2  # who asked is not forgotten by the first


async def test_the_task_is_there_when_the_hub_has_answered(world: World) -> None:
    """A hub stopped right then has lost the push at most."""
    async with world.serving() as port:
        await asked_while_linked(world, port)
        await asyncio.to_thread(world.fail)
        at_delete: list[int] = []
        failures = world.starts.failures
        delete = failures.delete

        def deleted(failure_id: str) -> None:
            at_delete.append(len(world.tasks()))
            delete(failure_id)

        failures.delete = deleted
        async with world.linked(port):
            await told_once(world)
        assert at_delete == [1]


# --- who asked --------------------------------------------------------------------------------------------------------


async def test_a_reply_lost_after_twenty_seconds_still_tells_who_asked(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The start is typed before the hub gives up waiting: the request came first all the same."""
    async with world.serving() as port, world.linked(port):
        await until(lambda: world.hub.state.directory.find(world.listed), "listed")
        source = world.hub.state.directory.source_of(world.listed)
        real = source.fresh_start

        def lost(*args: Any, **kw: Any) -> str:
            real(*args, **kw)
            world.pass_time(20)
            raise Unavailable("no answer in time")

        monkeypatch.setattr(source, "fresh_start", lost)
        with pytest.raises(Unavailable):
            await asyncio.to_thread(world.ask)
        await asyncio.to_thread(world.fail)
        await told_once(world)


async def test_a_refused_request_leaves_the_one_under_way_its_requester(world: World) -> None:
    async with world.serving() as port, world.linked(port):
        await until(lambda: world.hub.state.directory.find(world.listed), "listed")
        await asyncio.to_thread(world.ask)
        world.pass_time(5)
        with pytest.raises(Conflict):
            await asyncio.to_thread(world.ask, None, "another")
        await asyncio.to_thread(world.fail)
        await told_once(world)


async def test_a_newer_request_is_neither_told_of_an_older_failure_nor_used_up(world: World) -> None:
    async with world.serving() as port:
        await asked_while_linked(world, port)
        await asyncio.to_thread(world.fail)
        world.pass_time(60)
        world.hub.state.directory.fresh_sender(world.listed, "newer", world.hub_clock())
        async with world.linked(port):
            await until(lambda: world.pushes and not world.kept(), "told")
        assert world.tasks() == []
        repo = world.hub.state.sessions.fresh_starts.repo
        assert repo.take_sender(world.listed, world.hub_clock(), world.hub_clock()) == "newer"


async def test_the_hubs_own_sessions_go_by_the_same_rule(world: World) -> None:
    hub, starts = world.hub, world.hub.state.sessions.fresh_starts
    pushing = asyncio.create_task(hub.state.push.run_loop(hub.state.bus))
    await asyncio.sleep(0)
    other, _, _ = await asyncio.to_thread(_launch, hub, world.tmux, world.tmp_path, world.hub_clock)
    await asyncio.to_thread(hub.state.directory.fresh_start, other, False, sender=world.me)
    world.hub_clock.advance(31)
    await asyncio.to_thread(starts.tick)
    await until(lambda: world.tasks() and world.pushes, "told")
    [task] = world.tasks()
    assert task.to_id == world.me and world.pushes[0][1] in task.text
    # An owner's own later start, asked at the terminal's daemon: whose earlier request that was hears nothing.
    hub.state.directory.fresh_sender(other, "earlier", world.hub_clock())
    world.hub_clock.advance(120)
    starts.start(other, "a made-up handover")
    world.hub_clock.advance(31)
    await asyncio.to_thread(starts.tick)
    await until(lambda: len(world.pushes) == 2, "the owner is told")
    assert len(world.tasks()) == 1
    pushing.cancel()


# --- the session ------------------------------------------------------------------------------------------------------


async def test_who_asked_is_told_though_the_session_is_gone(world: World) -> None:
    async with world.serving() as port:
        await asked_while_linked(world, port)
        world.node.state.sessions.repo.delete(world.sid)
        await asyncio.to_thread(world.starts.tick)
        async with world.linked(port):
            await until(lambda: world.pushes and world.tasks() and not world.kept(), "told")
        [(title, body)], [task] = world.pushes, world.tasks()
        assert title == "Fresh start: a session on build-box" and ENDED in body and task.to_id == world.me


async def test_a_copy_the_hub_hides_is_answered_once(world: World) -> None:
    async with world.serving() as port:
        await asked_while_linked(world, port)
        await asyncio.to_thread(world.fail)
        world.hub.state.nodes.listed_as = lambda _node, _session: None
        world.frames.clear()
        async with world.linked(port):
            await told_once(world)
        assert [kind for kind, _ in world.frames].count("fresh_start_failed") == 1


# --- which hub --------------------------------------------------------------------------------------------------------


async def test_a_hub_from_before_is_sent_the_event(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(protocol, "HUB_METHODS", protocol.HUB_METHODS - {"fresh_start_failed"})
    async with world.serving() as port:
        await asked_while_linked(world, port)
        await asyncio.to_thread(world.fail)
        async with world.linked(port):
            await told_once(world)


async def test_a_hub_that_answers_no_requests_is_sent_the_event_at_once(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    event = protocol.event

    def first_protocol(kind: str, data: Any) -> str:
        return event(kind, {"version": "0.0.1", "protocol": 1} if kind == "hub" else data)

    monkeypatch.setattr(protocol, "event", first_protocol)
    async with world.serving() as port:
        await asked_while_linked(world, port)
        await asyncio.to_thread(world.fail)
        world.frames.clear()
        async with world.linked(port):
            await told_once(world)
        [told] = [data for kind, data in world.frames if kind == "fresh_start_failed"]
        assert set(told) == {"session_id", "why"}


async def test_what_is_kept_for_one_hub_goes_to_no_other(world: World) -> None:
    async with world.serving() as port:
        client = world.node.state.hub
        for forget in ("left", "revoked", "joined another"):
            await asked_while_linked(world, port)
            await asyncio.to_thread(world.fail)
            assert world.kept() == 1, forget
            if forget == "left":
                await asyncio.to_thread(client.leave)
            elif forget == "revoked":
                client.store.save(Joined(url=f"http://127.0.0.1:{port}", name=world.name, token="made-up"))
                loop = asyncio.create_task(client.run_loop())
                await until(lambda: client.store.load() is None, "revoked")
                loop.cancel()
                await asyncio.gather(loop, return_exceptions=True)
            else:
                _, _ = world.hub.state.tokens.create("a phone")
                code = world.hub.state.pairing.create_code("a phone").code
                await asyncio.to_thread(client.join, f"http://127.0.0.1:{port}", code)
            assert world.kept() == 0, forget
            world.hub.state.sessions.fresh_starts.repo.remember_sender(world.listed, None, world.hub_clock())
        assert world.pushes == [] and world.tasks() == []


@pytest.mark.parametrize("path", ["left", "revoked", "joined another"])
async def test_a_failure_to_forget_what_was_kept_never_breaks_the_link(
    world: World, path: str, caplog: pytest.LogCaptureFixture
) -> None:
    client = world.node.state.hub

    def locked() -> None:
        raise sqlite3.OperationalError("database is locked")

    client.hub_changed = locked
    async with world.serving() as port:
        url = f"http://127.0.0.1:{port}"
        if path == "revoked":
            client.store.save(Joined(url=url, name=world.name, token="made-up"))
            loop = asyncio.create_task(client.run_loop())
            try:
                await until(lambda: client.store.load() is None, "revoked")
                await asyncio.sleep(0.2)
                assert not loop.done()
                client.store.save(Joined(url=url, name=world.name, token=world.token))
                client._poke()
                await until(lambda: client.connected, "linked again by the same loop")
            finally:
                loop.cancel()
                await asyncio.gather(loop, return_exceptions=True)
        elif path == "left":
            async with world.linked(port):
                await asyncio.to_thread(client.leave)
                await until(lambda: not client.connected, "no longer linked to the hub it left")
        else:
            world.hub.state.tokens.create("a phone")
            code = world.hub.state.pairing.create_code("a phone").code
            loop = asyncio.create_task(client.run_loop())
            try:
                await asyncio.to_thread(client.join, url, code)
                await until(lambda: client.connected, "linked to the hub it joined")
            finally:
                loop.cancel()
                await asyncio.gather(loop, return_exceptions=True)
    assert "database is locked" in caplog.text


def test_a_daemon_of_no_hub_keeps_none(world: World) -> None:
    told: list[Any] = []
    world.starts.publish = lambda topic, payload: told.append(topic)
    world.starts.start(world.sid, "a made-up handover")
    world.fail()
    assert world.kept() == 0 and f"fresh_start_failed:{world.sid}" in told


async def test_a_nodes_own_device_gets_its_push_and_the_hubs_gets_one(world: World) -> None:
    own = world.pushed(world.node)
    pushing = asyncio.create_task(world.node.state.push.run_loop(world.node.state.bus))
    async with world.serving() as port, world.linked(port):
        await until(lambda: world.hub.state.directory.find(world.listed), "listed")
        await asyncio.to_thread(world.ask)
        await asyncio.to_thread(world.fail)
        await told_once(world)
    pushing.cancel()
    assert len(own) == 1


# --- several, and old ones --------------------------------------------------------------------------------------------


async def test_one_that_cannot_be_taken_holds_up_no_other(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    async with world.serving() as port:
        await asked_while_linked(world, port)
        await asyncio.to_thread(world.fail)
        with world.starts.repo.db.connect() as conn:
            conn.execute(
                "INSERT INTO fresh_failures SELECT 'bad', '', why, typed_at, '2026-01-01T00:00:00+00:00' "
                "FROM fresh_failures"
            )
        world.starts.failures.keep_for = timedelta(days=3650)
        async with world.linked(port):
            await until(lambda: world.pushes and world.tasks() and world.kept() == 1, "the other is told")
        order = [data["session_id"] for kind, data in world.frames if kind == "fresh_start_failed"]
        assert order[:2] == ["", world.sid]  # the oldest first


async def test_a_week_old_one_is_let_go_and_logged(world: World, caplog: pytest.LogCaptureFixture) -> None:
    async with world.serving() as port:
        await asked_while_linked(world, port)
        await asyncio.to_thread(world.fail)
        world.pass_time(8 * 86_400)
        with caplog.at_level(logging.WARNING):
            async with world.linked(port):
                await until(lambda: not world.kept(), "let go")
        assert world.pushes == [] and world.sid in caplog.text and "never told" in caplog.text


@pytest.mark.parametrize(
    "bad",
    [
        {"id": 7}, {"id": ""}, {"id": "x" * 200}, {"session_id": None}, {"session_id": ""}, {"why": None},
        {"started_ago": "1"}, {"started_ago": True}, {"failed_ago": float("nan")}, {"failed_ago": None},
    ],
)  # fmt: skip
async def test_the_hub_takes_only_what_is_well_formed(world: World, bad: dict[str, Any]) -> None:
    good = {"id": "a1", "session_id": world.sid, "why": "w" * 900, "started_ago": 40.0, "failed_ago": -3.0}
    take = world.hub.state.fresh_failures.take
    with pytest.raises(Exception, match="fresh start"):
        take(world.name, good | bad)
    seen: list[Any] = []
    world.hub.state.fresh_failures.publish = lambda _topic, payload: seen.append(payload)
    now = datetime.fromisoformat(world.hub_clock().isoformat())
    assert take(world.name, good | {"node": "another"}) == {"taken": True}
    [failed] = seen
    assert len(failed.why) == 300 and failed.failed == now and failed.started == now - timedelta(seconds=40)
    assert json.loads(json.dumps(take(world.name, good))) == {"taken": True} and len(seen) == 1
