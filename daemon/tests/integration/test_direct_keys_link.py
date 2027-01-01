"""The keys of one joining, over real links: they go when the hub removes this computer, now or once it is back, and
stay through everything that is no removal. Two apps, or `Old`, a scripted hub for what a real one does only by bad
luck."""

import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict
from muxtower.nodes import protocol
from muxtower.nodes.client import HubClient
from muxtower.nodes.direct import token_name
from muxtower.nodes.direct_keys import joining_of
from muxtower.nodes.store import HubStore
from tests.integration.test_node_link import _until
from tests.integration.test_node_switch import Node, Old, Unreadable, _hub, _online
from tests.test_connection_ends import alive, bearer, closed, opened

PHONE = token_name("phone")


@pytest.fixture
def old() -> Iterator[Old]:
    hub = Old()
    yield hub
    hub.stop()


@pytest.fixture
def node(tmp_path: Path) -> Iterator[Node]:
    made = Node(tmp_path)
    yield made
    if made.link is not None:
        made.link.stop()


@pytest.fixture
def hub(tmp_path: Path) -> Iterator[tuple[FastAPI, str]]:
    with _hub(tmp_path, "first") as served:
        yield served


def names(node: Node) -> list[str]:
    return sorted(t.name for t in node.app.state.tokens.list())


def device(app: FastAPI, name: str) -> str:
    token: str = app.state.tokens.create(name)[1]
    return token


def linked(node: Node, old: Old) -> str:
    """Linked to `old`, with the phone's key and a laptop paired here: the key."""
    node.run(old.joined)
    _until(lambda: node.hub.connected and node.hub.keys.noted() == joining_of(old.joined))
    device(node.app, "laptop")
    return node.hub.keys.mint(PHONE, joining_of(old.joined))


def key_from(hub: tuple[FastAPI, str], name: str, phone: str) -> str:
    """As the app asks for it: at its hub, which asks the computer over its link."""
    with httpx.Client(base_url=hub[1], headers=bearer(phone), timeout=10) as client:
        assert client.patch(f"/v1/nodes/{name}", json={"direct_url": "https://build-box.example"}).status_code == 204
        (found,) = client.post("/v1/nodes/direct").json()
    assert found["node"] == name
    return str(found["token"])


@pytest.mark.parametrize("away", [False, True], ids=["online", "away, and back later"])
def test_removing_a_computer_ends_the_connections_open_on_it(hub: tuple[FastAPI, str], node: Node, away: bool) -> None:
    phone = device(hub[0], "phone")
    node.run()
    name = node.join(hub)
    _until(lambda: _online(hub[0], name))
    key, laptop = key_from(hub, name, phone), device(node.app, "laptop")
    here, there = TestClient(node.app), TestClient(hub[0])
    with opened(there, phone) as page, opened(here, key) as direct, opened(here, laptop) as own:
        if away:
            assert node.link is not None
            node.link.stop()
            _until(lambda: not _online(hub[0], name))
            hub[0].state.tokens.revoke("phone")  # owed to the computer, and forgotten with it
            hub[0].state.direct.revoke("phone")
            phone = device(hub[0], "phone")
        hub[0].state.nodes.revoke(name)
        if away:
            alive(direct)  # nothing can tell it yet
            node.run()
        _until(lambda: node.hub.store.load() is None and names(node) == ["laptop"])
        assert closed(direct) == 4401
        alive(own)
        if not away:
            alive(page)  # a page open on the hub goes on: only that computer's sessions leave its list
    assert here.get("/v1/sessions", headers=bearer(key)).status_code == 401
    assert here.get("/v1/sessions", headers=bearer(laptop)).status_code == 200
    again = node.join(hub)  # with a new code
    _until(lambda: _online(hub[0], again))
    new = key_from(hub, again, phone)
    assert here.get("/v1/me", headers=bearer(new)).status_code == 200
    assert here.get("/v1/me", headers=bearer(key)).status_code == 401


def test_joining_another_hub_ends_the_keys_before_the_new_link(
    hub: tuple[FastAPI, str], old: Old, node: Node, monkeypatch: pytest.MonkeyPatch
) -> None:
    linked(node, old)
    at_link: list[list[str]] = []
    take = hub[0].state.nodes.take
    monkeypatch.setattr(hub[0].state.nodes, "take", lambda *args: at_link.append(names(node)) or take(*args))
    node.join(hub)
    assert names(node) == ["laptop"]  # when it answers
    _until(lambda: node.linked(hub[1]))
    _until(lambda: at_link)
    assert at_link[0] == ["laptop"]


