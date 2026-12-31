"""A file a node's agent links in its reply reaches the owner over a real link, in pieces, whole."""

from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI

from tests.integration.test_node_link import Running, _free_port, _until, hub  # noqa: F401 - fixture
from tests.media_fakes import MP4, said, session_app, text


def test_a_nodes_linked_file_arrives_through_the_hub(hub: tuple[FastAPI, str], tmp_path: Path) -> None:  # noqa: F811
    hub_app, hub_url = hub
    _, token = hub_app.state.tokens.create("phone")
    phone = httpx.Client(base_url=hub_url, headers={"Authorization": f"Bearer {token}"}, timeout=20)
    work = tmp_path / "work"
    work.mkdir()
    (work / "clip.mp4").write_bytes(MP4)
    node = session_app(tmp_path, said("assistant", text("[clip](clip.mp4)")), work, name="mac", port=_free_port())
    link = Running(node.state.hub.run_loop())
    try:
        assert node.state.hub.join(hub_url, hub_app.state.pairing.create_code("phone").code).name == "mac"

        def listed() -> dict[str, Any] | None:
            return next((s for s in phone.get("/v1/sessions").json() if s.get("node") == "mac"), None)

        session = _until(listed)
        assert session["capabilities"]["linked_files"] is True
        seq = phone.get(f"/v1/sessions/{session['id']}/conversation").json()["items"][-1]["seq"]
        url = f"/v1/sessions/{session['id']}/items/{seq}/file"
        found = phone.post(url, json={"link": "clip.mp4"}).json()
        assert (found["path"], found["kind"], found["media_type"]) == (str(work / "clip.mp4"), "video", "video/mp4")
        sent = phone.post(f"{url}/content", json={"link": "clip.mp4", "tag": found["tag"]})
        assert sent.content == MP4 and sent.headers["content-type"] == "application/octet-stream"
    finally:
        link.stop()
        phone.close()
