"""A session just started on a node stays listed on the hub, over a real link, though a list its node read before the
start goes out after the start's answer."""

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from muxtower.mcp.session_tools import StartArgs
from muxtower.nodes.api import NodeApi
from muxtower.sessions.models import CreateSession, Session
from tests.integration.test_node_places import Hub, _join, _node, _until, hub  # noqa: F401 - a fixture


class Late:
    """Once `armed`, the node's next list is read at once and kept back until `answered` (the hub has the start's
    answer); the one after it is not read before `on`."""

    def __init__(self, of: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
        self.nodes = of.app.state.nodes
        self.lock, self.armed = threading.Lock(), False
        self.reads = self.taken = 0
        self.read, self.answered, self.on = threading.Event(), threading.Event(), threading.Event()
        self.took: list[set[str]] = []  # what the hub listed right after each list since `armed`
        self.gone: list[str] = []
        self.late, self.newer = threading.Event(), threading.Event()
        listing, on_event = NodeApi.sessions, self.nodes.on_event

        def sessions(api: NodeApi) -> list[dict[str, Any]]:
            with self.lock:
                self.reads += 1
                armed = self.armed
            if armed and not self.read.is_set():
                listed = listing(api)
                self.read.set()
                assert self.answered.wait(20)
                return listed
            if armed:
                assert self.on.wait(20)
            return listing(api)

        def event(name: str, kind: str, data: Any) -> None:
            on_event(name, kind, data)
            if kind != "sessions":
                return
            with self.lock:
                self.taken += 1
                if self.armed:
                    self.took.append(set(self.nodes.node(name).sessions))
                    (self.newer if self.late.is_set() else self.late).set()

        monkeypatch.setattr(NodeApi, "sessions", sessions)
        monkeypatch.setattr(self.nodes, "on_event", event)
        monkeypatch.setattr(self.nodes, "vanished", lambda last: self.gone.append(last.id))

    def arm(self) -> bool:
        """Between two lists only: none read before is on its way."""
        with self.lock:
            self.armed = self.taken > 0 and self.reads == self.taken
        return self.armed


@pytest.fixture
def late(hub: Hub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Late]:  # noqa: F811
    late, node = Late(hub, monkeypatch), _node(tmp_path)
    link = _join(hub, node)
    _until(late.arm)
    node.state.bus.publish("sessions", None)
    assert late.read.wait(20)
    yield late
    late.answered.set()
    late.on.set()
    link.stop()


def test_a_list_read_before_the_start_and_sent_after_its_answer_drops_nothing(
    hub: Hub,  # noqa: F811
    late: Late,
    tmp_path: Path,
) -> None:
    directory = hub.app.state.directory
    launcher = hub.app.state.mcp.session_tools.launcher
    started = launcher.create(CreateSession(runtime="claude", cwd=str(tmp_path), node="mac"))
    own = started.id.removeprefix("mac~")
    late.answered.set()
    assert late.late.wait(20)
    assert own in late.took[0] and directory.get(started.id).id == started.id
    late.on.set()
    assert late.newer.wait(20)
    assert own in late.took[1] and started.id not in late.gone
    directory.terminate(started.id)
    _until(lambda: started.id in late.gone)
    assert late.gone.count(started.id) == 1


def test_role_note_and_project_given_to_the_start_are_set_meanwhile(
    hub: Hub,  # noqa: F811
    late: Late,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tools = hub.app.state.mcp.session_tools
    create = tools.launcher.create

    def then_late(request: CreateSession) -> Session:
        made: Session = create(request)
        late.answered.set()
        assert late.late.wait(20)
        return made

    monkeypatch.setattr(tools.launcher, "create", then_late)
    args = StartArgs(
        runtime="claude",
        cwd=str(tmp_path),
        machine="mac",
        name="Tax",
        role="reviewer",
        note="only taxes",
        project="Launch",
    )
    said, started = tools._start(args)
    member = hub.app.state.teams.find(started)
    assert "was not set" not in said
    assert (member.role, member.note, member.project) == ("reviewer", "only taxes", "Launch")
