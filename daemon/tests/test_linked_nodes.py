"""A node's session's linked file, opened through its hub (`nodes/linked_file.py`): the node finds the link and opens
the file by itself; one whose link is older is never asked. The hub's own disk is never looked at for it."""

import asyncio
import json
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest

from muxtower.nodes.api import NodeApi
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import METHOD_SINCE, METHODS, OLDEST, PROTOCOL, Hello, answer, failure, supports
from muxtower.sessions import linked_files
from tests.media_fakes import said, session_app, text


def test_the_method_is_new_and_no_node_has_to_update() -> None:
    assert "linked_file" in METHODS and METHOD_SINCE["linked_file"] == 14
    assert supports(PROTOCOL, "linked_file") and not supports(13, "linked_file") and OLDEST == 1


class Pair:
    """A node with one session that links `a.txt`, and its hub, over a link speaking `protocol`."""

    def __init__(self, tmp_path: Path, protocol: int = PROTOCOL) -> None:
        self.work = tmp_path / "work"
        self.work.mkdir()
        (self.work / "a.txt").write_bytes(b"words " * 200_000)
        self.node = session_app(tmp_path, said("assistant", text("[a](a.txt)")), self.work, name="node")
        self.hub = session_app(tmp_path, said("assistant", text("hub's own")), tmp_path, name="hub")
        self.api = NodeApi(self.node.state.directory, None, None, None, self.node.state.audit, None)  # type: ignore[arg-type]
        self.asked: list[dict[str, Any]] = []
        self.frames: list[int] = []
        self.name, _ = self.hub.state.nodes.claim("laptop")
        self.link = NodeLink(self.name, self._send, self._hangup)
        self.hub.state.nodes.take(
            self.name, self.link, Hello(protocol=protocol, oldest=OLDEST, name=self.name, version="1")
        )
        self.hub.state.nodes.on_event(self.name, "sessions", self.api.sessions())
        _, self.token = self.hub.state.tokens.create("phone")

    async def _send(self, frame: str) -> None:
        request = json.loads(frame)
        self.asked.append(request)
        try:
            said = answer(request["id"], await asyncio.to_thread(self.api.handle, request["method"], request["params"]))
        except Exception as exc:  # noqa: BLE001 - as `nodes/session.py` answers
            said = failure(request["id"], exc)
        self.frames.append(len(said))
        self.link.answered(json.loads(said))

    async def _hangup(self, _: int) -> None:
        pass

    def client(self) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {self.token}"}
        return httpx.AsyncClient(transport=httpx.ASGITransport(self.hub), base_url="http://127.0.0.1", headers=headers)

    async def listed(self, client: httpx.AsyncClient) -> dict[str, Any]:
        found: dict[str, Any] = next(s for s in (await client.get("/v1/sessions")).json() if s["node"] == self.name)
        return found


async def test_the_node_finds_and_opens_it_and_sends_it_in_pieces(tmp_path: Path) -> None:
    pair = Pair(tmp_path)
    async with pair.client() as client:
        session = await pair.listed(client)
        assert session["capabilities"]["linked_files"] is True
        url = f"/v1/sessions/{session['id']}/items"
        items = (await client.get(f"/v1/sessions/{session['id']}/conversation")).json()["items"]
        pair.asked.clear()
        found = (await client.post(f"{url}/{items[-1]['seq']}/file", json={"link": "a.txt"})).json()
        assert (found["path"], found["size"], found["kind"]) == (str(pair.work / "a.txt"), 1_200_000, "other")
        body = {"link": "a.txt", "tag": found["tag"]}
        sent = await client.post(f"{url}/{items[-1]['seq']}/file/content", json=body)
        assert sent.content == b"words " * 200_000
        assert {a["method"] for a in pair.asked} == {"linked_file"} and max(pair.frames) < 1024 * 1024
        # What the node's session does not link, its hub cannot name.
        refused = await client.post(f"{url}/{items[-1]['seq']}/file", json={"link": str(tmp_path / "node.jsonl")})
        assert (refused.status_code, refused.json()["detail"]) == (404, "Not a link in this reply")


async def test_a_node_that_reads_too_many_files_is_not_called_out_of_reach(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pair = Pair(tmp_path)
    async with pair.client() as client:
        session = await pair.listed(client)
        items = (await client.get(f"/v1/sessions/{session['id']}/conversation")).json()["items"]
        monkeypatch.setattr(linked_files, "_places", threading.Semaphore(0))
        monkeypatch.setattr(linked_files, "WAIT_SECONDS", 0.05)
        busy = await client.post(f"/v1/sessions/{session['id']}/items/{items[-1]['seq']}/file", json={"link": "a.txt"})
        assert (busy.status_code, busy.json()["detail"]) == (503, linked_files.BUSY)


async def test_a_node_whose_link_is_older_is_never_asked(tmp_path: Path) -> None:
    pair = Pair(tmp_path, protocol=13)
    async with pair.client() as client:
        session = await pair.listed(client)
        assert session["capabilities"]["linked_files"] is False
        pair.asked.clear()
        refused = await client.post(f"/v1/sessions/{session['id']}/items/8/file", json={"link": "a.txt"})
        assert refused.status_code == 409 and "Update the node" in refused.json()["detail"] and pair.asked == []


async def test_offline_it_is_told_and_the_hub_s_own_file_of_that_name_is_not_taken(tmp_path: Path) -> None:
    pair = Pair(tmp_path)
    async with pair.client() as client:
        session = await pair.listed(client)
        pair.hub.state.nodes.detach(pair.name, pair.link)
        assert (await pair.listed(client))["capabilities"]["linked_files"] is False
        refused = await client.post(f"/v1/sessions/{session['id']}/items/8/file", json={"link": "a.txt"})
        assert refused.status_code == 409 and "offline" in refused.json()["detail"]
