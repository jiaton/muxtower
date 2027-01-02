"""A task as long as `send_task` takes is delivered with its head, and one that cannot be never holds up another's."""

import asyncio
import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from muxtower.errors import BoxTaken
from muxtower.nodes.api import NodeApi
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import HEADED_SINCE, PROTOCOL, Hello
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.failures import prompt_digest
from muxtower.sessions.models import PendingAction, TurnError
from muxtower.teams.ports import Task
from muxtower.teams.tasks import RAISED_SECONDS, TEXT_CHARS
from muxtower.terminal.models import HEAD_ROOM, MAX_TEXT, HeadedInput, SendInput
from muxtower.triggers.plans import RunResult, RunState
from tests import screens
from tests.fakes import FakePane, FakeTmux
from tests.test_task_box import typed
from tests.test_teams import _tool, delivering, until
from tests.timers import Hub


class Three(Hub):
    """A lead, and three it does not stand behind: each one's pane, by its name."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path) -> None:
        super().__init__(app, tmux, folder)
        self.ids = {name: self.agent(name, name) for name in ("lead", "worker", "reviewer", "timed")}
        self.tid = self.timer(self.ids["timed"])
        self.now = 0.0
        app.state.team_tasks.clock = lambda: self.now
        self.token = str(self.pane("lead").env["MUXTOWER_MCP_TOKEN"])

    def pane(self, name: str) -> FakePane:
        tmux_session = self.app.state.sessions.record(self.ids[name]).tmux_session
        return next(p for p in self.tmux.panes.values() if p.info.session_name == tmux_session)

    def sends(self, to: str, text: str) -> str:
        return _tool(self.client, self.token, "send_task", to=self.ids[to], text=text)


@pytest.fixture
def three(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> Three:
    return Three(make_app(), tmux, tmp_path)


@pytest.mark.parametrize("length", [TEXT_CHARS - 40, TEXT_CHARS])
def test_the_longest_task_goes_with_its_head_and_so_do_those_behind_it(three: Three, length: int) -> None:
    words = ("Measure it. " * 2000)[: length - 1] + "."
    assert three.sends("worker", words).startswith("Queued")  # no loop yet: three wait, in this order
    three.sends("reviewer", "And read this.")
    three.clock += timedelta(minutes=11)
    three.engine.round()
    assert [t.to_id for t in three.app.state.team_tasks.repo.held()] == [
        three.ids[name] for name in ("worker", "reviewer", "timed")
    ]
    with delivering(three.app):
        until(lambda: not three.app.state.team_tasks.repo.held(), seconds=3)
    [long] = typed(three.pane("worker"))
    assert long.startswith("[muxtower task from lead (lead)") and long.endswith("] " + words)
    assert typed(three.pane("reviewer"))[0].endswith("And read this.")
    assert "Look at the CI" in typed(three.pane("timed"))[0]


def test_what_a_client_sends_keeps_its_limit() -> None:
    with pytest.raises(ValidationError):
        SendInput(text="x" * (MAX_TEXT + 1), enter=True)
    assert HeadedInput(text="x" * (MAX_TEXT + HEAD_ROOM)).text
    with pytest.raises(ValidationError):
        HeadedInput(text="x" * (MAX_TEXT + HEAD_ROOM + 1))


@pytest.mark.parametrize("bridged", [False, True])
@pytest.mark.parametrize("protocol", [PROTOCOL, HEADED_SINCE - 1])
def test_on_another_computer_it_goes_or_its_sender_is_told_why(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    protocol: int, bridged: bool,
) -> None:  # fmt: skip
    node = make_app(state_dir=tmp_path / "node")
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.IDLE_BOX
    node.state.monitor.tick()
    api = NodeApi(node.state.directory, None, None, None, node.state.audit, None)  # type: ignore[arg-type]
    [reported] = api.sessions()
    app = make_app(state_dir=tmp_path / "hub")
    tasks, hub = app.state.team_tasks, app.state.nodes
    name, _ = hub.claim("build-box")
    remote_id = f"{name}~{reported['id']}"
    monkeypatch.setattr("muxtower.teams.tasks.by_remote_control", lambda _: bridged)  # the other way in
    told: list[str] = []
    asked: list[str] = []
    tasks.undelivered = lambda task, why: told.append(why)

    async def run() -> None:
        async def send(frame: str) -> None:
            request = json.loads(frame)
            asked.append(request["method"])
            result = await asyncio.to_thread(api.handle, request["method"], request["params"])
            link.answered({"id": request["id"], "result": result})

        async def hangup(_: int) -> None:
            pass

        link = NodeLink(name, send, hangup)
        hub.take(name, link, Hello(protocol=protocol, oldest=1, name=name, version="1"))
        hub.on_event(name, "sessions", [reported])
        for words in ("x" * TEXT_CHARS, "And this."):
            await asyncio.to_thread(tasks.send, None, "phone", remote_id, words, wait=False)
        await asyncio.to_thread(tasks.deliver)

    asyncio.run(run())
    assert not tasks.repo.held()
    went = [text.rpartition("] ")[2] for text in typed(pane)]
    assert set(asked) == {"input" if bridged else "send_if_no_dialog"}
    if protocol == PROTOCOL:
        assert went == ["x" * TEXT_CHARS, "And this."] and told == []
    else:
        assert went == ["And this."] and len(asked) == 1
        assert told == [f"{name} runs an older muxtower, which takes at most 20000 characters, the line that says who "
                        "it is from among them. Update it, or send less"]  # fmt: skip


def _raises(
    three: Three, monkeypatch: pytest.MonkeyPatch, owner: Any, name: str, whose: str = "worker", times: int = 1000
) -> None:
    """The first `times` calls of that method for this one's session raise."""
    real, left = getattr(owner, name), [times]

    def raising(first: Any, *rest: Any, **how: Any) -> Any:
        if three.ids[whose] in (first, getattr(first, "id", None), getattr(first, "to_id", None)) and left[0]:
            left[0] -= 1
            raise sqlite3.OperationalError("database is locked")
        return real(first, *rest, **how)

    monkeypatch.setattr(owner, name, raising)


