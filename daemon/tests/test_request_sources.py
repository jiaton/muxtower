"""An answer that names its request, where no pane is read: Codex's app-server, Remote Control, and a node, also one
from before its prompts had ids."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict, ConflictCode, Invalid
from muxtower.nodes.source import NodeSource
from muxtower.runtimes.models import AgentState, Option
from muxtower.sessions.models import PendingAction
from muxtower.sources.codex.ports import Message
from muxtower.sources.codex.requests import id_of
from muxtower.sources.remote_control.service import RemoteControlSource
from tests.rc_fakes import FakeRemoteControl, permission, session
from tests.test_codex_source import THREAD, FakeAppServer, _client
from tests.test_nodes import report

BUILD, TESTS = {"command": "make build"}, {"command": "make test"}


def asks(number: int, command: str) -> Message:
    method = "item/commandExecution/requestApproval"
    return Message(method, {"threadId": THREAD, "itemId": f"e{number}", "command": command}, number)


def test_codex_answers_only_the_request_named(tmp_path: Path) -> None:
    server = FakeAppServer()
    client, source, auth = _client(tmp_path, server)
    client.post("/v1/sessions", headers=auth, json={"runtime": "codex", "cwd": str(tmp_path), "headless": True})
    url = f"/v1/sessions/{THREAD}"

    def seen() -> str:
        found = client.get(url, headers=auth).json()["pending"]["request_id"]
        assert found
        return str(found)

    source.apply(asks(1, "make build"))
    first = seen()
    assert seen() == first
    source.apply(asks(2, "make build"))
    assert seen() != first  # the same words, and another request all the same
    for path, body in (("approve", {"option": "accept"}), ("deny", {})):
        said = client.post(f"{url}/{path}", headers=auth, json={**body, "expected": first})
        assert (said.status_code, said.json()["code"]) == (409, ConflictCode.REQUEST_CHANGED)
        for answer in (source.approve, source.deny):  # past the early look: another came up since
            with pytest.raises(Conflict) as refused:
                answer(*([THREAD, "accept", None] if answer == source.approve else [THREAD]), expected=first)  # type: ignore[operator]
            assert refused.value.response.code == ConflictCode.REQUEST_CHANGED
    assert server.responses == []
    second = seen()
    assert client.post(f"{url}/deny", headers=auth, json={"expected": second}).status_code == 200
    assert client.post(f"{url}/approve", headers=auth, json={"option": "accept"}).status_code == 200  # names none
    assert server.responses == [(2, {"decision": "decline"}), (1, {"decision": "accept"})]
    with pytest.raises(Conflict) as gone:
        source.approve(THREAD, "accept", expected=second)
    assert gone.value.response.code == ConflictCode.REQUEST_CHANGED


def test_codex_ids_tell_a_request_by_its_number_and_by_what_it_asks() -> None:
    def told(number: int, command: str) -> str:
        return id_of(Message("item/commandExecution/requestApproval", {"itemId": "e1", "command": command}, number))

    assert told(1, "make build") == told(1, "make build")
    assert len({told(1, "make build"), told(2, "make build"), told(1, "make test")}) == 3  # numbers start over


def test_remote_control_answers_only_the_request_named() -> None:
    port = FakeRemoteControl()
    source = RemoteControlSource(port, {})
    port.sessions = [session("cse_1", worker_status="requires_action")]
    port.events["cse_1"] = [permission(1, "r1", "Bash", BUILD)]
    source.tick()
    (view,) = source.views()
    assert view.pending is not None and view.pending.request_id == "r1"
    port.events["cse_1"].append(permission(2, "r2", "Bash", TESTS))  # not read yet: the answer reads the log again
    for answer in (lambda e: source.approve("cse_1", "allow", None, e), lambda e: source.deny("cse_1", e)):
        with pytest.raises(Conflict) as refused:
            answer("r1")
        assert refused.value.response.code == ConflictCode.REQUEST_CHANGED
    assert port.calls == []
    source.approve("cse_1", "allow", None, "r2")
    source.deny("cse_1")
    assert [c[2:4] for c in port.calls if c[0] == "permission"] == [("r2", True), ("r2", False)]
    port.sessions = [session("cse_1", worker_status="running")]  # at work again, its log not yet saying why
    source.tick()
    with pytest.raises(Conflict) as gone:
        source.approve("cse_1", "allow", None, "r2")
    assert gone.value.response.code == ConflictCode.REQUEST_CHANGED


class OldNode:
    """A hub with a node from before its permissions had ids, and what is asked of it."""

    def __init__(self, app: FastAPI, monkeypatch: pytest.MonkeyPatch, auth: dict[str, str]) -> None:
        self.app, self.client, self.auth = app, TestClient(app), auth
        self.name, _ = app.state.nodes.claim("mac")
        self.url = f"/v1/sessions/{self.name}~a1"
        self.asked: list[tuple[str, dict[str, Any]]] = []
        self.fails: Exception | None = None
        monkeypatch.setattr(NodeSource, "call", self.call)

    def call(self, name: str, method: str, params: dict[str, Any], timeout: float = 0) -> dict[str, Any]:
        self.asked.append((method, params))
        if self.fails:
            raise self.fails
        return {"session_id": "a1", "state": "busy", "option": params.get("option")}

    def tells(self, detail: str | None, request_id: str | None = None, **over: Any) -> None:
        pending = PendingAction(
            state=AgentState.NEEDS_PERMISSION, tool_name="Bash", detail=detail, request_id=request_id,
            options=[Option(key="1", label="Yes")],
        )  # fmt: skip
        waiting = {"state": "needs_permission", "needs_attention": True, "pending": pending} if detail else {}
        self.app.state.nodes.on_event(self.name, "sessions", [report(id="a1", on_host=True, **waiting, **over)])

    @property
    def id(self) -> str | None:
        pending = self.client.get(self.url, headers=self.auth).json()["pending"]
        return pending["request_id"] if pending else None

    def answer(self, path: str, expected: str | None) -> tuple[int, str | None]:
        body = {"expected": expected, **({"option": "1"} if path == "approve" else {})}
        said = self.client.post(f"{self.url}/{path}", json=body, headers=self.auth)
        return said.status_code, said.json().get("code")


@pytest.fixture
def old(make_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch) -> OldNode:
    app = make_app()
    _, token = app.state.tokens.create("phone")
    return OldNode(app, monkeypatch, {"Authorization": f"Bearer {token}"})


WAYS = pytest.mark.parametrize("path", ["approve", "deny"])


@WAYS
def test_a_node_from_before_the_ids_is_given_them_here(old: OldNode, path: str) -> None:
    old.tells("make build")
    seen = old.id
    assert seen
    old.tells("make build", updated_at="2026-10-18T11:59:00Z")  # told again: the same one
    assert old.id == seen
    assert old.answer(path, seen)[0] == 200 and len(old.asked) == 1
    old.tells("make test")
    assert old.answer(path, seen) == (409, ConflictCode.REQUEST_CHANGED)
    old.tells(None)
    assert old.answer(path, seen) == (409, ConflictCode.REQUEST_CHANGED) and len(old.asked) == 1
    old.tells("make test")
    assert old.answer(path, None)[0] == 200  # one that names none: as before


@WAYS
def test_an_id_its_node_gives_is_passed_on_as_it_is(old: OldNode, path: str) -> None:
    old.tells("make build", "c-1")
    assert old.id == "c-1"
    assert old.answer(path, "c-1")[0] == 200
    assert old.asked[0][1]["expected"] == "c-1"
    old.tells("make build", "c-2")  # the same words, another call
    assert old.answer(path, "c-1") == (409, ConflictCode.REQUEST_CHANGED) and len(old.asked) == 1


@pytest.mark.parametrize("why", ["already answered where it runs", "nothing to approve (state=busy)"])
@WAYS
def test_a_refusal_an_older_node_words_its_own_way_is_told_as_one(old: OldNode, path: str, why: str) -> None:
    old.tells("make build")
    old.fails = Conflict(why)
    assert old.answer(path, old.id) == (409, ConflictCode.REQUEST_CHANGED)
    assert old.answer(path, None) == (409, None)  # it named none: the node's own words
    old.fails = Conflict("the dialog is not on screen yet")
    assert old.answer(path, old.id) == (409, None)
    old.fails = Invalid("no option '9' on screen")
    assert old.answer(path, old.id)[0] == 400
