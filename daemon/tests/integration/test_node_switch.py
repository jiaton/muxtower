"""A linked node that joins another hub: the old hub sees, says and starts nothing here any more, and the new one is
linked at once, whatever the old one does meanwhile. Real links to two hubs; `Old` is a scripted hub for what a real one
does only by bad luck (a late word, no answer)."""

import asyncio
import contextlib
import errno
import json
import os
import socket
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterator
from http import HTTPStatus
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI
from websockets.asyncio.server import ServerConnection, serve

from muxtower.app import create_app
from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.nodes import protocol
from muxtower.nodes.client import HubClient
from muxtower.nodes.store import HubStore, Joined
from tests.fakes import FakeTmux
from tests.integration.test_node_link import Running, _free_port, _settings, _until

SOON = 1.5  # a link to the new hub does not wait for the old one (its connect: 20 s, its close: 10 s)


@contextlib.contextmanager
def _hub(root: Path, name: str) -> Iterator[tuple[FastAPI, str]]:
    port = _free_port()
    app = create_app(_settings(root, name, port), tmux=FakeTmux(), run_loops=False)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    _until(lambda: server.started)
    try:
        yield app, f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(5)


@pytest.fixture
def new(tmp_path: Path) -> Iterator[tuple[FastAPI, str]]:
    with _hub(tmp_path, "new") as served:
        yield served


class Old:
    """The hub joined first: says `events` on a link, then what `say` is given; `freeze` stops it answering at all."""

    def __init__(self) -> None:
        self.port, self.links, self.heard, self.thaw = _free_port(), [], [], threading.Event()  # type: ignore[var-annotated]
        self.version = "0.0.1"
        self.busy = 0  # answers the next links 429, this many counted so far; 0: takes them
        self.loop = asyncio.new_event_loop()
        self.up = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()
        assert self.up.wait(5)

    def _serve(self) -> None:
        async def link(ws: ServerConnection) -> None:
            self.links.append(ws)
            hub = {"version": self.version, "protocol": protocol.PROTOCOL, "oldest": 1}
            await ws.send(protocol.event("hub", hub))
            await ws.send(protocol.event("plan_usage", {"enabled": True}))
            await ws.send(protocol.event("plan_approval", {"pick": "auto"}))
            with contextlib.suppress(Exception):
                async for raw in ws:
                    self.heard.append(json.loads(raw))

        def busy(ws: ServerConnection, _request: Any) -> Any:
            if not self.busy:
                return None
            self.busy += 1
            return ws.respond(HTTPStatus.TOO_MANY_REQUESTS, "later\n")

        async def up() -> None:
            async with serve(link, "127.0.0.1", self.port, subprotocols=["muxtower"], process_request=busy):  # type: ignore[list-item]
                self.up.set()
                await asyncio.Event().wait()

        self.serving = self.loop.create_task(up())
        with contextlib.suppress(asyncio.CancelledError):
            self.loop.run_until_complete(self.serving)

    @property
    def joined(self) -> Joined:
        return Joined(f"http://127.0.0.1:{self.port}", "mac", "made-up")

    def say(self, *frames: str) -> None:
        for frame in frames:
            asyncio.run_coroutine_threadsafe(self.links[-1].send(frame), self.loop).result(5)

    def close(self, code: int) -> None:
        asyncio.run_coroutine_threadsafe(self.links[-1].close(code), self.loop).result(15)

    def freeze(self) -> None:
        self.loop.call_soon_threadsafe(self.thaw.wait, 30)

    def stop(self) -> None:
        self.thaw.set()
        self.loop.call_soon_threadsafe(self.serving.cancel)


@pytest.fixture
def old() -> Iterator[Old]:
    hub = Old()
    yield hub
    hub.stop()


class Node:
    def __init__(self, root: Path) -> None:
        self.app = create_app(_settings(root, "mac", _free_port()), tmux=FakeTmux(), run_loops=False)
        self.hub: HubClient = self.app.state.hub
        self.link: Running | None = None

    def run(self, first: Joined | None = None) -> None:
        if first is not None:
            self.hub.store.save(first)
        self.link = Running(self.hub.run_loop())

    def join(self, hub: tuple[FastAPI, str]) -> str:
        name = self.hub.join(hub[1], hub[0].state.pairing.create_code(CLI_TOKEN_NAME).code).name
        assert name
        return name

    def linked(self, url: str) -> bool:
        status = self.hub.status()
        return status.connected and status.url == url

    def held(self) -> Callable[[], None]:
        """Its loop is not told of the next join, as when what the old hub says comes first; returns: now it is."""
        poke = self.hub._poke
        self.hub._poke = lambda: None  # type: ignore[method-assign]

        def go() -> None:
            self.hub._poke = poke  # type: ignore[method-assign]
            poke()

        return go


