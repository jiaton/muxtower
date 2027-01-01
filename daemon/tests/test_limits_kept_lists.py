"""A limit's row whose session its computer no longer lists, and that computer is offline: gone if the last list kept of
it was read whole, else told by the clock. Through the hub's real nodes. Made-up data only."""

import asyncio
from pathlib import Path
from typing import Any

import pytest

from muxtower.infra.bus import EventBus
from muxtower.nodes.hub import Nodes
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import PROTOCOL, Hello
from muxtower.nodes.repository import SqliteNodeRepository
from muxtower.nodes.source import NodeSource
from muxtower.sessions.models import Session
from tests.test_limits_over import AT, MINUTE, limited, working
from tests.test_limits_told import ALONE_AWAY, Told

ROW = "mac~a"


def item(session: Session) -> dict[str, Any]:
    return session.model_dump(mode="json")


class Linked(Told):
    """Its one computer, `mac`, is a real node: its lists come over a link, and are kept in the hub's database."""

    def restart(self) -> None:
        super().restart()
        if hasattr(self, "nodes"):
            self.nodes.flush()
        self.nodes = Nodes(SqliteNodeRepository(self.db), EventBus())
        self.source = NodeSource(self.nodes)
        self.link: NodeLink | None = None
        self.rounds.sessions, self.rounds.waiting = self.source.views, self.nodes.says_wait
        self.rounds.here = lambda: {None: True} | self.nodes.reporting()
        self.rounds.kept = self.source.kept_lists

    async def arrives(self) -> None:
        if "mac" not in self.nodes.nodes:
            self.nodes.claim("mac")
        self.link = NodeLink("mac", lambda _frame: asyncio.sleep(0), lambda _code: asyncio.sleep(0))
        self.nodes.take("mac", self.link, Hello(name="mac", version="1", protocol=PROTOCOL))

    def says(self, *items: Any) -> None:
        self.nodes.on_event("mac", "sessions", list(items))

    def goes(self) -> None:
        assert self.link is not None
        self.nodes.detach("mac", self.link)

    @property
    def rows(self) -> list[str]:
        return sorted(row.session_id for row in self.over.rows())


@pytest.fixture
async def hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Linked:
    """Its session waits out a limit, and the hub has a row of it."""
    made = Linked(tmp_path, monkeypatch)
    await made.arrives()
    made.says(item(limited()), item(working("b")))
    made.after(3)
    assert made.rows == [ROW]
    return made


def told_as_over(hub: Linked) -> bool:
    hub.to(AT + 30 * MINUTE)
    [one] = hub.sent
    return (one["kind"], one["session_id"], one["body"]) == ("limit_over", ROW, ALONE_AWAY) and hub.rows == [ROW]


@pytest.mark.parametrize("restarted", [False, True])
async def test_gone_from_its_last_list_and_then_offline_is_told_to_nobody(hub: Linked, restarted: bool) -> None:
    hub.says(item(working("b")))
    hub.goes()  # before the hub looked
    if restarted:
        hub.restart()
    hub.look()
    assert hub.rows == []
    hub.to(AT + 30 * MINUTE)
    assert hub.sent == []


async def test_an_empty_list_that_came_is_a_whole_one(hub: Linked) -> None:
    hub.says()
    hub.goes()
    hub.look()
    assert hub.rows == []


@pytest.mark.parametrize("restarted", [False, True])
@pytest.mark.parametrize("read", ["nothing of it", "a part of it"])
async def test_a_list_not_read_whole_says_nothing_of_it(hub: Linked, read: str, restarted: bool) -> None:
    hub.says({"id": "a", "state": "a word of a newer one"}, *([item(working("b"))] if read == "a part of it" else []))
    hub.goes()
    if restarted:
        hub.restart()
    assert told_as_over(hub)


async def test_a_list_that_was_never_there_says_nothing_of_it(hub: Linked) -> None:
    hub.goes()
    hub.nodes.flush()
    with hub.db.connect() as conn:  # as if what it reported had not been kept
        conn.execute("UPDATE nodes SET sessions = '[]'")
    hub.restart()
    assert told_as_over(hub)


async def test_one_kept_through_a_list_after_its_start_stays(hub: Linked) -> None:
    node = hub.nodes.node("mac")
    hub.says(item(working("b")))
    hub.nodes.remember(node, limited())
    hub.says(item(working("b")))  # read before the start
    assert node.unlisted == {"a": True}
    hub.goes()
    assert hub.source.kept_lists() == {"mac": {ROW, "mac~b"}}
    hub.rounds.sessions = list  # also where it is not listed just then
    assert told_as_over(hub)


async def test_one_in_its_list_that_another_copy_hides_stays(hub: Linked) -> None:
    hub.goes()
    hub.rounds.sessions = lambda: [v for v in hub.source.views() if v.id != ROW]
    hub.look()
    assert hub.rows == [ROW]


async def test_linked_again_the_new_list_decides(hub: Linked) -> None:
    hub.says(item(working("b")))
    await hub.arrives()
    hub.look()
    assert hub.rows == [ROW]
    hub.says(item(limited()))
    hub.look()
    assert hub.rows == [ROW]
    hub.says(item(working("b")))
    hub.look()
    assert hub.rows == []
