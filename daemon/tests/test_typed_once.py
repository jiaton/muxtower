"""A team task whose answer is lost on the way back, or whose hub stops before it is written down, is typed once: the
machine of the pane keeps which ones it typed, by their key. Made-up data only."""

import asyncio
import json
import sqlite3
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import BoxTaken, Conflict, HubOutdated, MaybeTyped, NotSent, Unavailable, nothing_typed
from muxtower.nodes.api import NodeApi
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import PROTOCOL, Hello
from muxtower.sessions.models import CreateSession
from muxtower.sessions.typed_keys import KEPT
from muxtower.teams.ports import Task
from muxtower.teams.tasks import task_key, unsure_text
from muxtower.terminal.models import SendInput
from tests import screens
from tests.fakes import FakePane, FakeTmux
from tests.test_message_sender import _mcp_token
from tests.test_task_box import typed
from tests.test_teams import _tool


class Stopped(BaseException):
    """The process ends here: nothing after it runs, as when it is killed."""


class Pair:
    """A hub, and a node whose session has the pane. The link runs for real, on a loop of its own."""

    def __init__(self, make_app: Callable[..., FastAPI], tmux: FakeTmux, folder: Path) -> None:
        self.make_app, self.folder = make_app, folder
        self.pane: FakePane = tmux.add_pane("default", "work", "claude")
        self.pane.screen = screens.IDLE_BOX
        self.answers: list[str] = []  # of the next requests: "lost", "closed"; none left: as it should be
        self.reads_keys = True  # False: a node from before
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.told: list[str] = []
        self.node_starts()
        self.sid = self.api.sessions()[0]["id"]
        self.to = f"build-box~{self.sid}"
        self.hub_starts()

    def node_starts(self) -> None:
        self.node = self.make_app(state_dir=self.folder / "node")
        self.node.state.monitor.tick()
        self.api = NodeApi(self.node.state.directory, None, None, None, self.node.state.audit, None)  # type: ignore[arg-type]

    def hub_starts(self) -> None:
        self.hub = self.make_app(state_dir=self.folder / "hub")
        self.tasks = self.hub.state.team_tasks
        self.tasks.undelivered = lambda task, why: self.told.append(why)
        self.tasks.unsure = lambda task: self.told.append(unsure_text(task)[0])
        if not self.hub.state.nodes.all():
            self.hub.state.nodes.claim("build-box")
        self.links()

    def links(self) -> None:
        asyncio.run_coroutine_threadsafe(self._link(), self.loop).result(5)

    async def _link(self) -> None:
        async def send(frame: str) -> None:
            asked = json.loads(frame)
            how = self.answers.pop(0) if self.answers else ""
            if not self.reads_keys:
                asked["params"].pop("key", None)
            try:
                result = await asyncio.to_thread(self.api.handle, asked["method"], asked["params"])
            except Stopped:
                how = "closed"
            except Exception as exc:  # noqa: BLE001 - told as the node tells it
                result, status = None, 409 if isinstance(exc, Conflict) else 502
                link.answered({"id": asked["id"], "error": {"status": status, "message": str(exc)}})
                return
            if how == "closed":
                link.close()
            elif how != "lost":
                link.answered({"id": asked["id"], "result": result})

        async def hangup(_: int) -> None:
            pass

        link = NodeLink("build-box", send, hangup)
        self.hub.state.nodes.take("build-box", link, Hello(protocol=PROTOCOL, oldest=1, name="build-box", version="1"))
        self.hub.state.nodes.on_event("build-box", "sessions", self.api.sessions())

    def sends(self, text: str = "Ship it.") -> None:
        self.tasks.send(None, "phone", self.to, text, wait=False)

    def went(self) -> list[str]:
        return [text.rpartition("] ")[2] for text in typed(self.pane)]

    def status(self) -> str:
        return str(self.tasks.repo.latest_to([self.to], 1)[self.to][0].status)


@pytest.fixture
def pair(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Pair]:
    monkeypatch.setattr("muxtower.nodes.source.CALL_SECONDS", 1.0)
    made = Pair(make_app, tmux, tmp_path)
    yield made
    made.loop.call_soon_threadsafe(made.loop.stop)
    made.thread.join(5)


