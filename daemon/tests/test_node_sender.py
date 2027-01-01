"""Whose words a message to a session on a node is crosses the link beside it (`nodes/api.py`, `_sender`): a teammate's
`send_message` is checked there as a teammate's, as it is for a session here."""

import asyncio
import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict, InputDisabled, NotSent
from muxtower.inbox.models import HandTarget, NewInboxItem
from muxtower.nodes.api import NodeApi
from muxtower.nodes.asked import _team_tool
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import PROTOCOL, Hello, answer, failure
from muxtower.nodes.store import Joined
from muxtower.sessions.directory import by_remote_control
from muxtower.sessions.models import CreateSession
from muxtower.sessions.watches import send_event
from muxtower.terminal.models import Sender, SendInput
from tests import screens
from tests.command_client import command_client
from tests.fakes import EMPTY_BOX, FakePane, FakeTmux
from tests.test_codex_trust import codex_trust
from tests.test_task_box import typed
from tests.test_teams import _tool

DISABLED = "• Done.\n\n› \x1b[2mViewing sub-agent — direct input is disabled\x1b[0m\n\n  status"
HELLO = SendInput(text="hello", enter=True)


class Linked:
    """A hub with an agent of its own ("lead"), and a node with a Codex session ("worker")."""

    def __init__(self, make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> None:
        self.hub, self.node = make_app(state_dir=tmp_path / "hub"), make_app(state_dir=tmp_path / "node")
        lead = self.hub.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="lead"))
        worker = self.node.state.sessions.create(CreateSession(runtime="codex", cwd=str(tmp_path), name="worker"))
        panes = {pane.info.session_name: pane for pane in tmux.panes.values()}
        self.token = str(panes[lead.tmux_session].env["MUXTOWER_MCP_TOKEN"])
        self.pane: FakePane = panes[worker.tmux_session]
        self.api = NodeApi(self.node.state.directory, None, None, None, self.node.state.audit, None)  # type: ignore[arg-type]
        self.name, _ = self.hub.state.nodes.claim("build-box")
        self.sid, self.id = worker.id, f"{self.name}~{worker.id}"
        self.asked: list[tuple[str, dict[str, Any]]] = []
        self.shows(EMPTY_BOX["codex"])

    def shows(self, screen: str) -> None:
        self.pane.screen = screen
        self.node.state.monitor.tick()
        self.hub.state.nodes.on_event(self.name, "sessions", self.api.sessions())

    def over(self, act: Callable[[], Any], *, protocol: int = PROTOCOL, drops: str | None = None) -> Any:
        """What `act` gives, run on the hub while the node answers. `drops`: a field this node does not know."""

        async def run() -> Any:
            async def send(frame: str) -> None:
                request = json.loads(frame)
                method, params = request["method"], request["params"]
                self.asked.append((method, dict(params)))
                params.pop(drops, None)
                try:
                    said = answer(request["id"], await asyncio.to_thread(self.api.handle, method, params))
                except Exception as exc:  # noqa: BLE001 - as the node's client answers
                    said = failure(request["id"], exc)
                link.answered(json.loads(said))

            async def hangup(_: int) -> None:
                pass

            link = NodeLink(self.name, send, hangup)
            self.hub.state.nodes.take(self.name, link, Hello(protocol=protocol, oldest=1, name=self.name, version="1"))
            return await asyncio.to_thread(act)

        return asyncio.run(run())

    def message(self, text: str, **over: Any) -> str:
        """The lead's `send_message` to the worker."""
        return str(
            self.over(
                lambda: _tool(TestClient(self.hub), self.token, "send_message", session_id=self.id, text=text), **over
            )
        )

    def senders(self) -> list[Any]:
        return [
            params.get("sender", "not said") for method, params in self.asked if method in ("input", "restricted_input")
        ]