@pytest.fixture
def node(tmp_path: Path) -> Iterator[Node]:
    made = Node(tmp_path)
    yield made
    if made.link is not None:
        made.link.stop()


def _online(hub: FastAPI, name: str) -> bool:
    return any(n.name == name and n.online for n in hub.state.nodes.infos())


def _link_to(node: Node, old: Old) -> None:
    node.run(old.joined)
    _until(lambda: node.hub.plan_approval == "auto")
    assert node.hub.plan_usage is True and node.hub.updater.hub == old.version


def test_joining_another_hub_closes_the_link_to_the_one_before(
    new: tuple[FastAPI, str], node: Node, tmp_path: Path
) -> None:
    with _hub(tmp_path, "first") as first:
        node.run()
        was = node.join(first)
        _until(lambda: _online(first[0], was))
        name = node.join(new)
        _until(lambda: _online(new[0], name) and not _online(first[0], was), SOON)
        _until(lambda: node.linked(new[1]) and node.hub.hub_protocol == protocol.PROTOCOL)
        assert node.hub.error is None
        asks: list[str] = []
        for hub, called in ((first[0], "first"), (new[0], "new")):
            hub.state.mcp.tools = SimpleNamespace(get=lambda _name, called=called: asks.append(called))
        with contextlib.suppress(Exception):  # what the stand-in answers does not matter
            node.hub.team_tool("my_team", {}, None)
        assert asks == ["new"]


def test_joining_the_same_hub_again_links_under_the_new_name(new: tuple[FastAPI, str], node: Node) -> None:
    node.run()
    was = node.join(new)
    _until(lambda: _online(new[0], was))
    name = node.join(new)
    assert name != was
    _until(lambda: _online(new[0], name) and not _online(new[0], was), SOON)


def test_while_the_old_hub_never_answers_the_connect(new: tuple[FastAPI, str], node: Node) -> None:
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen()  # connected by the kernel, never answered
        node.run(Joined(f"http://127.0.0.1:{silent.getsockname()[1]}", "mac", "made-up"))
        time.sleep(0.3)
        node.join(new)
        _until(lambda: node.linked(new[1]), SOON)


def test_while_the_old_hub_never_answers_the_close(new: tuple[FastAPI, str], old: Old, node: Node) -> None:
    _link_to(node, old)
    old.freeze()
    name = node.join(new)
    _until(lambda: node.linked(new[1]) and _online(new[0], name), SOON)
    old.thaw.set()  # its link ends at last: the new one is let be
    _until(lambda: not node.hub._closing)
    assert node.linked(new[1]) and node.hub._session is not None


def test_what_the_old_hub_still_says_changes_nothing(new: tuple[FastAPI, str], old: Old, node: Node) -> None:
    asked: list[str] = []
    node.hub.api.handle = lambda method, params: asked.append(method)  # type: ignore[method-assign,assignment]
    _link_to(node, old)
    old.say(protocol.request(1, "names", {}))
    _until(lambda: asked == ["names"])  # before the join it is answered
    go = node.held()
    node.join(new)
    old.say(
        protocol.event("plan_approval", {"pick": "ask"}),
        protocol.event("hub", {"version": "0.0.2", "protocol": 3}),
        protocol.event("plan_usage", {"enabled": False}),
        protocol.request(2, "input", {"session_id": "main:1", "text": "made up"}),
    )
    time.sleep(0.3)
    assert asked == ["names"]
    assert (node.hub.plan_approval, node.hub.plan_usage, node.hub.updater.hub) == (None, None, None)
    go()
    _until(lambda: node.linked(new[1]) and node.hub.updater.hub not in (None, "0.0.1", "0.0.2"))
    assert asked == ["names"]


def test_what_the_old_hub_said_is_forgotten_before_the_new_one_is_linked(old: Old, node: Node) -> None:
    told: list[str] = []
    _link_to(node, old)
    node.hub.plan_usage_told.append(lambda: told.append("plans"))
    node.hub.plan_approval_told.append(lambda: told.append("approval"))
    node.hub.hub_changed = lambda: told.append("kept")
    node.hub.store.save(Joined(f"http://127.0.0.1:{_free_port()}", "mac", "another"))  # nobody there
    node.hub._poke()
    _until(lambda: "kept" in told)
    hub = node.hub
    assert (hub.plan_usage, hub.plan_approval, hub.updater.hub, hub.hub_protocol) == (None, None, None, None)
    assert sorted(told) == ["approval", "kept", "plans"]