@pytest.mark.parametrize("how", ["lost", "closed"])
def test_one_whose_answer_is_lost_is_typed_once(pair: Pair, how: str) -> None:
    pair.sends()
    pair.sends("And this.")
    pair.answers = [how]
    pair.tasks.deliver()
    assert pair.went() == ["Ship it."] and pair.status() == "held"
    if how == "closed":
        pair.links()
    pair.tasks.deliver()
    assert pair.went() == ["Ship it.", "And this."] and not pair.tasks.repo.held() and pair.told == []


def test_a_node_from_before_does_as_it_did(pair: Pair) -> None:
    pair.reads_keys, pair.answers = False, ["lost"]
    pair.sends()
    pair.tasks.deliver()
    pair.tasks.deliver()
    assert pair.went() == ["Ship it.", "Ship it."] and pair.status() == "delivered"


@pytest.mark.parametrize("own", [True, False])
def test_a_hub_that_stopped_before_it_wrote_it_down_does_not_type_it_again(
    pair: Pair, monkeypatch: pytest.MonkeyPatch, own: bool, tmp_path: Path
) -> None:
    def stop(*_: Any) -> None:
        raise Stopped

    if own:  # a session of the hub's own
        made = pair.hub.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="near"))
        pair.tasks.send(None, "phone", made.id, "Ship it.", wait=False)
        pane = next(p for p in pair.hub.state.sessions.tmux.panes.values() if p.info.session_name == made.tmux_session)
    else:
        pair.sends()
        pane = pair.pane
    monkeypatch.setattr(pair.hub.state.directory, "sent_after", stop)
    with pytest.raises(Stopped):
        pair.tasks.deliver()
    assert len(typed(pane)) == 1 and len(pair.tasks.repo.held()) == 1
    pair.hub_starts()
    pair.tasks.deliver()
    assert len(typed(pane)) == 1 and not pair.tasks.repo.held() and pair.told == []


@pytest.mark.parametrize("agent", [True, False])
def test_one_a_node_stopped_at_is_not_typed_again_and_its_sender_is_told(
    pair: Pair, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, agent: bool
) -> None:
    lead = pair.hub.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="lead"))
    pair.tasks.send(lead.id if agent else None, "phone", pair.to, "Ship it.", wait=False)
    pair.sends("And this.")

    def stop(*_: Any, **__: Any) -> None:
        raise Stopped

    monkeypatch.setattr(pair.node.state.terminal, "send", stop)
    pair.tasks.deliver()
    assert pair.status() == "held"
    pair.node_starts()
    pair.links()
    pair.tasks.deliver()
    pair.tasks.deliver()  # what is told goes at the next one
    assert pair.went() == ["And this."] and not pair.tasks.repo.held()
    pane = next(p for p in pair.hub.state.sessions.tmux.panes.values() if p.info.session_name == lead.tmux_session)
    if agent:
        name = pair.hub.state.directory.get(pair.to).name
        assert typed(pane) == [
            f"[muxtower event] It is not known whether your task 1 reached {name} ({pair.to}): look at {name} before "
            "you send it again. It said: Ship it."
        ]
    else:
        assert pair.told == [f"Not known whether a task reached {pair.to}"] and typed(pane) == []


