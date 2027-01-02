"""What sessions watch is kept over a restart (`sessions/watch_store.py`): who watches whom, what each was told, and the
events not told yet. A session or a watcher not listed for a while after a start is waited for; and what waits goes in
parts that fit in one message."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.mcp.caller import CALLER, Caller
from muxtower.sessions.archive_reminder import Reminder
from muxtower.sessions.models import CreateSession
from muxtower.sessions.watch_store import KEEP
from tests.fakes import FakeTmux

pytestmark = pytest.mark.usefixtures("signed_in")
ON_A_PROMPT = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {}}


def done(text: str) -> dict[str, Any]:
    return {"hook_event_name": "Stop", "last_assistant_message": text}


class Two:
    """A session that watches another, on a daemon that can be started again."""

    def __init__(self, make_app: Callable[..., FastAPI], tmux: FakeTmux, cwd: Path) -> None:
        self.make_app, self.tmux, self.cwd = make_app, tmux, cwd
        self.restart()
        self.lead, self.worker = self.new("lead"), self.new("worker")
        self.hook(self.lead, done("ok"))
        self.call("watch_session", session_id=self.worker)

    def restart(self) -> None:
        self.app = self.make_app()
        self.watches = self.app.state.watches

    def new(self, name: str) -> str:
        made = self.app.state.sessions.create(CreateSession(runtime="claude", cwd=str(self.cwd), name=name))
        return str(made.id)

    def call(self, name: str, **args: Any) -> str:
        CALLER.set(Caller(f"session {self.lead}", self.lead))
        tool = self.app.state.mcp.tools[name]
        return str(tool.run(tool.args(**args)))

    def _pane(self, session_id: str) -> Any:
        return next(p for p in self.tmux.panes.values() if p.env.get("MUXTOWER_SESSION_ID") == session_id)

    def hook(self, session_id: str, event: dict[str, Any]) -> None:
        token = self._pane(session_id).env["MUXTOWER_HOOK_TOKEN"]
        headers = {"Authorization": f"Bearer {token}", "X-Muxtower-Session": session_id}
        assert TestClient(self.app).post("/v1/hooks/claude-code", json=event, headers=headers).status_code == 200

    def look(self) -> None:
        self.watches.updates()
        self.watches.deliver()

    def told(self) -> list[str]:
        """The messages with events typed into the watcher, in all its time."""
        return [text for _, text in self._pane(self.lead).sent if text.startswith("[muxtower event")]


@pytest.fixture
def two(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> Two:
    return Two(make_app, tmux, tmp_path)


def test_a_watch_goes_on_after_a_restart(two: Two) -> None:
    two.restart()
    two.hook(two.worker, done("Built it."))
    two.look()
    two.look()
    [told] = two.told()
    assert two.worker in told and "Built it." in told


def test_an_event_not_told_yet_is_told_after_a_restart_and_the_numbers_go_on(two: Two) -> None:
    two.hook(two.lead, ON_A_PROMPT)
    two.hook(two.worker, done("One."))
    two.look()
    assert two.told() == []
    two.restart()
    assert "[muxtower event #1 " in two.call("list_events", after=0)
    two.hook(two.lead, done("ok"))
    two.look()
    [told] = two.told()
    assert told.startswith("[muxtower event #1 ") and "One." in told
    two.restart()  # told is told
    two.hook(two.worker, done("Two."))
    two.look()
    assert len(two.told()) == 2 and two.told()[1].startswith("[muxtower event #2 ") and "One." not in two.told()[1]
    assert "#2" in two.call("list_events", after=1)


def test_a_long_wait_is_told_in_parts_that_fit(two: Two) -> None:
    two.hook(two.lead, ON_A_PROMPT)
    for n in range(45):
        two.hook(two.worker, done(f"Part {n} " + "word " * 80))
        two.watches.updates()
    two.hook(two.lead, done("ok"))
    for _ in range(6):
        two.watches.deliver()
    told = two.told()
    assert len(told) > 2 and all(len(text) <= 15_000 and text.count("[muxtower event #") <= 20 for text in told)
    said = " | ".join(told)
    assert [said.count(f"[muxtower event #{n} ") for n in range(1, 46)] == [1] * 45
    assert said.index("Part 0 ") < said.index("Part 20 ") < said.index("Part 44 ")  # in their order


def rows(two: Two, sql: str) -> list[tuple[Any, ...]]:
    with two.watches.store.db.connect() as conn:
        return [tuple(r) for r in conn.execute(sql)]


def test_what_was_told_before_a_restart_is_not_told_again(two: Two) -> None:
    two.hook(two.worker, done("One."))
    two.look()
    two.restart()
    two.hook(two.worker, {"hook_event_name": "UserPromptSubmit"})
    two.look()
    assert len(two.told()) == 1


def test_an_event_and_the_mark_it_comes_from_are_written_together(two: Two, monkeypatch: pytest.MonkeyPatch) -> None:
    before = rows(two, "SELECT mark FROM watches")

    def full(*_: Any) -> None:
        raise OSError("the disk is full")

    with monkeypatch.context() as at_work:
        at_work.setattr(two.watches.store, "add", full)
        two.hook(two.worker, done("One."))
        with pytest.raises(OSError, match="full"):
            two.watches.updates()
    assert rows(two, "SELECT mark FROM watches") == before and two.watches.recorded(two.lead, 0) == []
    two.look()  # nothing was taken for told: found again
    [told] = two.told()
    assert told.startswith("[muxtower event #1 ") and "One." in told
    assert rows(two, "SELECT mark FROM watches") != before


def test_a_mark_is_written_only_when_it_changed(two: Two, monkeypatch: pytest.MonkeyPatch) -> None:
    two.look()
    written: list[Any] = []
    keep = two.watches.store.keep
    monkeypatch.setattr(two.watches.store, "keep", lambda *a: written.append(a) or keep(*a))
    two.look()
    two.look()
    assert written == []
    two.hook(two.worker, done("One."))
    two.look()
    two.look()
    assert len(written) == 1


def test_stopped_watching_or_forgotten_stays_so(two: Two) -> None:
    two.hook(two.worker, done("One."))
    two.look()
    two.call("unwatch_session", session_id=two.worker)
    two.restart()
    two.hook(two.worker, done("Two."))
    two.look()
    assert len(two.told()) == 1 and "#1" in two.call("list_events", after=0)  # what it was told is still there
    two.call("watch_session", session_id=two.worker)
    two.watches.forget(two.lead)
    assert rows(two, "SELECT * FROM watches") == rows(two, "SELECT * FROM watch_events") == []
    two.restart()
    two.call("watch_session", session_id=two.worker)
    two.hook(two.worker, done("Three."))
    two.look()
    assert two.told()[-1].startswith("[muxtower event #2 ")  # no number comes twice


def test_stopped_while_it_is_looked_at_it_is_neither_told_nor_kept(two: Two, monkeypatch: pytest.MonkeyPatch) -> None:
    news = two.watches.turns.news

    def meanwhile(*args: Any) -> Any:
        found = news(*args)
        two.call("unwatch_session", session_id=two.worker)
        return found

    monkeypatch.setattr(two.watches.turns, "news", meanwhile)
    two.hook(two.worker, done("One."))
    two.look()
    assert two.told() == [] and rows(two, "SELECT * FROM watches") == rows(two, "SELECT * FROM watch_events") == []


def test_its_latest_events_are_kept(two: Two) -> None:
    for n in range(1, KEEP + 6):
        two.hook(two.worker, done(f"Part {n}."))
        two.watches.updates()
    [(count, first)] = rows(two, "SELECT COUNT(*), MIN(number) FROM watch_events")
    assert (count, first) == (KEEP, 6)
    here = [t.number for t in two.watches.recorded(two.lead, 0, 200)]
    two.restart()
    assert [t.number for t in two.watches.recorded(two.lead, 0, 200)] == here == list(range(6, KEEP + 6))


@pytest.mark.parametrize("mark", ["not json", "null", '{"state": "idle"}', '{"state": 1, "cursor": 1, "told": {}}'])
def test_a_mark_that_cannot_be_read_is_a_new_baseline(two: Two, mark: str) -> None:
    two.hook(two.worker, done("One."))
    with two.watches.store.db.connect() as conn:
        conn.execute("UPDATE watches SET mark = ?", (mark,))
    two.restart()
    assert two.watches._holding  # looked at again, though nothing changes
    two.look()
    two.look()
    assert two.told() == []
    two.hook(two.worker, done("Two."))
    two.look()
    [told] = two.told()
    assert "Two." in told


def test_that_it_started_it_is_said_once_also_over_a_restart(two: Two) -> None:
    asked: list[str] = []

    def reminds() -> None:
        two.watches.reminder = lambda watcher, _: asked.append(watcher) or Reminder.SAY  # type: ignore[func-returns-value]

    reminds()
    two.hook(two.worker, done("One."))
    two.look()
    two.restart()
    reminds()
    two.hook(two.worker, done("Two."))
    two.look()
    assert [("you started it" in text) for text in two.told()] == [True, False] and len(asked) == 1


def test_one_line_too_long_for_a_message_holds_up_nothing(two: Two) -> None:
    two.hook(two.lead, ON_A_PROMPT)
    two.hook(two.worker, done("One."))
    two.watches.updates()
    two.watches._watchers[two.lead].events[0].line += "x" * 30_000
    two.hook(two.worker, done("Two."))
    two.watches.updates()
    two.hook(two.lead, done("ok"))
    two.watches.deliver()
    two.watches.deliver()
    assert [len(text) == 15_000 for text in two.told()] == [True, False] and "Two." in two.told()[1]
