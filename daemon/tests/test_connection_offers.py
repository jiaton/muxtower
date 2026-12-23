"""Every way a daemon answers (`connection/offers.py`), and a node's told to its hub (`offers` event). Made-up names
and addresses; no real `tailscale` runs."""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.connection.offers import offers_of
from muxtower.connection.registry import HINTS
from muxtower.connection.serve_config import TailnetState, parse
from muxtower.nodes import session as link_session
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import OLDEST, PROTOCOL, Hello
from muxtower.offers.models import MAX_TOLD, Offers
from tests.connection_fakes import NAME, PORT, FakeTailscale, serving, status
from tests.test_connection import cli_auth

FORGED = {h: "203.0.113.99" for hint in HINTS for h in hint.headers}


def tailnet(funnel: bool) -> TailnetState:
    return parse(status(), serving(funnel=funnel), PORT)


def shown(offers: Offers) -> list[tuple[str, str | None, str]]:
    return [(o.kind.value, o.url, o.reach.value) for o in offers.items]


# --- what a daemon offers -------------------------------------------------------------------------------------


def test_public_url_set_to_the_tailnet_address_is_that_one_route_and_not_public() -> None:
    """`muxtower expose tailscale` writes the tailnet address into public_url."""
    offers = offers_of("127.0.0.1", PORT, [], [], f"https://{NAME}/", tailnet(funnel=False))
    assert shown(offers) == [
        ("loopback", f"http://127.0.0.1:{PORT}", "local"),
        ("tailscale", f"https://{NAME}", "network"),
    ]
    assert offers.tailscale_read
    # Its origin in another spelling is the same route.
    assert shown(offers_of("127.0.0.1", PORT, [], [], f"https://{NAME.upper()}.:443", tailnet(False))) == shown(offers)


def test_only_funnel_as_tailscale_says_makes_a_route_public() -> None:
    offers = offers_of("127.0.0.1", PORT, [], [], f"https://{NAME}", tailnet(funnel=True))
    assert [(o.kind.value, o.reach.value) for o in offers.items] == [("loopback", "local"), ("funnel", "public")]


def test_any_other_public_url_is_unknown() -> None:
    offers = offers_of("127.0.0.1", PORT, [], [], "https://agents.example.com/", tailnet(funnel=False))
    assert shown(offers)[-1] == ("public_url", "https://agents.example.com", "unknown")
    assert not any(o.reach.value == "public" for o in offers.items)


def test_tailscale_unread_is_said_and_a_tailnet_public_url_stays_unknown() -> None:
    offers = offers_of("127.0.0.1", PORT, [], [], f"https://{NAME}", None)
    assert not offers.tailscale_read
    assert shown(offers) == [
        ("loopback", f"http://127.0.0.1:{PORT}", "local"),
        ("public_url", f"https://{NAME}", "unknown"),
    ]


def test_listeners_and_lan_mode_as_held_now() -> None:
    offers = offers_of("0.0.0.0", PORT, ["100.64.0.10", "10.0.0.5"], ["192.168.50.20"], None, tailnet(False))  # noqa: S104
    assert shown(offers) == [
        ("loopback", f"http://127.0.0.1:{PORT}", "local"),
        ("network", None, "network"),
        ("tailscale", f"http://100.64.0.10:{PORT}", "network"),
        ("network", f"http://10.0.0.5:{PORT}", "network"),
        ("lan", f"http://192.168.50.20:{PORT}", "network"),
        ("tailscale", f"https://{NAME}", "network"),
    ]


# --- GET /v1/connection ---------------------------------------------------------------------------------------


def test_the_path_lists_its_offers_and_forged_headers_change_none(app: FastAPI, auth: dict[str, str]) -> None:
    app.state.connection.tailscale = FakeTailscale(serving(funnel=False))
    client = TestClient(app, client=("127.0.0.1", 50000))
    plain = client.get("/v1/connection", headers=auth).json()
    forged = client.get("/v1/connection", headers={**auth, **FORGED, "Host": "agents.example.com"}).json()
    assert forged["kind"] != plain["kind"]  # the label moves…
    assert forged["offers"] == plain["offers"]  # …the offers do not
    assert plain["offers"]["tailscale_read"] is True
    assert [o["kind"] for o in plain["offers"]["items"]] == ["loopback", "tailscale"]


def test_the_command_s_token_is_shown_no_address(app: FastAPI) -> None:
    app.state.connection.tailscale = FakeTailscale(serving(funnel=False))
    client = TestClient(app, client=("127.0.0.1", 50000))
    items = client.get("/v1/connection", headers=cli_auth(app)).json()["offers"]["items"]
    assert [o["kind"] for o in items] == ["loopback", "tailscale"] and all(o["url"] is None for o in items)