def test_one_refused_by_a_dialog_or_by_what_its_box_holds_goes_later(
    pair: Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    pair.sends()
    pair.pane.screen = screens.LOGIN_CODE
    pair.tasks.deliver()
    pair.pane.screen = screens.IDLE_BOX

    def taken(*_: Any, **__: Any) -> None:
        raise BoxTaken("text in its box")

    with monkeypatch.context() as busy:
        busy.setattr(pair.node.state.terminal, "send", taken)
        pair.tasks.deliver()
    assert pair.went() == [] and pair.status() == "held"
    pair.tasks.deliver()
    assert pair.went() == ["Ship it."] and pair.status() == "delivered"


def test_an_id_given_again_is_another_task(pair: Pair) -> None:
    for words in ("Ship it.", "Another."):
        pair.sends(words)
        [task] = pair.tasks.repo.held()
        assert task.id == 1
        pair.tasks.deliver()
        with pair.tasks.repo.db.connect() as conn:  # the database is put back from a copy made before it
            conn.execute("DELETE FROM team_tasks")
    assert pair.went() == ["Ship it.", "Another."]


def test_a_key_is_of_the_task_its_time_and_its_receiver() -> None:
    at = datetime(2027, 1, 4, 12, tzinfo=UTC)

    def key(number: int = 1, at: datetime = at, to: str = "a") -> str:
        return task_key(Task(number, at, None, "phone", to, "Ship it.", "held"))

    assert key() == key()
    assert len({key(), key(number=2), key(at=at + timedelta(microseconds=1)), key(to="b")}) == 4


def test_a_second_request_waits_for_the_first_and_types_nothing(pair: Pair, monkeypatch: pytest.MonkeyPatch) -> None:
    directory, sid = pair.node.state.directory, pair.sid
    real, begun, go = pair.node.state.terminal.send, threading.Event(), threading.Event()

    def slow(*args: Any, **how: Any) -> None:
        begun.set()
        assert go.wait(5)
        real(*args, **how)

    monkeypatch.setattr(pair.node.state.terminal, "send", slow)
    body, went = SendInput(text="Ship it.", enter=True), []
    asks = [
        threading.Thread(target=lambda: went.append(directory.send_if_no_dialog(sid, body, key="k"))) for _ in range(2)
    ]
    asks[0].start()
    assert begun.wait(5)
    asks[1].start()
    asks[1].join(0.3)
    assert asks[1].is_alive() and went == []
    go.set()
    for ask in asks:
        ask.join(5)
    assert went == [True, True] and len(typed(pair.pane)) == 1


def test_what_cannot_be_written_down_first_is_not_typed(pair: Pair, monkeypatch: pytest.MonkeyPatch) -> None:
    directory, sid = pair.node.state.directory, pair.sid
    body = SendInput(text="Ship it.", enter=True)

    def locked(*_: Any) -> None:
        raise sqlite3.OperationalError("database is locked")

    for name in ("transaction", "connect"):
        with monkeypatch.context() as broken:
            broken.setattr(directory.typed_keys.db, name, locked)
            with pytest.raises(Conflict, match="database is locked") as refused:
                directory.typed_keys.typed("k")
                directory.typed_keys.begin("k")
            assert nothing_typed(refused.value)
    with monkeypatch.context() as broken:
        broken.setattr(directory.typed_keys, "begin", lambda _: (_ for _ in ()).throw(Conflict("nothing was typed")))
        with pytest.raises(Conflict):
            directory.send_if_no_dialog(sid, body, key="k")
    assert pair.went() == []

    real = directory.typed_keys.db.connect

    def typing(*_: Any, **__: Any) -> None:  # from now on: it went, and only that is not written down
        directory.typed_keys.db.connect = locked

    monkeypatch.setattr(pair.node.state.terminal, "send", typing)
    assert directory.send_if_no_dialog(sid, body, key="k") is True
    directory.typed_keys.db.connect = real
    with pytest.raises(MaybeTyped):
        directory.send_if_no_dialog(sid, body, key="k")


def test_keys_are_kept_for_a_month(pair: Pair) -> None:
    keys = pair.node.state.directory.typed_keys
    for key, age in (("old", KEPT + timedelta(hours=1)), ("new", KEPT - timedelta(hours=1))):
        keys.begin(key)
        keys.end(key, went=True)
        with keys.db.connect() as conn:
            conn.execute("UPDATE typed_keys SET at = ? WHERE key = ?", ((datetime.now(UTC) - age).isoformat(), key))
    keys.begin("now")
    assert (keys.typed("old"), keys.typed("new")) == (False, True)


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (NotSent("this machine's link is down"), "ERROR the hub is unreachable now (this machine's link is down): try "
         "again when it is back; nothing was changed"),
        (Unavailable("hub did not answer in time"), None),
        (HubOutdated("update the hub"), "ERROR update the hub"),
    ],
)  # fmt: skip
def test_what_the_hub_may_have_taken_is_not_called_unchanged(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path, error: Exception, said: str | None
) -> None:
    me = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker"))
    token = _mcp_token(tmux, me.id)

    def away(*_: Any) -> str | None:
        raise error

    app.state.mcp.team_tools.forward = away
    sent = _tool(client, token, "send_task", to="lead", text="Done.")
    role = _tool(client, token, "set_role", role="db")
    if said is not None:
        assert sent == role == said
        return
    assert sent == (
        "ERROR the hub did not answer (hub did not answer in time): the task may have been taken. Look at my_team's "
        "recent tasks before you send it again"
    )
    assert role.endswith("it may have been changed all the same. Look at my_team before you try again")
