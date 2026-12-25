"""What does not fit one frame of the link is refused before any of it is sent. A frame over the limit closes the link,
which fails all that waits on it and takes every session of that node offline for a moment. Over a real link."""

import asyncio
import base64
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from muxtower.app import create_app
from muxtower.errors import TooLarge
from muxtower.nodes import protocol
from muxtower.nodes.link import NodeLink
from tests import screens
from tests.fakes import FakeTmux
from tests.integration.test_node_link import Running, _free_port, _settings, _until, hub  # noqa: F401


class Two:
    """A node with two sessions, at their input boxes, and its hub, driven as a phone does."""

    def __init__(self, hub_app: FastAPI, url: str, root: Path) -> None:
        self.hub = hub_app
        _, token = hub_app.state.tokens.create("phone")
        self.phone = httpx.Client(base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=40)
        tmux = FakeTmux()
        self.node = create_app(_settings(root, "mac", _free_port()), tmux=tmux, run_loops=False)
        self.panes = [tmux.add_pane("default", name, "claude") for name in ("one", "two")]
        for pane in self.panes:
            pane.screen = screens.IDLE_BOX
        self.node.state.monitor.tick()
        self.link = Running(self.node.state.hub.run_loop())
        self.node.state.hub.join(url, hub_app.state.pairing.create_code("phone").code)
        found = _until(lambda: len(ids := self._ids()) == 2 and ids)
        self.one, self.two = found["one"], found["two"]
        self.held_link = hub_app.state.nodes.link_of("mac")

    def _ids(self) -> dict[str, str]:
        listed = self.phone.get("/v1/sessions").json()
        return {s["tmux_session"]: s["id"] for s in listed if s.get("node") == "mac"}

    def send(self, session_id: str, *pictures: int) -> httpx.Response:
        """A message with pictures of so many bytes."""
        images = [{"media_type": "image/png", "data": base64.b64encode(b"\0" * size).decode()} for size in pictures]
        body: dict[str, Any] = {"text": "look", "enter": True, "images": images}
        return self.phone.post(f"/v1/sessions/{session_id}/input", json=body)

    def same_link(self) -> bool:
        return self.hub.state.nodes.link_of("mac") is self.held_link and not self.held_link.closed


@pytest.fixture
def two(hub: tuple[FastAPI, str], tmp_path: Path) -> Iterator[Two]:  # noqa: F811
    pair = Two(*hub, tmp_path)
    yield pair
    pair.link.stop()


def test_pictures_too_large_together_are_refused_and_the_link_stays(two: Two) -> None:
    refused = two.send(two.one, *[4_500_000] * 4)
    assert refused.status_code == 413, refused.text
    assert "mac" in refused.json()["detail"] and "16 MB" in refused.json()["detail"]
    assert two.same_link()
    assert two.phone.get(f"/v1/sessions/{two.two}/screen").status_code == 200
    assert two.send(two.two).status_code == 204
    assert two.panes[0].sent == [] and ("text", "look") in two.panes[1].sent


def test_pictures_that_just_fit_arrive(two: Two) -> None:
    room = protocol.MAX_FRAME_BYTES - 4096  # for what goes around them
    third = room // 4 // 3 * 3  # three of them, base64 (4 characters for 3 bytes)
    assert two.send(two.one, third, third, third).status_code == 204
    assert two.same_link()
    pasted = [Path(what) for kind, what in two.panes[0].sent if kind == "paste"]
    assert [p.stat().st_size for p in pasted if p.suffix == ".png"] == [third] * 3


@pytest.mark.parametrize("over", [0, 1])
def test_the_limit_is_the_frame_as_sent_to_the_byte(over: int) -> None:
    """For either side's requests: nothing sent, nothing left waiting for an answer."""
    sent: list[str] = []

    async def send(frame: str) -> None:
        sent.append(frame)
        link.answered({"id": json.loads(frame)["id"], "result": "taken"})

    async def hangup(_code: int) -> None: ...

    link = NodeLink("mac", send, hangup)
    around = len(protocol.request(1, "input", {"text": ""}).encode())
    params = {"text": "x" * (protocol.MAX_FRAME_BYTES - around + over)}
    if over:
        with pytest.raises(TooLarge):
            asyncio.run(link.call("input", params, 5))
        assert sent == [] and link._pending == {} and not link.closed
    else:
        assert asyncio.run(link.call("input", params, 5)) == "taken"
        assert len(sent[0].encode()) == protocol.MAX_FRAME_BYTES