@pytest.mark.parametrize("code", [protocol.CLOSE_INCOMPATIBLE, 1000, 1011, 1012])
def test_a_link_that_ends_is_no_removal(old: Old, node: Node, code: int) -> None:
    """Too old for its hub (4400), replaced by another link (1000), failed, a hub restarting (1012)."""
    key = linked(node, old)
    here = TestClient(node.app)
    with opened(here, key) as direct:
        links = len(old.links)
        old.close(code)
        _until(lambda: len(old.links) > links and node.hub.connected)
        alive(direct)
    assert names(node) == [PHONE, "laptop"]


def test_too_many_wrong_tokens_at_the_hub_is_no_removal(old: Old, node: Node) -> None:
    linked(node, old)
    old.busy = 1
    old.close(1011)
    _until(lambda: old.busy > 1 and node.hub.error == "the hub answered 429")
    assert names(node) == [PHONE, "laptop"] and node.hub.store.load() == old.joined


def test_no_link_until_the_keys_of_another_joining_are_gone(
    old: Old, node: Node, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    device(node.app, PHONE)  # from before there was a note
    monkeypatch.setattr(HubClient, "_jittered", staticmethod(lambda _backoff: 0.05))
    write, locked, tries = node.hub.keys.note.write, [True], []

    def writes(joining: str) -> None:
        tries.append(joining)
        if locked[0]:
            raise sqlite3.OperationalError("database is locked")
        write(joining)

    monkeypatch.setattr(node.hub.keys.note, "write", writes)
    node.run(old.joined)
    _until(lambda: len(tries) >= 3)
    assert old.links == [] and names(node) == [PHONE]
    assert "database is locked" in str(node.hub.status().error)
    assert caplog.text.count("trying again: database is locked") == 1
    locked[0] = False
    _until(lambda: node.hub.connected)
    assert names(node) == [] and node.hub.error is None


def test_with_no_hub_it_is_tried_again_too(node: Node, monkeypatch: pytest.MonkeyPatch) -> None:
    device(node.app, PHONE)
    monkeypatch.setattr(HubClient, "_jittered", staticmethod(lambda _backoff: 0.05))
    write, tries = node.hub.keys.note.write, []

    def writes(joining: str) -> None:
        tries.append(joining)
        if len(tries) < 3:
            raise sqlite3.OperationalError("database is locked")
        write(joining)

    monkeypatch.setattr(node.hub.keys.note, "write", writes)
    node.run()
    _until(lambda: names(node) == [])
    assert len(tries) == 3


def test_a_hub_not_readable_at_the_start_ends_nothing(old: Old, node: Node, monkeypatch: pytest.MonkeyPatch) -> None:
    node.hub.store.save(old.joined)
    node.hub.keys.settle()
    device(node.app, PHONE)
    node.hub.store = node.hub.keys.store = HubStore(node.hub.store.path)  # a new process
    file = Unreadable(node.hub.store.path, monkeypatch)
    file.on = True
    node.run()
    _until(lambda: file.hits)
    time.sleep(0.3)
    assert names(node) == [PHONE] and old.links == []
    file.on = False
    _until(lambda: node.hub.connected, 4)
    assert names(node) == [PHONE]


def test_a_key_asked_for_over_a_link_is_for_its_joining(
    hub: tuple[FastAPI, str], old: Old, node: Node, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also one still being made as another hub is stored: a link that is dropped stops no thread at work."""
    linked(node, old)
    tablet = token_name("tablet")
    old.say(protocol.request(1, "mint_token", {"name": tablet}))
    made = _until(lambda: next((f for f in old.heard if f.get("id") == 1), None))["result"]
    assert TestClient(node.app).get("/v1/me", headers=bearer(made)).status_code == 200

    mint, at_work, go_on, ended = node.hub.api.mint_token, threading.Event(), threading.Event(), []

    def slowly(name: str, joining: str) -> str:
        at_work.set()
        assert go_on.wait(10)
        try:
            return mint(name, joining)
        except Conflict as refused:
            ended.append(refused)
            raise

    monkeypatch.setattr(node.hub.api, "mint_token", slowly)
    old.say(protocol.request(2, "mint_token", {"name": tablet}))
    assert at_work.wait(10)
    node.join(hub)
    _until(lambda: node.linked(hub[1]))
    go_on.set()
    _until(lambda: ended)
    assert names(node) == ["laptop"]
