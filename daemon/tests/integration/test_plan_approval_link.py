"""Which choice of a plan Approve picks (`approval.plan`), over a real link: the hub's setting reaches a node as it
links and as it changes, and the plan waiting there recommends the other choice."""

from pathlib import Path

import httpx
from fastapi import FastAPI

from muxtower.app import create_app
from tests import dialog_captures as captures
from tests.fakes import FakeTmux
from tests.integration.test_node_link import Running, _free_port, _settings, _until, hub  # noqa: F401 - fixture


def test_a_plan_waiting_on_a_node_follows_the_hubs_setting(
    hub: tuple[FastAPI, str],  # noqa: F811 - the fixture
    tmp_path: Path,
) -> None:
    hub_app, hub_url = hub
    _, token = hub_app.state.tokens.create("phone")
    phone = httpx.Client(base_url=hub_url, headers={"Authorization": f"Bearer {token}"}, timeout=10)
    phone.patch("/v1/settings", json={"values": {"approval.plan": "manual"}})  # before the node links
    tmux = FakeTmux()
    node = create_app(_settings(tmp_path, "mac", _free_port()), tmux=tmux, run_loops=False)
    pane = tmux.add_pane("default", "work", "claude")
    node.state.monitor.tick()
    pane.screen = captures.PLAN
    node.state.monitor.tick()
    link = Running(node.state.hub.run_loop())

    def recommends(key: str) -> dict[str, object] | None:
        listed: list[dict[str, dict[str, object]]] = phone.get("/v1/sessions").json()
        return next((s for s in listed if (s.get("pending") or {}).get("recommended") == key), None)

    try:
        node.state.hub.join(hub_url, hub_app.state.pairing.create_code("phone").code)
        assert _until(lambda: recommends("2"))
        phone.patch("/v1/settings", json={"values": {"approval.plan": None}})  # back to the default
        session = _until(lambda: recommends("1"))
        phone.patch("/v1/settings", json={"values": {"approval.plan": "manual"}})
        _until(lambda: recommends("2"))
        assert phone.post(f"/v1/sessions/{session['id']}/approve", json={}).json()["option"] == "2"
        assert pane.sent == [("key", "Down"), ("key", "Enter")]
        node.state.hub.leave()
        assert node.state.sessions.plan_pick() == "auto"  # its own setting again
    finally:
        link.stop()
        phone.close()