def test_a_listener_that_fails_does_not_end_the_link_loop(new: tuple[FastAPI, str], old: Old, node: Node) -> None:
    def locked() -> None:
        raise sqlite3.OperationalError("database is locked")

    _link_to(node, old)
    node.hub.plan_usage_told.insert(0, locked)
    node.hub.plan_approval_told.insert(0, locked)
    told: list[str] = []
    node.hub.plan_approval_told.append(lambda: told.append("approval"))
    node.join(new)
    _until(lambda: node.linked(new[1]) and told)


def test_a_restart_forgets_nothing(old: Old, node: Node) -> None:
    told: list[str] = []
    node.hub.hub_changed = lambda: told.append("kept")
    _link_to(node, old)
    assert told == []


@pytest.mark.parametrize("code", [protocol.CLOSE_REVOKED, protocol.CLOSE_INCOMPATIBLE, 1011])
def test_however_the_old_link_ends_after_the_join_only_the_new_hub_counts(
    new: tuple[FastAPI, str], old: Old, node: Node, code: int
) -> None:
    refusals: list[str] = []
    node.hub.updater.refused = lambda: refusals.append("asked")  # type: ignore[assignment,method-assign,return-value]
    _link_to(node, old)
    go = node.held()
    node.join(new)
    old.close(code)
    _until(lambda: node.linked(new[1]), SOON)
    assert refusals == [] and node.hub.error is None
    stored = node.hub.store.load()
    assert stored is not None and stored.url == new[1]
    go()
    time.sleep(0.2)
    assert node.linked(new[1])


def test_removed_by_its_own_hub_it_still_forgets_it(old: Old, node: Node) -> None:
    told: list[str] = []
    node.hub.hub_changed = lambda: told.append("kept")
    _link_to(node, old)
    old.close(protocol.CLOSE_REVOKED)
    _until(lambda: node.hub.store.load() is None and told == ["kept"])
    assert node.hub.plan_approval is None


def test_leaving_closes_the_link_and_links_nowhere(old: Old, node: Node) -> None:
    _link_to(node, old)
    node.hub.leave()
    _until(lambda: old.links[0].close_code is not None)
    time.sleep(0.3)
    assert len(old.links) == 1 and not node.hub.connected and node.hub.status().url is None


def test_an_update_the_hub_no_longer_names_is_not_wanted(node: Node) -> None:
    hub, updater = node.hub, node.hub.updater
    joined = Joined("http://127.0.0.1:1", "mac", "made-up")
    hub.store.save(joined)
    updater.policy, updater.version, updater.hub = "always", "0.0.1", "0.0.2"
    why = hub._left(joined, "0.0.2")
    assert why() is None
    updater.hub = "0.0.3"  # it moved on during the download
    assert "0.0.2" in str(why())
    updater.hub = None  # another hub is stored, which has not said its own yet
    assert why() is not None


def test_the_stored_hub_is_only_cleared_while_it_is_still_that_one(tmp_path: Path) -> None:
    store = HubStore(tmp_path / "hub.json")
    a, b = Joined("http://a", "mac", "1"), Joined("http://b", "mac", "2")
    store.save(b)
    assert not store.clear_if(a) and store.load() == b
    assert store.clear_if(b) and store.load() is None


# --- its hub's file, unreadable for a moment ----------------------------------------------------------------------