def _rounds(three: Three, count: int = 3, seconds: float = 0) -> None:
    """Rounds of the delivery, the last one `seconds` after the first."""
    begun = three.now
    for n in range(count):
        three.now = begun + (seconds * n / (count - 1) if count > 1 else 0)
        three.app.state.team_tasks.deliver()


def _status(three: Three, name: str = "worker") -> str:
    task = three.app.state.team_tasks.repo.latest_to([three.ids[name]], 1)[three.ids[name]][0]
    return f"{task.status}"


@pytest.mark.parametrize(
    ("name", "went", "said"),
    [
        ("refuse_unowned_text", 0, "before it was typed (its log says what). It said: Ship it."),
        ("sent_after", 1, "as it was typed (its log says what). It said: Ship it. It may have come "
         "all the same: look there before you send it again."),
    ],
)  # fmt: skip
def test_one_that_raises_is_told_once_and_logged_once_and_the_others_go(
    three: Three, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
    name: str, went: int, said: str,
) -> None:  # fmt: skip
    three.sends("worker", "Ship it.")
    three.sends("reviewer", "And read this.")
    _raises(three, monkeypatch, three.app.state.directory, name)
    _rounds(three, 50, seconds=RAISED_SECONDS)
    _rounds(three, 2)  # what is told goes at the next one
    assert len(typed(three.pane("worker"))) == went
    assert len(typed(three.pane("reviewer"))) == 1
    [back] = typed(three.pane("lead"))
    wid = three.ids["worker"]
    assert back == (f"[muxtower event] Your task 1 to {wid} was not delivered: something went wrong in muxtower {said}")
    assert _status(three) == "undeliverable" and not three.held()
    assert caplog.text.count("its delivery failed") == 1
    assert caplog.text.count("tried again, it raised") == (not went)  # not at each round