# --- a node's offers, at its hub ------------------------------------------------------------------------------


async def _quiet(_: Any) -> None:
    pass


def _linked(hub: FastAPI, name: str) -> NodeLink:
    link = NodeLink(name, _quiet, _quiet)
    hub.state.nodes.take(name, link, Hello(protocol=PROTOCOL, oldest=OLDEST, name=name, version="1"))
    return link


def _listed(hub: FastAPI) -> dict[str, Any]:
    if not hasattr(hub.state, "phone_token"):
        hub.state.phone_token = hub.state.tokens.create("phone")[1]
    token = hub.state.phone_token
    found: dict[str, Any] = TestClient(hub).get("/v1/nodes", headers={"Authorization": f"Bearer {token}"}).json()[0]
    return found


ROUTE = {"kind": "tailscale", "url": "https://studio-mini.tail0000.ts.net", "reach": "network"}


async def test_a_node_that_never_says_has_offers_not_known(make_app: Callable[..., FastAPI]) -> None:
    """An older node sends no `offers`: null, never an empty list."""
    hub = make_app()
    name, _ = hub.state.nodes.claim("studio-mini")
    _linked(hub, name)
    listed = _listed(hub)
    assert listed["online"] and listed["offers"] is None


async def test_the_hub_keeps_what_it_reads_and_drops_the_rest_entry_by_entry(
    make_app: Callable[..., FastAPI],
) -> None:
    hub = make_app()
    name, _ = hub.state.nodes.claim("studio-mini")
    link = _linked(hub, name)
    newer = {"kind": "carrier_pigeon", "url": "https://example.com", "reach": "network"}
    too_long = {**ROUTE, "url": "https://example.com/" + "a" * 400}
    hub.state.nodes.on_event(name, "offers", {"items": [newer, ROUTE, too_long, "nonsense"], "tailscale_read": True})
    listed = _listed(hub)
    assert listed["online"] and not link.closed
    assert listed["offers"] == {"items": [ROUTE], "tailscale_read": True}
    # Capped, and unreadable as a whole is not known.
    hub.state.nodes.on_event(name, "offers", {"items": [ROUTE] * (MAX_TOLD + 10), "tailscale_read": "yes"})
    assert len(_listed(hub)["offers"]["items"]) == MAX_TOLD and _listed(hub)["offers"]["tailscale_read"] is False
    hub.state.nodes.on_event(name, "offers", ["not", "a", "report"])
    assert _listed(hub)["offers"] is None


async def test_an_offline_node_shows_none(make_app: Callable[..., FastAPI]) -> None:
    hub = make_app()
    name, _ = hub.state.nodes.claim("studio-mini")
    link = _linked(hub, name)
    hub.state.nodes.on_event(name, "offers", {"items": [ROUTE], "tailscale_read": True})
    link.closed = True
    listed = _listed(hub)
    assert not listed["online"] and listed["offers"] is None


async def test_a_hub_ignores_an_event_it_does_not_know(make_app: Callable[..., FastAPI]) -> None:
    """What an older hub does with `offers` (its `on_event` has no case for it): nothing, and the link stays."""
    hub = make_app()
    name, _ = hub.state.nodes.claim("studio-mini")
    link = _linked(hub, name)
    hub.state.nodes.on_event(name, "offers_from_the_future", {"items": [ROUTE]})
    assert _listed(hub)["online"] and not link.closed


async def test_funnel_turned_on_while_linked_reaches_the_hub_without_a_reconnect(
    make_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    node = make_app(state_dir=tmp_path / "node", public_url=f"https://{NAME}")
    connection = node.state.connection
    fake = FakeTailscale(serving(funnel=False))
    now = [0.0]
    connection.tailscale, connection.clock = fake, lambda: now[0]
    monkeypatch.setattr(link_session, "OFFERS_SECONDS", 0.01)
    sent: list[dict[str, Any]] = []

    async def send(frame: str) -> None:
        told = json.loads(frame)
        if told.get("event") == "offers":
            sent.append(told["data"])

    ws = SimpleNamespace(send=send)
    api = SimpleNamespace(offers=connection.offers)
    link = link_session.LinkSession(ws, api, None, None, lambda: None)
    task = asyncio.create_task(link.offers())
    try:
        for _ in range(100):
            await asyncio.sleep(0.01)
            if sent:
                break
        assert [o["kind"] for o in sent[-1]["items"]] == ["loopback", "tailscale"]
        fake.config = serving(funnel=True)
        now[0] += 61  # Tailscale is read again at most every minute
        for _ in range(100):
            await asyncio.sleep(0.01)
            if len(sent) > 1:
                break
        assert len(sent) == 2 and [(o["kind"], o["reach"]) for o in sent[-1]["items"]][-1] == ("funnel", "public")
    finally:
        task.cancel()
