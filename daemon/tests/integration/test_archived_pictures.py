"""An archived session's pictures are read on its node over the link, also once the node lists it no more. Made-up."""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import httpx
from fastapi import FastAPI

from tests.integration.test_node_link import Running, _free_port, _until, hub  # noqa: F401 - fixture
from tests.media_fakes import PNG, said, session_app, text

ROUTES = ("image", "media")


def test_a_picture_of_a_session_archived_long_ago_is_read_on_its_node(
    hub: tuple[FastAPI, str],  # noqa: F811 - the fixture
    tmp_path: Path,
) -> None:
    hub_app, hub_url = hub
    _, token = hub_app.state.tokens.create("phone")
    phone = httpx.Client(base_url=hub_url, headers={"Authorization": f"Bearer {token}"}, timeout=20)
    shot = tmp_path / "shot.png"
    shot.write_bytes(PNG)
    node = session_app(tmp_path, said("assistant", text(f"Here: {shot}")), tmp_path, name="mac", port=_free_port())
    link = Running(node.state.hub.run_loop())
    try:
        assert node.state.hub.join(hub_url, hub_app.state.pairing.create_code("phone").code).name == "mac"
        listed = _until(lambda: next((s for s in phone.get("/v1/sessions").json() if s.get("node") == "mac"), None))
        sid = listed["id"]
        assert phone.post(f"/v1/sessions/{sid}/archive").is_success

        def answers() -> list[int]:
            return [phone.get(f"/v1/sessions/{sid}/{r}", params={"path": str(shot)}).status_code for r in ROUTES]

        assert answers() == [200, 200]

        store = node.state.archiver.archive_store
        (record,) = store.records()
        store._records[record.session_id] = replace(record, archived_at=record.archived_at - timedelta(days=60))
        node.state.bus.publish("sessions", None)
        _until(lambda: record.session_id not in hub_app.state.nodes.node("mac").sessions)
        for route in ROUTES:
            got = phone.get(f"/v1/sessions/{sid}/{route}", params={"path": str(shot)})
            assert (got.status_code, got.content, got.headers["content-type"]) == (200, PNG, "image/png")

        store.delete(record.session_id)
        assert answers() == [410, 410]
    finally:
        link.stop()
    try:
        _until(lambda: not hub_app.state.nodes.node("mac").online)
        assert answers() == [409, 409]
    finally:
        phone.close()
