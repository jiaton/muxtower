"""What the hub lists of a node while a list its node read before a start may still come after the start's answer: only
the first list after the answer can be such a one."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.nodes.hub import Nodes
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import PROTOCOL, Hello
from muxtower.runtimes.models import AgentState
from muxtower.terminal.models import SendInput
from tests.test_nodes import nodes, report
from tests.test_notify_text import session


class Mac:
    """A node of a hub, told of starts and lists as they come over its link."""

    def __init__(self, tmp_path: Path) -> None:
        self.hub, self.source, _ = nodes(tmp_path)
        self.name, _ = self.hub.claim("mac")
        self.gone: list[str] = []
        self.hub.vanished = lambda last: self.gone.append(last.id)

    def starts(self, sid: str, **over: Any) -> None:
        self.hub.remember(self.hub.node(self.name), session(id=sid, **over))

    def says(self, *listed: str | dict[str, Any]) -> list[str]:
        """Its list comes; what the hub lists then."""
        self.hub.on_event(self.name, "sessions", [report(id=s) if isinstance(s, str) else s for s in listed])
        return self.lists()

    def lists(self) -> list[str]:
        return sorted(self.hub.node(self.name).sessions)

    def links(self) -> None:
        async def nothing(_: Any) -> None:
            pass

        async def take() -> None:
            hello = Hello(protocol=PROTOCOL, oldest=1, name=self.name, version="1")
            self.hub.take(self.name, NodeLink(self.name, nothing, nothing), hello)

        asyncio.run(take())


@pytest.fixture
def mac(tmp_path: Path) -> Mac:
    return Mac(tmp_path)


def archived(sid: str) -> dict[str, Any]:
    return report(id=sid, archived_at=datetime.now(UTC).isoformat())


def test_the_first_list_without_it_may_be_older_the_next_one_is_not(mac: Mac) -> None:
    mac.says("old")
    mac.starts("new")
    assert mac.says("old") == ["new", "old"] and mac.gone == []
    assert mac.says("old", "new") == ["new", "old"]
    assert mac.says("old") == ["old"] and mac.gone == ["mac~new"]  # it ended since


def test_one_that_ended_before_any_list_goes_with_the_second_told_once(mac: Mac) -> None:
    mac.starts("new")
    assert mac.says() == ["new"] and mac.gone == []
    assert mac.says() == [] and mac.gone == ["mac~new"]
    assert mac.says() == [] and mac.gone == ["mac~new"]


def test_one_a_list_had_goes_with_the_first_list_without_it(mac: Mac) -> None:
    mac.starts("new")
    mac.says("new", "old")
    assert mac.says("new") == ["new"] and mac.gone == ["mac~old"]
    assert mac.says() == [] and mac.gone == ["mac~old", "mac~new"]


def test_of_two_starts_a_list_can_be_new_for_one_and_late_for_the_other(mac: Mac) -> None:
    mac.starts("a")
    mac.starts("b")
    assert mac.says("a") == ["a", "b"]
    mac.starts("c")
    assert mac.says() == ["c"] and sorted(mac.gone) == ["mac~a", "mac~b"]  # a: ended; b: twice not in a list
    assert mac.says("c") == ["c"]


def test_what_the_node_said_is_kept_as_it_said_it(mac: Mac, tmp_path: Path) -> None:
    mac.starts("new")
    assert mac.says("old") == ["new", "old"]
    assert [s["id"] for s in mac.hub.node("mac").record.sessions] == ["old"]
    mac.hub.flush()
    restarted, _, _ = nodes(tmp_path)
    assert list(restarted.node("mac").sessions) == ["old"]


def test_a_start_noted_while_a_list_is_taken_up_is_not_lost(mac: Mac) -> None:
    """The answer is taken up by a thread of its own: it can come while the hub works out what the list lets go of."""
    mac.says("ended")
    listed_as, came = mac.hub.listed_as, []

    def meanwhile(name: str, s: Any) -> str | None:
        if not came:
            came.append(s.id)
            mac.starts("new")
        return listed_as(name, s)

    mac.hub.listed_as = meanwhile
    assert mac.says() == ["new"] and mac.gone == ["mac~ended"]
    assert mac.says("new") == ["new"] and mac.gone == ["mac~ended"]


def test_an_answer_taken_up_after_a_list_that_has_it_changes_nothing(mac: Mac) -> None:
    mac.says(report(id="new", state=AgentState.BUSY.value))
    mac.starts("new", state=AgentState.IDLE)
    assert mac.hub.node("mac").sessions["new"].state == AgentState.BUSY  # the list is the newer of the two
    assert mac.says() == [] and mac.gone == ["mac~new"]  # and there is no list to wait for


def test_the_first_list_of_a_new_link_counts(mac: Mac) -> None:
    """All of them are read after it began, and so after any answer over the last one."""
    mac.starts("new")
    mac.links()
    assert mac.lists() == ["new"]
    assert mac.says() == [] and mac.gone == ["mac~new"]


@pytest.mark.parametrize("then", ["running", "archived"])
def test_one_started_again_runs_though_the_first_list_has_it_archived(mac: Mac, then: str) -> None:
    mac.says(archived("a1"))
    mac.starts("a1")
    mac.says(archived("a1"))
    assert mac.source.get("mac~a1").archived_at is None
    mac.says("a1" if then == "running" else archived("a1"))
    assert (mac.source.get("mac~a1").archived_at is None) == (then == "running") and mac.gone == []


def test_a_task_to_one_started_again_is_delivered_though_a_late_list_has_it_archived(
    make_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make_app()
    hub: Nodes = app.state.nodes
    name, _ = hub.claim("mac")
    hub.on_event(name, "sessions", [archived("a1")])
    source, typed = app.state.node_sessions, []

    def typed_in(sid: str, body: SendInput, key: str | None = None) -> bool:
        typed.append((sid, body.text))
        return True

    monkeypatch.setattr(source, "call", lambda *_: report(id="a1"))
    monkeypatch.setattr(app.state.directory, "send_if_no_dialog", typed_in)
    source.resume_archived(name, "a1", None)
    hub.on_event(name, "sessions", [archived("a1")])
    tasks = app.state.team_tasks
    tasks.send(None, "phone", "mac~a1", "review the change", wait=False)
    tasks.deliver()
    [task] = tasks.recent(["mac~a1"])["mac~a1"]
    assert task.status == "delivered"
    [(to, text)] = typed
    assert to == "mac~a1" and text.endswith("review the change")
