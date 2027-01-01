"""A resume after a usage limit through the whole daemon: what really goes into a pane, to a headless thread and over a
link, with the owner's messages, tasks and timers beside it. Stand-in agents. Made-up data only."""

import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict, Unavailable
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions import limit_resume
from muxtower.sessions.held import HeldInput
from muxtower.sessions.limit_resume import LINE, Resumed
from muxtower.sessions.models import PendingAction, Session, TurnError
from muxtower.sessions.resumes_store import Resume
from muxtower.terminal.models import SendInput
from tests.fakes import FakeTmux
from tests.test_codex_source import THREAD
from tests.test_limit_resume import Resuming, box, headless, lines, no_answer
from tests.test_limits_gate import Team, words
from tests.test_node_sender import Linked
from tests.test_timers_fresh import Fresher

MINUTE = timedelta(minutes=1)
MINE = "look here first"


def holds(directory: Any, sid: str) -> None:
    """A message of the owner's that waits for their own Send."""
    item = HeldInput(directory.held_message(SendInput(text=MINE, enter=True)), False)
    directory._held.setdefault(sid, {})[uuid4().hex] = item


def able(app: FastAPI) -> None:
    """Every session of it can be resumed, whatever its runtime or its computer says."""
    directory = app.state.directory
    decorated = directory._decorate

    def decorate(session: Session) -> Session:
        caps = session.capabilities.model_copy(update={"resumes_limit": not session.offline})
        return decorated(session.model_copy(update={"capabilities": caps}))  # type: ignore[no-any-return]

    directory._decorate = decorate


def clock(app: FastAPI, now: Callable[[], datetime]) -> None:
    app.state.resume_rounds.resumes.clock = app.state.team_tasks.releases.now = now


def tap(app: FastAPI, sid: str, since: datetime, now: datetime, computer: str | None = None) -> None:
    app.state.resume_rounds.resumes.put(Resume(sid, "worker", computer, since, now, now, now, at_once=True))


def state(app: FastAPI) -> str | None:
    rows = app.state.resume_rounds.resumes.store.all()
    return rows[0].state if rows else None


class Tapped(Resuming):
    """Its limit is over, and the owner tapped."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(app, tmux, folder, monkeypatch)
        able(app)
        clock(app, lambda: self.now)
        self.client = TestClient(app)
        self.auth = {"Authorization": f"Bearer {app.state.tokens.create('tablet')[1]}"}
        tap(app, self.sid, self.since, self.now)

    @property
    def now(self) -> datetime:
        return datetime.now(UTC) + timedelta(seconds=self.ahead)

    def round(self, after: float = 0) -> None:
        self.ahead += after
        self.app.state.resume_rounds.round()

    def shown(self) -> Any:
        said = self.app.state.directory.find(self.sid).continues
        return said and (said.state, said.why)

    def held(self, act: str) -> int:
        """The owner's Send or Drop of the one that is held, from a device."""
        [view] = self.app.state.directory.held_views(self.sid)
        path = f"/v1/sessions/{self.sid}/held-inputs/{view.id}"
        if act == "drop":
            return self.client.delete(path, headers=self.auth).status_code
        return self.client.post(f"{path}/send", headers=self.auth).status_code


