"""Reaching nodes without the hub: each node's https address (reported, or the owner's), a device token
each node makes for the hub's device over the link, revoked with that device (when a node is away: once it
is back), and a node that answers the hub's app across origins, also from a tailnet's private addresses."""

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Invalid
from muxtower.infra.bus import EventBus
from muxtower.infra.db import Database
from muxtower.nodes.direct import DirectAccess, app_origins, token_name, usable
from muxtower.nodes.direct_keys import NO_HUB
from muxtower.nodes.hub import Nodes
from muxtower.nodes.protocol import PROTOCOL, Hello
from muxtower.nodes.repository import SqliteNodeRepository


class FakeLink:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.closed = False

    async def call(self, method: str, params: dict[str, Any], timeout: float) -> Any:
        self.calls.append((method, params))
        return None

    async def notify(self, method: str, params: dict[str, Any]) -> None:
        pass

    def close(self, code: int = 1000) -> None:
        self.closed = True


def _nodes(tmp_path: Path) -> Nodes:
    db = Database(tmp_path / "hub.db")
    db.migrate()
    nodes = Nodes(SqliteNodeRepository(db), EventBus())
    nodes.claim("mac")
    return nodes


def _hello(url: str | None) -> Hello:
    return Hello(protocol=PROTOCOL, name="mac", version="9", url=url)


def test_only_https_addresses_are_used() -> None:
    assert usable("https://mac.tailnet.ts.net/") == "https://mac.tailnet.ts.net"
    assert usable("http://10.0.0.5:8731") is None  # an https page cannot reach it
    assert usable(None) is None and usable("mac") is None


def test_the_node_says_where_it_is_and_the_owner_may_say_better(tmp_path: Path) -> None:
    nodes = _nodes(tmp_path)
    asyncio.run(nodes.attach("mac", FakeLink(), _hello("https://mac.tailnet.ts.net")))  # type: ignore[arg-type]
    direct = DirectAccess(nodes, lambda *_: None)
    (info,) = nodes.infos()
    assert info.reported_url == "https://mac.tailnet.ts.net" and info.direct_url is None
    assert direct.url_of(nodes.node("mac").record) == "https://mac.tailnet.ts.net"
    with pytest.raises(Invalid):
        direct.set_url("mac", "http://mac.local:8731")
    direct.set_url("mac", "https://mac.example.org")
    assert direct.url_of(nodes.node("mac").record) == "https://mac.example.org"  # the owner's, over the reported


def test_tokens_are_made_on_each_node_and_revoked_with_the_device_also_when_away(tmp_path: Path) -> None:
    nodes = _nodes(tmp_path)
    link = FakeLink()
    asyncio.run(nodes.attach("mac", link, _hello("https://mac.tailnet.ts.net")))  # type: ignore[arg-type]
    asked: list[tuple[str, str, dict[str, Any]]] = []

    def call(name: str, method: str, params: dict[str, Any]) -> Any:
        asked.append((name, method, params))
        return "mxt_direct" if method == "mint_token" else None

    direct = DirectAccess(nodes, call)
    (found,) = direct.tokens("Pixel", lambda: True)
    assert (found.node, found.url, found.token) == ("mac", "https://mac.tailnet.ts.net", "mxt_direct")
    assert asked[-1] == ("mac", "mint_token", {"name": token_name("Pixel")})

    direct.revoke("Pixel")  # online: at once
    assert asked[-1] == ("mac", "revoke_token", {"name": token_name("Pixel")})
    assert nodes.repo.revocations("mac") == ()

    nodes.detach("mac", link)  # away now
    direct.revoke("Phone")
    assert nodes.repo.revocations("mac") == (token_name("Phone"),)  # owed
    again = FakeLink()
    asyncio.run(nodes.attach("mac", again, _hello(None)))  # type: ignore[arg-type]
    assert ("revoke_token", {"name": token_name("Phone")}) in again.calls  # paid on reconnect
    assert nodes.repo.revocations("mac") == ()


def test_a_node_makes_only_direct_tokens_and_a_new_one_replaces_the_last(app: FastAPI) -> None:
    api = app.state.hub.api
    app.state.hub.keys.settle()
    first = api.mint_token(token_name("Pixel"), NO_HUB)
    second = api.mint_token(token_name("Pixel"), NO_HUB)
    assert app.state.tokens.verify(second, guessable=True) and not app.state.tokens.verify(first, guessable=True)
    client = TestClient(app)
    code = client.post("/v1/pair/codes", headers={"Authorization": f"Bearer {second}"}).json()["code"]
    api.handle("revoke_token", {"name": token_name("Pixel")})
    assert not app.state.tokens.verify(second, guessable=True)
    # The codes it made on this node go with it.
    assert client.post("/v1/pair/claim", json={"code": code, "device_name": "new"}).status_code == 401
    with pytest.raises(Invalid):
        api.mint_token("Pixel", NO_HUB)  # never a token named like another device's
    with pytest.raises(Invalid):
        api.handle("revoke_token", {"name": "phone"})


def test_a_device_revoked_as_its_keys_are_made_keeps_none(app: FastAPI, tmp_path: Path) -> None:
    """Revoked between two nodes' answers: what the first node was told is asked once more of both."""
    nodes = _nodes(tmp_path)
    nodes.claim("nas")
    for name in ("mac", "nas"):
        asyncio.run(nodes.attach(name, FakeLink(), _hello(f"https://{name}.example")))  # type: ignore[arg-type]
    made: dict[str, set[str]] = {"mac": set(), "nas": set()}
    device, _ = app.state.tokens.create("phone")

    def call(node: str, method: str, params: dict[str, Any]) -> Any:
        if method == "revoke_token":
            made[node].discard(params["name"])
            return None
        if node == "nas":  # the last one: the owner revokes the phone before it answers
            app.state.tokens.revoke("phone")
            direct.revoke("phone")
        made[node].add(params["name"])
        return "mxt_made-up"

    direct = DirectAccess(nodes, call)
    assert direct.tokens("phone", lambda: app.state.tokens.still(device)) == []
    assert made == {"mac": set(), "nas": set()}


def test_a_key_made_in_a_call_that_timed_out_goes_with_its_device_too(app: FastAPI, tmp_path: Path) -> None:
    """The node made it, and the hub never heard: with no other key to hand over, the device is still looked at."""
    nodes = _nodes(tmp_path)
    asyncio.run(nodes.attach("mac", FakeLink(), _hello("https://mac.example")))  # type: ignore[arg-type]
    made: set[str] = set()
    device, _ = app.state.tokens.create("phone")

    def call(_node: str, method: str, params: dict[str, Any]) -> Any:
        if method == "revoke_token":
            made.discard(params["name"])
            return None
        app.state.tokens.revoke("phone")
        direct.revoke("phone")
        made.add(params["name"])
        raise TimeoutError

    direct = DirectAccess(nodes, call)
    assert direct.tokens("phone", lambda: app.state.tokens.still(device)) == []
    assert made == set()


def test_the_hubs_app_may_call_a_node_and_a_private_address_is_answered(app: FastAPI) -> None:
    assert app_origins(["https://app.example"], "https://hub.example/") == [
        "https://app.example",
        "https://hub.example",
    ]
    assert app_origins(["*"], "https://hub.example") == ["*"]
    client = TestClient(app)
    preflight = client.options(
        "/v1/sessions",
        headers={
            "Origin": "https://hub.example", "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Private-Network": "true",
        },
    )  # fmt: skip
    assert preflight.headers.get("access-control-allow-private-network") == "true"