class Unreadable:
    """While `on`, that file cannot be read, as with no file descriptor left; it is there all the same."""

    def __init__(self, path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.on, self.hits, real = False, 0, Path.read_text

        def read_text(this: Path, *args: Any, **kwargs: Any) -> str:
            if self.on and this == path:
                self.hits += 1
                raise OSError(errno.EMFILE, "Too many open files")
            return real(this, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", read_text)


def test_a_file_unreadable_as_the_link_ends_is_not_a_hub_left(
    old: Old, node: Node, monkeypatch: pytest.MonkeyPatch
) -> None:
    forgot: list[str] = []
    node.hub.hub_changed = lambda: forgot.append("kept")
    file = Unreadable(node.hub.store.path, monkeypatch)
    _link_to(node, old)
    file.on = True
    old.close(1011)
    _until(lambda: file.hits)
    time.sleep(0.3)
    file.on = False
    _until(lambda: len(old.links) == 2 and node.hub.connected, 4)
    assert forgot == []


def test_a_file_unreadable_for_a_moment_loses_no_request(old: Old, node: Node, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []
    node.hub.api.handle = lambda method, params: asked.append(method)  # type: ignore[method-assign,assignment]
    file = Unreadable(node.hub.store.path, monkeypatch)
    _link_to(node, old)
    file.on = True
    old.say(protocol.request(1, "names", {}))
    _until(lambda: asked == ["names"], 3)
    assert node.hub.status().url == old.joined.url


def test_a_file_unreadable_at_the_start_is_read_again(old: Old, node: Node, monkeypatch: pytest.MonkeyPatch) -> None:
    forgot: list[str] = []
    node.hub.hub_changed = lambda: forgot.append("kept")
    node.hub.store.save(old.joined)
    node.hub.store = HubStore(node.hub.store.path)  # a new process: it has not read it yet
    file = Unreadable(node.hub.store.path, monkeypatch)
    file.on = True
    node.run()
    _until(lambda: file.hits)
    time.sleep(0.3)
    file.on = False
    _until(lambda: node.hub.connected, 4)
    assert forgot == []  # the hub it had: nothing changed


def test_only_a_missing_file_means_no_hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "hub.json"
    a, file = Joined("http://a", "mac", "1"), Unreadable(path, monkeypatch)
    store = HubStore(path)
    assert store.load() is None
    store.save(a)
    file.on = True
    assert store.load() == a
    file.on = False
    path.write_text("{ half")
    assert store.load() == a
    store.clear()
    file.on = True  # gone, and known to be
    assert store.load() is None
    file.on = False
    store.save(a)
    path.unlink()  # by hand
    assert store.load() is None


def test_joining_answers_nothing_the_old_hub_said(new: tuple[FastAPI, str], old: Old, node: Node) -> None:
    old.version = "99.0"
    _link_to(node, old)
    go = node.held()  # the loop has not got to it yet
    said = node.hub.join(new[1], new[0].state.pairing.create_code(CLI_TOKEN_NAME).code)
    assert (said.url, said.connected, said.hub_version, said.update) == (new[1], False, None, None)
    go()
    _until(lambda: node.linked(new[1]))


@pytest.mark.parametrize("step", ["write", "fsync", "replace"])
def test_a_join_that_cannot_be_written_leaves_the_hub_it_had(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    path = tmp_path / "hub.json"
    a, b = Joined("http://a", "mac", "1"), Joined("http://b", "mac", "2")
    store = HubStore(path)
    store.save(a)
    before = path.read_bytes()

    def full(*_args: Any) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as disk:
        if step == "write":  # half of it is written, whichever way it is
            real = os.write

            def text(this: Path, data: str, *_a: Any, **_k: Any) -> None:
                this.write_bytes(data[:9].encode())
                full()

            def half(fd: int, data: bytes) -> int:
                real(fd, bytes(data)[:9])
                full()
                return 0

            disk.setattr(Path, "write_text", text)
            disk.setattr(os, "write", half)
        else:
            disk.setattr(os, step, full)
        with pytest.raises(OSError, match="No space left"):
            store.save(b)
    assert path.read_bytes() == before and [p.name for p in tmp_path.iterdir()] == ["hub.json"]
    assert store.last == a and HubStore(path).load() == a
    store.save(b)
    assert HubStore(path).load() == b


def test_the_file_with_the_token_is_never_readable_by_others(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    modes: list[int] = []
    real = os.fsync

    def fsync(fd: int) -> None:
        modes.append(stat.S_IMODE(os.fstat(fd).st_mode))
        real(fd)

    monkeypatch.setattr(os, "fsync", fsync)
    path = tmp_path / "hub.json"
    path.with_name("hub.json.part").write_text("left by a daemon killed as it wrote")
    path.with_name("hub.json.part").chmod(0o644)
    old = os.umask(0)
    try:
        for token in ("1", "2"):
            HubStore(path).save(Joined("http://a", "mac", token))
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
    finally:
        os.umask(old)
    assert modes == [0o600, 0o600] and [p.name for p in tmp_path.iterdir()] == ["hub.json"]


def test_a_damaged_file_at_the_start_says_to_join_again(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "hub.json"
    path.write_text("{ half")
    assert HubStore(path).load() is None
    assert "Cannot read which hub this node joined; join it again if this stays." in caplog.text
    assert "last read" not in caplog.text
