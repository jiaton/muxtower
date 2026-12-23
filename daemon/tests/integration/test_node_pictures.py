"""A picture for a Codex thread on a node: carried whole to the node, saved there, and named to the app-server that
runs there. A hub served by uvicorn and a node on its own event loop (`test_node_link.py`); made-up pictures."""

import base64
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from muxtower.app import create_app
from muxtower.sources.codex.shared import SharedCodexSource
from muxtower.terminal.images import ImageDrop
from tests.fakes import FakeTmux
from tests.integration.test_node_link import Running, _free_port, _settings, _until, hub  # noqa: F401
from tests.test_codex_shared import DESKTOP, FakeShared

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
IMAGE = {"media_type": "image/png", "data": base64.b64encode(PNG).decode()}


@pytest.mark.parametrize("text", ["what is this?", ""])
def test_a_picture_for_a_node_s_thread_is_saved_on_the_node(
    hub: tuple[FastAPI, str],  # noqa: F811
    tmp_path: Path,
    text: str,
) -> None:
    hub_app, hub_url = hub
    _, token = hub_app.state.tokens.create("phone")
    phone = httpx.Client(base_url=hub_url, headers={"Authorization": f"Bearer {token}"}, timeout=10)
    settings, server = _settings(tmp_path, "mac", _free_port()), FakeShared()
    del server.loaded[DESKTOP]  # one thread
    source = SharedCodexSource(server, ImageDrop(settings.state_dir / "images"))
    node = create_app(settings, tmux=FakeTmux(), run_loops=False, sources=[source])
    assert source._connect() and source.refresh()
    link = Running(node.state.hub.run_loop())
    try:
        node.state.hub.join(hub_url, hub_app.state.pairing.create_code("phone").code)

        def listed() -> dict[str, Any] | None:
            return next((s for s in phone.get("/v1/sessions").json() if s.get("node") == "mac"), None)

        seen = _until(listed)
        assert seen["source"] == "codex_shared" and seen["capabilities"]["images"] is True
        server.calls.clear()
        message = {"text": text, "enter": True, "images": [IMAGE]}
        answer = phone.post(f"/v1/sessions/{seen['id']}/input", json=message)
        assert answer.status_code == 204, answer.text
        ((method, params),) = (c for c in server.calls if c[0].startswith("turn/"))
        picture, *words = params["input"]
        assert method == "turn/start" and picture["type"] == "localImage"
        assert words == ([{"type": "text", "text": text}] if text else [])
        path = Path(picture["path"])
        assert path.is_relative_to(tmp_path / "mac" / "images") and path.read_bytes() == PNG  # the node's own state
        assert not (tmp_path / "nas" / "images").exists()  # the hub keeps none
    finally:
        link.stop()