def test_a_fault_that_passes_costs_nothing(
    three: Three, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    three.sends("worker", "Ship it.")
    three.sends("worker", "And this.")
    three.sends("reviewer", "And read this.")
    _raises(three, monkeypatch, three.app.state.directory, "refuse_unowned_text", times=1)
    _rounds(three, 1)
    assert [t.text for t in three.held()] == ["Ship it.", "And this."]  # the later one waits behind it
    assert len(typed(three.pane("reviewer"))) == 1
    _rounds(three, 1)
    assert [text.rpartition("] ")[2] for text in typed(three.pane("worker"))] == ["Ship it.", "And this."]
    assert typed(three.pane("lead")) == [] and not three.held()
    assert "its delivery failed" not in caplog.text


def test_time_counts_and_not_rounds_and_one_good_try_forgets_it(three: Three, monkeypatch: pytest.MonkeyPatch) -> None:
    three.sends("worker", "Ship it.")
    directory = three.app.state.directory
    with monkeypatch.context() as broken:
        _raises(three, broken, directory, "refuse_unowned_text")
        _rounds(three, 200, seconds=RAISED_SECONDS - 1)
        assert three.held()
    with monkeypatch.context() as asks:
        asks.setattr(directory, "send_if_no_dialog", lambda *_, **__: False)
        _rounds(three, 1)
    _raises(three, monkeypatch, directory, "refuse_unowned_text")
    _rounds(three, 2, seconds=RAISED_SECONDS - 1)
    assert _status(three) == "held" and typed(three.pane("lead")) == []
    three.now += 1
    _rounds(three, 1)
    assert _status(three) == "undeliverable" and not three.app.state.team_tasks._raised
    _rounds(three, 1)
    assert len(typed(three.pane("lead"))) == 1


def test_a_text_that_can_never_be_typed_is_told_at_once(three: Three) -> None:
    tasks, told = three.app.state.team_tasks, []
    tasks.undelivered = lambda task, why: told.append(why)
    at = datetime.now(UTC)
    tasks.repo.add(Task(0, at, None, "x" * (MAX_TEXT + HEAD_ROOM), three.ids["worker"], "Ship it.", "held"))
    three.sends("worker", "And this.")
    _rounds(three, 1)
    assert len(told) == 1 and "before it was typed" in told[0]
    assert len(typed(three.pane("worker"))) == 1 and not three.held()


def test_one_that_went_in_is_delivered_though_the_note_of_it_failed(
    three: Three, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    three.sends("worker", "Ship it.")
    words = f"[muxtower task from lead (lead) · {three.ids['lead']}] Ship it."
    _raises(three, monkeypatch, three.app.state.team_tasks.repo, "update", times=3)
    _rounds(three, 2)
    assert three.held()  # not written down yet
    _rounds(three, 3)
    assert _status(three) == "delivered" and not three.held()
    assert [t.prompt for t in three.app.state.team_tasks.repo.last_delivered()] == [prompt_digest(words)]
    assert len(typed(three.pane("worker"))) == 1 and typed(three.pane("lead")) == []
    assert caplog.text.count("its delivery failed") == 1


def test_one_whose_end_cannot_be_written_down_is_told_later_and_not_tried_again(
    three: Three, monkeypatch: pytest.MonkeyPatch
) -> None:
    three.sends("worker", "Ship it.")
    three.sends("worker", "And this.")
    _raises(three, monkeypatch, three.app.state.directory, "sent_after", times=1)
    _raises(three, monkeypatch, three.app.state.team_tasks.repo, "update", times=2)
    _rounds(three, 2)
    assert [t.text for t in three.held()] == ["Ship it.", "And this."]  # in order: the later one waits behind it
    _rounds(three, 2)
    assert [text.rpartition("] ")[2] for text in typed(three.pane("worker"))] == ["Ship it.", "And this."]
    assert len(typed(three.pane("lead"))) == 1 and not three.held()
    assert three.app.state.team_tasks._broke == {}  # nothing is kept of it


def test_a_session_that_cannot_be_looked_up_holds_up_its_own_tasks_only(
    three: Three, monkeypatch: pytest.MonkeyPatch
) -> None:
    three.sends("worker", "Ship it.")
    three.sends("reviewer", "And read this.")
    _raises(three, monkeypatch, three.app.state.directory, "find", times=1)
    _rounds(three, 1)
    assert typed(three.pane("worker")) == [] and len(typed(three.pane("reviewer"))) == 1
    _rounds(three, 1)
    assert len(typed(three.pane("worker"))) == 1


@pytest.mark.parametrize(
    ("name", "went", "state", "result"),
    [("refuse_unowned_text", 0, RunState.ENDED, RunResult.FAILED), ("sent_after", 1, RunState.TYPING, None)],
)
def test_a_run_that_raises_ends_or_is_looked_for_and_is_never_typed_twice(
    three: Three, monkeypatch: pytest.MonkeyPatch, name: str, went: int, state: RunState, result: RunResult | None
) -> None:
    three.clock += timedelta(minutes=11)
    three.engine.round()
    three.sends("reviewer", "And read this.")
    told: list[str] = []
    three.app.state.team_tasks.undelivered = lambda task, why: told.append(why)
    _raises(three, monkeypatch, three.app.state.directory, name, "timed")
    _rounds(three, 1)
    assert three.run(three.tid).state is (RunState.TYPING if went else RunState.QUEUED)
    _rounds(three, 20, seconds=RAISED_SECONDS)
    assert len(typed(three.pane("timed"))) == went and len(typed(three.pane("reviewer"))) == 1
    run = three.run(three.tid)
    assert (run.state, run.result) == (state, result) and not three.held()
    assert len(told) == (result is RunResult.FAILED)  # one that is looked for is not said to have failed


def test_a_run_s_marks_follow_what_became_of_it(three: Three, monkeypatch: pytest.MonkeyPatch) -> None:
    tasks = three.app.state.team_tasks
    three.clock += timedelta(minutes=11)
    three.engine.round()
    _raises(three, monkeypatch, tasks.repo, "update", "timed", times=1)
    _rounds(three, 1)
    assert three.run(three.tid).state is RunState.GOING and len(typed(three.pane("timed"))) == 1


@pytest.mark.parametrize("raises", [1, 2, 1000])
def test_a_run_s_mark_is_put_back_at_each_raise(three: Three, monkeypatch: pytest.MonkeyPatch, raises: int) -> None:
    """The fault comes while it stands on `typing`: left there it would be looked for, and called not known."""
    tasks = three.app.state.team_tasks
    three.clock += timedelta(minutes=11)
    three.engine.round()
    real, left = tasks.runs.not_typed, [raises]

    def faulty(run_id: int) -> None:
        if left[0]:
            left[0] -= 1
            raise sqlite3.OperationalError("database is locked")
        real(run_id)

    def taken(*_: Any, **__: Any) -> bool:
        raise BoxTaken("text in its box")

    with monkeypatch.context() as broken:
        broken.setattr(tasks.runs, "not_typed", faulty)
        broken.setattr(three.app.state.directory, "send_if_no_dialog", taken)
        _rounds(three, 1)
        assert three.run(three.tid).state is (RunState.QUEUED if raises == 1 else RunState.TYPING)
        _rounds(three, 1)
        assert three.held() and (raises == 1000 or three.run(three.tid).state is RunState.QUEUED)
    _rounds(three, 1)
    assert three.run(three.tid).state is RunState.GOING and len(typed(three.pane("timed"))) == 1


def test_a_run_whose_mark_cannot_be_put_back_at_once_still_ends_as_failed(
    three: Three, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = three.app.state.team_tasks.runs
    three.clock += timedelta(minutes=11)
    three.engine.round()
    real, fault = runs.not_typed, [False]

    def faulty(run_id: int) -> None:  # right after each try, and only then
        if fault.pop():
            fault.append(False)
            raise sqlite3.OperationalError("database is locked")
        fault.append(False)
        real(run_id)

    def taken(*_: Any, **__: Any) -> bool:
        fault[0] = True
        raise BoxTaken("text in its box")

    monkeypatch.setattr(runs, "not_typed", faulty)
    monkeypatch.setattr(three.app.state.directory, "send_if_no_dialog", taken)
    _rounds(three, 20, seconds=RAISED_SECONDS)
    run = three.run(three.tid)
    assert (run.state, run.result) == (RunState.ENDED, RunResult.FAILED)


def test_a_step_before_the_queues_that_raises_does_not_stop_them(
    three: Three, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    tasks = three.app.state.team_tasks

    def raising(*_: Any) -> None:
        raise sqlite3.OperationalError("database is locked")

    for owner, name in ((tasks.repo, "undelivered_as"), (tasks.releases, "look"), (tasks.repo, "last_delivered")):
        caplog.clear()
        tasks.proved("typed-1")
        three.sends("reviewer", f"Read {name}.")
        with monkeypatch.context() as broken:
            broken.setattr(owner, name, raising)
            _rounds(three, 3)
        assert typed(three.pane("reviewer"))[-1].endswith(f"Read {name}.")
        assert caplog.text.count("could not look after") == 1
    assert tasks._faults
    _rounds(three, 1)
    assert not tasks._faults and tasks._proved == []


def test_each_late_proof_and_each_failed_turn_stands_by_itself(three: Three, monkeypatch: pytest.MonkeyPatch) -> None:
    tasks = three.app.state.team_tasks
    for name in ("worker", "reviewer"):
        three.sends(name, "Ship it.")
    for task in three.held():
        task.status, task.typed_id = "undeliverable", f"typed-{task.id}"
        tasks.repo.update(task)
        tasks.proved(task.typed_id)
    with monkeypatch.context() as broken:
        _raises(three, broken, tasks.repo, "update")
        _rounds(three, 1)
        assert (_status(three), _status(three, "reviewer")) == ("undeliverable", "delivered")
    _rounds(three, 1)
    assert _status(three) == "delivered"  # its proof was kept

    error = TurnError(kind=ErrorKind.USAGE_LIMIT, since=datetime.now(UTC), prompt="p")
    for name in ("worker", "reviewer"):
        task = tasks.repo.latest_to([three.ids[name]], 1)[three.ids[name]][0]
        task.prompt = "p"
        tasks.repo.update(task)
        three.says(three.ids[name], state=AgentState.ERROR, pending=PendingAction(state=AgentState.ERROR, error=error))
    monkeypatch.setattr(three.app.state.directory, "limit_read", lambda _: True)
    _raises(three, monkeypatch, tasks.repo, "update")
    _rounds(three, 3)
    told = [text for text in typed(three.pane("lead")) if "its turn" in text]
    assert len(told) == 1 and "reviewer" in told[0]


def test_send_task_does_not_call_a_session_gone_that_is_there(three: Three, monkeypatch: pytest.MonkeyPatch) -> None:
    worker = three.app.state.teams.member(three.app.state.directory.get(three.ids["worker"]))
    monkeypatch.setattr(three.app.state.team_tasks, "send", lambda *_: (None, worker, "undeliverable"))
    said = three.sends("worker", "Ship it.")
    assert said.startswith("Not delivered to worker (worker, ") and said.endswith("a message from muxtower says why.")


def test_a_direct_message_may_be_as_long_too(three: Three) -> None:
    words = "x" * TEXT_CHARS
    said = _tool(three.client, three.token, "send_message", session_id=three.ids["worker"], text=words)
    assert said.startswith("Typed into worker")
    [long] = typed(three.pane("worker"))
    assert long.startswith("[muxtower message from lead (lead)") and long.endswith(words)


def test_one_that_may_have_gone_in_is_told_as_that(three: Three, monkeypatch: pytest.MonkeyPatch) -> None:
    three.sends("worker", "Ship it.")
    _raises(three, monkeypatch, three.app.state.directory, "send_if_no_dialog")
    causes = three.app.state.team_tasks.causes
    _raises(three, monkeypatch, causes, "came")
    _rounds(three)
    assert typed(three.pane("lead"))[0].endswith("look there before you send it again.")