@pytest.fixture
def one(app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tapped:
    return Tapped(app, tmux, tmp_path, monkeypatch)


# --- in a pane -----------------------------------------------------------------------------------------------


def test_the_line_goes_in_once(one: Tapped) -> None:
    for after in (0, 20, 60, 3600):
        one.round(after)
    assert lines(one.pane) == [LINE]


def test_a_draft_is_said_and_cleared_it_goes(one: Tapped) -> None:
    one.shows(box(typed="half a thought"))
    one.round()
    assert one.shown() == ("blocked", "draft") and lines(one.pane) == []
    one.shows(box())
    one.round(16)
    assert lines(one.pane) == [LINE] and state(one.app) == "typed"


def test_a_held_message_that_is_sent_is_the_going_on(one: Tapped) -> None:
    holds(one.app.state.directory, one.sid)
    one.round()
    assert one.shown() == ("blocked", "held") and lines(one.pane) == []
    assert one.held("send") == 204
    assert state(one.app) is None
    for after in (0, 31, 120, 3600):  # no turn shows for it
        one.round(after)
    assert lines(one.pane) == [MINE]


def test_a_held_message_that_is_dropped_lets_it_go(one: Tapped) -> None:
    holds(one.app.state.directory, one.sid)
    one.round()
    assert one.held("drop") == 204
    one.round()
    assert lines(one.pane) == [LINE]


def test_a_sending_that_is_refused_leaves_both_as_they_were(one: Tapped) -> None:
    holds(one.app.state.directory, one.sid)
    one.pane.screen = box(typed="half a thought")
    assert one.held("send") == 409
    assert state(one.app) == "set" and one.app.state.directory.held(one.sid) == 1 and lines(one.pane) == []


@pytest.mark.parametrize("then", ["send", "drop"])
def test_one_whose_sending_breaks_off_is_held_again_and_goes_first(
    one: Tapped, monkeypatch: pytest.MonkeyPatch, then: str
) -> None:
    holds(one.app.state.directory, one.sid)
    with monkeypatch.context() as broken:
        broken.setattr(one.app.state.directory, "send_input", no_answer)
        assert one.held("send") == 409
    for after in (0, 31, 120, 300):
        one.round(after)
        assert state(one.app) == "set" and one.shown() == ("blocked", "held") and lines(one.pane) == []
    assert one.held(then) == 204
    one.round(61)
    assert lines(one.pane) == [MINE if then == "send" else LINE]


@pytest.mark.parametrize("act", ["send", "resolve"])
def test_named_by_its_other_id_it_makes_way_too(one: Tapped, monkeypatch: pytest.MonkeyPatch, act: str) -> None:
    """A session answers to its remote id as well."""
    directory, seen = one.app.state.directory, []
    find = directory.find
    monkeypatch.setattr(directory, "find", lambda sid: find(one.sid if sid == "remote" else sid))
    for name in ("_send_held_input", "_resolve_held"):
        monkeypatch.setattr(directory, name, lambda *_: seen.append(state(one.app)))
    if act == "send":
        directory.send_held("remote", "a")
    else:
        directory.resolve_held("remote", "a", type_now=True)
    assert seen == [None]


def test_typed_into_a_dialog_it_makes_way_too(one: Tapped, monkeypatch: pytest.MonkeyPatch) -> None:
    directory, seen = one.app.state.directory, []
    monkeypatch.setattr(directory, "_resolve_held", lambda *_: seen.append(state(one.app)))
    directory.resolve_held(one.sid, "m1", type_now=True)
    assert seen == [None] and state(one.app) is None


def test_sent_in_the_same_instant_as_its_time_the_line_waits_and_never_goes(one: Tapped) -> None:
    """Marked, and its call waits for the message that is being typed."""
    directory = one.app.state.directory
    holds(directory, one.sid)
    [view] = directory.held_views(one.sid)
    looked, tries = limit_resume.in_the_way, []

    def ready(*args: Any) -> Any:
        tries.append(looked(*args))
        return None if len(tries) == 1 else tries[-1]  # as if it was held only after the look

    one.patch.setattr(limit_resume, "in_the_way", ready)
    resumed = directory.resume_after_limit

    def resume(sid: str, since: datetime, *, check_only: bool, though_running: bool = False) -> Resumed:
        if not check_only:
            assert state(one.app) == "typing"
            directory.send_held(one.sid, view.id)
        said: Resumed = resumed(sid, since, check_only=check_only, though_running=though_running)
        return said

    one.patch.setattr(directory, "resume_after_limit", resume)
    one.round()
    assert tries == ["held", "just_wrote"] and lines(one.pane) == [MINE] and state(one.app) is None


def test_an_ordinary_message_begins_a_turn_and_no_line_follows(one: Tapped) -> None:
    assert (
        one.client.post(
            f"/v1/sessions/{one.sid}/input", headers=one.auth, json={"text": "mine", "enter": True}
        ).status_code
        == 204
    )
    one.round(5)
    assert lines(one.pane) == ["mine"] and state(one.app) == "set"  # its own 30 seconds keep it back
    one.hook("UserPromptSubmit", prompt="mine")
    one.round(60)
    assert lines(one.pane) == ["mine"] and state(one.app) is None


# --- a headless thread ---------------------------------------------------------------------------------------


@pytest.fixture
def thread(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    directory, server, since = headless(tmp_path)
    rounds = directory.way_for.__self__
    ahead = [timedelta(0)]
    now = lambda: datetime.now(UTC) + ahead[0]  # noqa: E731
    rounds.resumes.clock = rounds.gate.now = directory.local.owner_words.clock = now
    decorated = directory._decorate

    def decorate(session: Session) -> Session:
        caps = session.capabilities.model_copy(update={"resumes_limit": True})
        return decorated(session.model_copy(update={"capabilities": caps}))  # type: ignore[no-any-return]

    monkeypatch.setattr(directory, "_decorate", decorate)
    rounds.resumes.put(Resume(THREAD, "worker", None, since, now(), now(), now(), at_once=True))

    def look(minutes: float = 0) -> None:
        ahead[0] += minutes * MINUTE
        rounds.round()

    return directory, server, rounds, look


def said(server: Any) -> list[str]:
    return [params["input"][0]["text"] for method, params in server.calls if method == "turn/start"]


def test_a_thread_is_resumed_once(thread: Any) -> None:
    _, server, rounds, look = thread
    for minutes in (0, 1, 2, 60):
        look(minutes)
    assert said(server) == [LINE] and rounds.resumes.rows()[0].state == "typed"


def test_to_a_thread_an_ordinary_message_is_the_going_on(thread: Any) -> None:
    directory, server, rounds, look = thread
    assert directory.send_or_hold(THREAD, SendInput(text="mine", enter=True)) is False
    for minutes in (0, 1, 2, 60):  # its turn does not show
        look(minutes)
    assert said(server) == ["mine"] and rounds.resumes.rows() == []


@pytest.mark.parametrize("order", ["the message first", "the line first"])
def test_to_a_thread_both_in_the_same_instant(thread: Any, monkeypatch: pytest.MonkeyPatch, order: str) -> None:
    """Marked, and the call on its way: a line never follows a message of theirs."""
    directory, server, rounds, look = thread
    resumed = directory.resume_after_limit

    def resume(sid: str, since: datetime, *, check_only: bool, though_running: bool = False) -> Resumed:
        mine = lambda: None if check_only else directory.send_or_hold(THREAD, SendInput(text="mine", enter=True))  # noqa: E731
        if order == "the message first":
            mine()
        answer: Resumed = resumed(sid, since, check_only=check_only, though_running=though_running)
        if order == "the line first":
            mine()
        return answer

    monkeypatch.setattr(directory, "resume_after_limit", resume)
    for minutes in (0, 1, 2, 60):
        look(minutes)
    assert said(server) == (["mine"] if order == "the message first" else [LINE, "mine"])
    assert rounds.resumes.rows() == []


@pytest.mark.parametrize(("error", "stays"), [(Conflict("no"), True), (Unavailable("no answer"), False)])
def test_to_a_thread_a_message_that_failed(
    thread: Any, monkeypatch: pytest.MonkeyPatch, error: Exception, stays: bool
) -> None:
    directory, server, rounds, _ = thread

    def fails(*_: Any) -> Any:
        assert rounds.resumes.rows() == []  # gone before it is passed on
        raise error

    monkeypatch.setattr(server, "request", fails)
    with pytest.raises(type(error)):
        directory.send_or_hold(THREAD, SendInput(text="mine", enter=True))
    assert [row.state for row in rounds.resumes.rows()] == (["set"] if stays else [])


def test_a_key_to_a_thread_is_no_message(thread: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    directory, _, rounds, _ = thread
    monkeypatch.setattr(directory, "send_input", lambda *_, **__: None)
    directory.send_or_hold(THREAD, SendInput(key="Escape"))
    assert len(rounds.resumes.rows()) == 1


def test_a_thread_at_a_limit_is_seen_without_a_list(thread: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _, _, rounds, _ = thread
    assert rounds.limited()


# --- on another computer -------------------------------------------------------------------------------------


@pytest.fixture
def there(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch) -> Any:
    linked = Linked(make_app, tmp_path, tmux)
    since = datetime.now(UTC) - 5 * MINUTE
    error = TurnError(kind=ErrorKind.USAGE_LIMIT, since=since)
    pending = PendingAction(state=AgentState.ERROR, error=error, resets_at=since + MINUTE)
    hub, node = linked.hub, linked.node
    sessions = linked.api.sessions()
    for item in sessions:
        item |= {"state": "error", "pending": pending.model_dump(mode="json")}
        item["capabilities"]["resumes_limit"] = True
    hub.state.nodes.on_event(linked.name, "sessions", sessions)
    tap(hub, linked.id, since, datetime.now(UTC), linked.name)
    answers: list[Any] = []

    def resume(sid: str, asked: datetime, *, check_only: bool, though_running: bool = False) -> Resumed:
        assert (sid, asked) == (linked.sid, since)
        answers.append(check_only)
        return Resumed(result="ready" if check_only else "sent")

    monkeypatch.setattr(node.state.directory, "resume_after_limit", resume)

    here = hub.state

    def look() -> None:
        """Its list comes once its link is up: not before that is it asked."""
        linked.over(lambda: (here.nodes.on_event(linked.name, "sessions", sessions), here.resume_rounds.round()))

    return linked, answers, look


def test_its_computer_looks_and_types(there: Any) -> None:
    linked, answers, look = there
    hub = linked.hub.state
    assert hub.nodes.says_limit() and hub.resume_rounds.limited()
    linked.over(hub.resume_rounds.round)
    assert answers == []  # its list did not come yet
    look(), look()
    assert answers == [True, False] and state(linked.hub) == "typed"


def test_a_link_that_is_lost_before_the_call_types_nothing(there: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    linked, answers, look = there
    source = linked.hub.state.node_sessions
    called = source.resume_after_limit

    def lost(sid: str, since: datetime, *, check_only: bool, though_running: bool = False) -> Resumed:
        if not check_only:
            link = linked.hub.state.nodes.link_of(linked.name)
            cut = threading.Event()
            linked.hub.state.nodes.loop.call_soon_threadsafe(
                lambda: (linked.hub.state.nodes.detach(linked.name, link), cut.set())
            )
            assert cut.wait(5)
        said: Resumed = called(sid, since, check_only=check_only, though_running=though_running)
        return said

    monkeypatch.setattr(source, "resume_after_limit", lost)
    look()
    assert answers == [True] and state(linked.hub) == "set"


def test_an_answer_that_is_lost_is_not_known_and_it_is_never_typed_again(
    there: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    linked, answers, look = there
    source = linked.hub.state.node_sessions
    called = source.resume_after_limit

    def lost(sid: str, since: datetime, *, check_only: bool, though_running: bool = False) -> Resumed:
        said: Resumed = called(sid, since, check_only=check_only, though_running=though_running)
        if not check_only:
            raise Unavailable("the link was lost")
        return said

    monkeypatch.setattr(source, "resume_after_limit", lost)
    look()
    assert answers == [True, False] and state(linked.hub) == "typing"
    for minutes in (2, 4, 60):
        clock(linked.hub, lambda minutes=minutes: datetime.now(UTC) + minutes * MINUTE)  # type: ignore[misc]
        look()
    assert answers == [True, False] and state(linked.hub) == "not_known"


@pytest.mark.parametrize("act", ["send", "type", "drop"])
def test_what_the_owner_does_with_a_held_message_there(there: Any, monkeypatch: pytest.MonkeyPatch, act: str) -> None:
    linked, _, _ = there
    directory, node, seen = linked.hub.state.directory, linked.node.state.directory, []
    monkeypatch.setattr(node, "send_held", lambda *_, **__: seen.append(state(linked.hub)))
    monkeypatch.setattr(node, "resolve_held", lambda *_, **__: seen.append(state(linked.hub)))
    if act == "send":
        linked.over(lambda: directory.send_held(linked.id, "m1"))
    else:
        linked.over(lambda: directory.resolve_held(linked.id, "m1", type_now=act == "type"))
    assert seen == (["set"] if act == "drop" else [None]) and state(linked.hub) == seen[0]


# --- what waits for it ---------------------------------------------------------------------------------------


def test_a_task_waits_for_it_and_goes_ten_minutes_after(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path
) -> None:
    team = Team(app, client, tmux, tmp_path)
    words(team, "none")  # two hours ago: by the gate's own rule it would go
    now = datetime.now(UTC)
    error = app.state.sessions.get(team.worker.id).pending.error
    tap(app, team.worker.id, error.since, now)
    team.sends("one")
    assert team.typed() == []
    clock(app, lambda: now + 9 * MINUTE)
    assert team.typed() == []
    clock(app, lambda: now + 10 * MINUTE)
    assert team.typed() == ["one"]


@pytest.mark.parametrize("fresh", ["off", "always"])
def test_a_timer_waits_and_clears_nothing_as_long_as_it_is_set(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, fresh: str
) -> None:
    hub = Fresher(app, tmux, tmp_path)
    tid, now = hub.timer(hub.sid, fresh=fresh), datetime.now(UTC)
    since = now - timedelta(hours=2)
    hub.shows(
        state=AgentState.ERROR,
        pending=PendingAction(state=AgentState.ERROR, error=TurnError(kind=ErrorKind.USAGE_LIMIT, since=since)),
    )
    tap(app, hub.sid, since, now)
    hub.at(10), hub.at(11)
    assert hub.cleared == [] and hub.held() == [] and hub.run(tid).reason == "limit"
    clock(app, lambda: now + 11 * MINUTE)
    hub.at(12)
    if fresh == "off":
        assert len(hub.held()) == 1
        return
    assert hub.cleared == [] and hub.run(tid).reason == "limit"
    app.state.resume_rounds.resumes.drop(app.state.resume_rounds.resumes.rows()[0])
    hub.at(13)
    assert hub.cleared == [hub.sid]


def test_what_did_not_go_on_is_told(one: Tapped) -> None:
    limits = one.app.state.limits
    limits.over.clock = lambda: one.now
    one.round()
    limits.round()
    for after in (121, 600):  # its computer is known to be there after two minutes
        one.ahead += after
        limits.round()
    [row] = limits.over.resumes.store.all()
    assert row.state == "typed" and row.told == {"over"}


def test_a_failure_here_is_seen_without_a_list(one: Tapped) -> None:
    assert one.app.state.resume_rounds.limited()
    one.hook("UserPromptSubmit", prompt="on")
    assert not one.app.state.resume_rounds.limited()