@pytest.fixture
def linked(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> Linked:
    return Linked(make_app, tmp_path, tmux)


def test_a_teammates_message_is_refused_where_the_box_takes_none(linked: Linked) -> None:
    linked.shows(DISABLED)
    said = linked.message("hello")
    assert said.startswith("ERROR") and "takes no messages now" in said
    assert linked.pane.sent == [] and linked.senders() == ["team"]
    linked.shows(EMPTY_BOX["codex"])
    assert linked.message("hello").startswith("Typed into worker")
    [text] = typed(linked.pane)
    assert text.startswith("[muxtower message from ") and text.endswith("hello")


def test_one_at_a_box_that_is_not_seen_is_pointed_to_send_task(linked: Linked) -> None:
    linked.shows("\n".join(f"  line {n} of a draft" for n in range(60)))
    said = linked.message("hello")
    assert "cannot be seen" in said and "send_task" in said and linked.pane.sent == []


def test_the_owners_and_a_teammates_command_go_into_a_box_that_takes_no_messages(linked: Linked) -> None:
    linked.shows(DISABLED)
    send = linked.hub.state.directory.send_input
    linked.over(lambda: send(linked.id, HELLO))
    linked.over(lambda: send(linked.id, SendInput(text="/agents", enter=True), sender=Sender.TEAM))
    assert typed(linked.pane) == ["hello", "/agents"] and linked.senders() == ["owner", "team"]


def test_a_teammates_answer_to_a_question_there_still_goes(linked: Linked) -> None:
    linked.shows(screens.CODEX_COMMAND)
    assert linked.hub.state.directory.get(linked.id).on_prompt
    said = linked.message("1")
    assert said.startswith("Typed into worker") and typed(linked.pane) == ["1"]


@pytest.mark.parametrize("protocol", [12, PROTOCOL])
def test_only_device_approval_through_the_route_marks_the_owner(linked: Linked, protocol: int) -> None:
    linked.shows(screens.CODEX_COMMAND)
    client = TestClient(linked.hub)
    _, device = linked.hub.state.tokens.create("phone")

    path = f"/v1/sessions/{linked.id}/approve"

    def approve(token: str) -> int:
        return client.post(path, headers={"Authorization": f"Bearer {token}"}, json={"option": "1"}).status_code

    def act() -> None:
        assert approve("invalid") == 401
        assert command_client(linked.hub).post(path, json={"option": "1"}).status_code == 409
        assert linked.asked == []
        assert approve(device) == 200

    linked.over(act, protocol=protocol)
    assert linked.asked == [("approve", {"session_id": linked.sid, "option": "1", "owner": True})]


@pytest.mark.parametrize("tool", ["approve", "send_message"])
def test_even_a_device_token_at_mcp_cannot_mark_the_owner(
    linked: Linked, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    linked.shows(screens.CODEX_COMMAND)
    _, token = linked.hub.state.tokens.create("phone")
    handle = linked.api.handle

    def switch(method: str, params: dict[str, Any]) -> Any:
        if method.startswith("restricted_"):
            linked.pane.screen = codex_trust(120)
        return handle(method, params)

    monkeypatch.setattr(linked.api, "handle", switch)
    args = {"option": "1"} if tool == "approve" else {"text": "1"}
    said = linked.over(lambda: _tool(TestClient(linked.hub), token, tool, session_id=linked.id, **args))
    assert said.startswith("ERROR") and "owner's to answer" in said
    assert linked.pane.sent == []
    calls = [(method, params) for method, params in linked.asked if method != "screen"]
    if tool == "approve":
        assert calls == [("restricted_approve", {"session_id": linked.sid, "option": "1"})]
    else:
        body = SendInput(text="1", enter=True).model_dump(mode="json")
        assert calls == [("restricted_input", {"session_id": linked.sid, "body": body, "sender": "owner"})]


@pytest.mark.parametrize("tool", ["approve", "send_message"])
def test_an_old_destination_is_not_asked_to_type_for_an_agent(linked: Linked, tool: str) -> None:
    linked.shows(screens.CODEX_COMMAND)
    args = {"option": "1"} if tool == "approve" else {"text": "1"}
    said = linked.over(
        lambda: _tool(TestClient(linked.hub), linked.token, tool, session_id=linked.id, **args), protocol=12
    )
    assert said.startswith("ERROR Update the node")
    assert not linked.pane.sent
    assert not any(name in ("input", "approve") for name, _ in linked.asked)


@pytest.mark.parametrize("method", ["approve", "input", "restricted_approve", "restricted_input"])
@pytest.mark.parametrize("owner", [None, "true", True])
def test_only_the_explicit_device_path_can_answer_trust(linked: Linked, method: str, owner: object) -> None:
    linked.shows(codex_trust(120))
    params = {"session_id": linked.sid, "option": "1", "body": {"text": "1", "enter": True}}
    if owner is not None:
        params["owner"] = owner
    if owner is True and method in ("approve", "input"):
        linked.api.handle(method, params)
        assert linked.pane.sent
    else:
        with pytest.raises(Conflict, match="owner's to answer"):
            linked.api.handle(method, params)
        assert linked.pane.sent == []


@pytest.mark.parametrize("tool", ["approve", "send_message"])
def test_a_node_uses_its_actual_hub_link_for_the_guard(
    make_app: Callable[..., FastAPI], tmp_path: Path, tool: str
) -> None:
    hub = make_app(state_dir=tmp_path / "node").state.hub
    hub.store.save(Joined(url="https://hub.example", name="origin", token="t"))
    hub.connected, hub._loop, hub.hub_protocol = True, object(), PROTOCOL
    for version in (None, 12):
        hub._session = SimpleNamespace(hub_protocol=version)
        with pytest.raises(NotSent, match="update the hub"):
            hub.team_tool(tool, {}, "worker")


@pytest.mark.parametrize("tool", ["approve", "send_message"])
def test_another_nodes_tool_stays_restricted_at_the_destination(
    linked: Linked, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    linked.shows(screens.CODEX_COMMAND)
    before = linked.api.handle

    def change(method: str, params: dict[str, Any]) -> Any:
        if method.startswith("restricted_"):
            linked.pane.screen = codex_trust(120)
        return before(method, params)

    monkeypatch.setattr(linked.api, "handle", change)
    args = {"option": "1"} if tool == "approve" else {"text": "1"}
    origin = linked.node.state.hub
    origin.store.save(Joined(url="https://hub.example", name="origin", token="t"))

    async def forward() -> None:
        async def call(method: str, params: dict[str, Any], timeout: float) -> dict[str, str]:
            assert method == "team_tool"
            return {"text": await asyncio.to_thread(_team_tool, linked.hub.state.mcp, "origin", params)}

        origin.connected, origin._loop, origin.hub_protocol = True, asyncio.get_running_loop(), PROTOCOL
        origin._session = SimpleNamespace(hub_protocol=PROTOCOL, asks=SimpleNamespace(call=call))
        await asyncio.to_thread(origin.team_tool, tool, {"session_id": linked.id, **args}, None)

    with pytest.raises(Conflict, match="owner's to answer"):
        linked.over(lambda: asyncio.run(forward()))
    assert linked.pane.sent == []


@pytest.mark.parametrize(
    ("said", "goes"),
    [
        ({}, True),  # an older hub's
        ({"sender": "owner"}, True),
        *[({"sender": value}, False) for value in ("team", "a newer hub's", "", None, 1, ["owner"], {"owner": True})],
    ],
)
def test_a_sender_not_said_is_the_owner_and_one_not_known_a_teammate(
    linked: Linked, said: dict[str, Any], goes: bool
) -> None:
    linked.shows(DISABLED)
    params = {"session_id": linked.sid, "body": HELLO.model_dump(mode="json"), **said}
    if goes:
        linked.api.handle("input", params)
        assert typed(linked.pane) == ["hello"]
    else:
        with pytest.raises(InputDisabled):
            linked.api.handle("input", params)
        assert linked.pane.sent == []


@pytest.mark.parametrize("sender", list(Sender))
def test_every_sender_is_passed_on_as_it_was_given(linked: Linked, sender: Sender) -> None:
    linked.over(lambda: linked.hub.state.directory.send_input(linked.id, HELLO, sender=sender))
    assert linked.senders() == [sender.value]


def test_a_watchs_event_is_a_teammates_on_a_node_that_cannot_look_for_a_dialog(linked: Linked) -> None:
    directory = linked.hub.state.directory
    assert linked.over(lambda: send_event(directory, None, directory.get(linked.id), "worker: idle"), protocol=2)
    assert linked.senders() == ["team"]


@pytest.mark.parametrize("shared", [False, True])
def test_a_task_to_a_session_with_no_box_of_its_own_is_a_teammates(
    linked: Linked, monkeypatch: pytest.MonkeyPatch, shared: bool
) -> None:
    """Remote Control's, or a thread shared with its agent's server: sent whole, with no look for a dialog."""
    there = next(listed for listed in linked.api.sessions() if listed["id"] == linked.sid)
    if shared:
        there |= {"remote_id": "t1", "capabilities": there["capabilities"] | {"linked_thread": True}}
    else:
        there |= {"id": "cse_1", "source": "remote_control", "on_host": True}
    linked.hub.state.nodes.on_event(linked.name, "sessions", [there])
    to = linked.id if shared else "cse_1"
    monkeypatch.setattr(linked.api, "handle", lambda method, params: None)  # taken there

    def task() -> None:
        assert by_remote_control(linked.hub.state.directory.get(to))
        _tool(TestClient(linked.hub), linked.token, "send_task", to=to, text="Add the tests.")
        linked.hub.state.team_tasks.deliver()

    linked.over(task)
    [(method, params)] = [asked for asked in linked.asked if "body" in asked[1]]
    assert method == "input" and params["body"]["text"].endswith("Add the tests.")
    assert params["sender"] == "team"


@pytest.mark.parametrize("claimed", ["team", "muxtower", "held", "no such"])
@pytest.mark.parametrize("on_node", [False, True])
def test_a_client_cannot_say_whose_words_it_sends(linked: Linked, claimed: str, on_node: bool) -> None:
    """The owner's go into this box, anyone else's (`team`) do not: said by a client, it changes nothing."""
    linked.shows(DISABLED)
    app, sid = (linked.hub, linked.id) if on_node else (linked.node, linked.sid)
    _, token = app.state.tokens.create("phone")
    body = {"text": "hello", "enter": True, "sender": claimed}

    def post() -> int:
        auth = {"Authorization": f"Bearer {token}"}
        return (
            TestClient(app)
            .post(f"/v1/sessions/{sid}/input", params={"sender": claimed}, json=body, headers=auth)
            .status_code
        )

    assert (linked.over(post) if on_node else post()) in (202, 204)
    assert typed(linked.pane) == ["hello"]
    assert all("sender" not in params and "sender" not in params["body"] for _, params in linked.asked)
    assert "sender" not in SendInput.model_fields


def _and_told(act: Callable[[], object]) -> None:
    """What is told aside is told before the link goes."""
    before = set(threading.enumerate())
    act()
    for aside in set(threading.enumerate()) - before:
        if aside.daemon:
            aside.join(10)


@pytest.mark.parametrize("protocol", [15, PROTOCOL])
def test_what_the_owner_hands_over_in_todo_is_kept_as_their_word_by_its_machine(linked: Linked, protocol: int) -> None:
    words, hub = linked.node.state.sessions.owner_words, linked.hub.state
    later = datetime.now(UTC) + timedelta(hours=1)
    words.clock = lambda: later
    target = HandTarget(project=hub.teams.find(linked.id).project, session_id=linked.id)
    for by_owner in (False, True):
        item = hub.inbox.add(NewInboxItem(text="Look"), "phone")
        linked.over(partial(_and_told, partial(hub.inbox.hand, item.id, target, "phone", by_owner)), protocol=protocol)
        kept = linked.node.state.sessions.repo.get(linked.sid).owner_wrote_at
        assert (kept == later) is (by_owner and protocol == PROTOCOL)
    assert hub.inbox.inbox().items[-1].handed is not None


def test_the_hand_over_does_not_wait_for_a_node_that_does_not_answer(
    linked: Linked, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub, answers, over = linked.hub.state, threading.Event(), threading.Event()

    def waits(_sid: str) -> None:
        answers.wait(5)
        over.set()

    monkeypatch.setattr(hub.directory.nodes, "owner_wrote", waits)
    target = HandTarget(project=hub.teams.find(linked.id).project, session_id=linked.id)
    item = hub.inbox.add(NewInboxItem(text="Look"), "phone")
    assert hub.inbox.hand(item.id, target, "phone", by_owner=True).handed is not None and not over.is_set()
    answers.set()
    assert over.wait(5)


@pytest.mark.parametrize("no", [False, True])
@pytest.mark.parametrize("by_owner", [False, True])
def test_an_answer_to_a_prompt_there_is_the_owners_word_only_where_it_is_theirs(
    linked: Linked, by_owner: bool, no: bool
) -> None:
    linked.shows(screens.CODEX_COMMAND)
    node, directory = linked.node.state, linked.hub.state.directory
    later = datetime.now(UTC) + timedelta(hours=1)
    node.sessions.owner_words.clock = lambda: later
    act = partial(directory.deny, by_owner=by_owner) if no else partial(directory.approve, option=None,
                                                                        restricted=not by_owner)  # fmt: skip
    linked.over(lambda: act(linked.id))
    assert (node.sessions.repo.get(linked.sid).owner_wrote_at == later) is by_owner
