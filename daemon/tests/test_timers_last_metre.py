"""A run on its way into its session: its text is typed once at most, whatever stops in between, and found again in the
conversation by its first line. A set clock, a made-up session. Made-up data only."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.errors import BoxTaken, Conflict, NotSent, Unavailable
from muxtower.nodes.repository import NodeRecord, SqliteNodeRepository
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import Conversation, ConversationItem, ConversationItemKind, CreateSession
from muxtower.teams.ports import Task
from muxtower.terminal.models import SendInput
from muxtower.triggers.engine import TimerEngine
from muxtower.triggers.plans import EndReason, RunState
from tests.fakes import FakeTmux
from tests.test_submit import box
from tests.timers import NOON, Hub

ONCE = {"kind": "once", "at": "2027-01-04T13:10:00"}


class Metre(Hub):
    """What goes into a session, and what a test lets become of it."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path) -> None:
        super().__init__(app, tmux, folder)
        self.tasks = app.state.team_tasks
        self.undelivered: list[str] = []
        self.tasks.undelivered = lambda task, why: self.undelivered.append(why)
        self.keys: list[str] = []
        self.to: list[str] = []
        self.held_now = self.tasks.repo.held
        self.answers: list[Any] = []  # of the next sends: an error, or whether it went (True when none is left)
        self.sent: bool | None = True
        self.talk: list[str] = []  # the prompts in its conversation
        self.during: Callable[[], object] = lambda: None
        self.directory = app.state.directory
        self.directory.send_if_no_dialog = self.send
        self.directory.sent_after = lambda sid, mark: self.sent
        self.directory.conversation = self.conversation

    def send(self, session_id: str, body: SendInput, key: str | None = None) -> bool:
        self.during()
        answer = self.answers.pop(0) if self.answers else True
        if isinstance(answer, Exception):
            raise answer
        if answer:
            self.keys.append(body.text or "")
            self.to.append(session_id)
        return bool(answer)

    def conversation(self, session_id: str, after: int, limit: int) -> Conversation:
        items = [ConversationItem(seq=n, kind=ConversationItemKind.PROMPT, text=t) for n, t in enumerate(self.talk, 1)]
        return Conversation(session_id=session_id, items=items, latest_seq=len(items))

    def due(self, **plan: Any) -> str:
        """A timer whose first run stands among its session's tasks."""
        tid = self.timer(self.agent(), **plan)
        self.at(10)
        assert self.run(tid).state is RunState.QUEUED
        return tid

    def stale(self) -> list[Task]:
        """The delivery has read its queue, and now sends one by one: what it holds."""
        held: list[Task] = self.held_now()
        self.tasks.repo.held = lambda: held
        return held

    def again(self) -> None:
        """Started again: nothing in memory is left."""
        self.engine = TimerEngine(self.service, self.tasks)
        self.engine.clock = lambda: self.seconds
        self.tasks.runs = self.engine.metre

    def state(self, trigger_id: str) -> tuple[str, str | None]:
        run = self.run(trigger_id)
        return str(run.state), run.result and str(run.result)


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Metre:
    return Metre(app, tmux, tmp_path)


def test_delivered_it_is_going(hub: Metre) -> None:
    tid = hub.due()
    marks: list[tuple[str, str | None]] = []
    hub.during = lambda: marks.append(hub.state(tid))
    hub.tasks.deliver()
    assert marks == [("typing", None)] and hub.state(tid) == ("going", None)
    assert [k.splitlines()[0] for k in hub.keys] == ["[trigger check-ci] Run 1, planned 13:10. "
                                                     "The owner's trigger, every 10 min."]  # fmt: skip


def test_it_goes_through_the_real_box(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    hub = Hub(app, tmux, tmp_path)
    agent = hub.agent()
    tid = hub.timer(agent)
    pane = next(iter(tmux.panes.values()))
    hub.at(10)
    pane.screen = box("a draft")
    app.state.team_tasks.deliver()
    assert str(hub.run(tid).state) == "queued" and hub.held()[0].held_reason == "input_box"
    pane.screen = box("")
    app.state.team_tasks.deliver()
    typed = [text for kind, text in pane.sent if kind in ("text", "paste")]
    assert len(typed) == 1 and typed[0].startswith("[trigger check-ci] Run 1,") and hub.held() == []


@pytest.mark.parametrize(
    "answer", [False, BoxTaken("a draft"), Conflict("build-box is offline"), NotSent("build-box is not connected")]
)
def test_clearly_not_typed_it_stays_among_the_tasks_and_goes_later(hub: Metre, answer: Any) -> None:
    tid = hub.due()
    hub.answers = [answer]
    hub.tasks.deliver()
    assert hub.state(tid) == ("queued", None) and len(hub.held()) == 1 and hub.keys == []
    hub.tasks.deliver()
    assert hub.state(tid) == ("going", None) and len(hub.keys) == 1


@pytest.mark.parametrize("there", [True, False])
def test_an_unclear_answer_is_never_typed_again_but_looked_for(hub: Metre, there: bool) -> None:
    tid = hub.due()
    hub.answers = [Unavailable("build-box did not answer in time")]
    hub.tasks.deliver(), hub.tasks.deliver()
    assert hub.state(tid) == ("typing", None) and hub.held() == [] and hub.keys == []
    assert hub.at(11) == hub.clock + timedelta(seconds=5)  # looked for again soon
    hub.talk = ["[trigger check-ci] Run 11, planned 13:00.\nAnother", "please say [trigger check-ci] Run 1, now"]
    hub.seconds = 59
    hub.at(12)
    assert hub.state(tid) == ("typing", None)
    if there:
        hub.talk.append("[trigger check-ci] Run 1, planned 13:10. The owner's trigger, every 10 min.\nLook at the CI")
    hub.seconds = 61
    hub.at(13)
    assert hub.state(tid) == (("going", None) if there else ("ended", "not_known"))
    assert hub.pushes == [] and hub.undelivered == []  # a repeating one takes its next time
    hub.tasks.deliver()
    assert hub.keys == []


@pytest.mark.parametrize("mark", ["waiting", "queued", "typing", "going"])
def test_stopped_at_each_mark_it_is_typed_once(hub: Metre, mark: str) -> None:
    agent = hub.agent()
    tid = hub.timer(agent)
    if mark == "waiting":
        hub.says(agent, state=AgentState.BUSY)
    hub.at(10)
    if mark == "typing":  # stopped after the keys, before anything was written of it

        class Stopped(BaseException):
            pass

        def stop(session_id: str, body: SendInput, key: str | None = None) -> bool:
            hub.keys.append(body.text or "")
            raise Stopped

        hub.directory.send_if_no_dialog = stop
        with pytest.raises(Stopped):
            hub.tasks.deliver()
        hub.directory.send_if_no_dialog = hub.send
        assert len(hub.held()) == 1  # its task still waits: only the mark keeps it from being typed again
    if mark == "going":
        hub.tasks.deliver()
    assert hub.run(tid).state == mark
    hub.again()
    hub.says(agent)
    hub.talk = list(hub.keys)
    for minute in (11, 12):
        hub.at(minute), hub.tasks.deliver()
    assert hub.state(tid) == ("going", None) and len(hub.keys) == 1 and len(hub.runs(tid)) == 1
    assert hub.held() == [] and hub.undelivered == []


def test_one_being_typed_now_is_not_looked_for(hub: Metre) -> None:
    tid = hub.due()
    states = []

    def round_meanwhile() -> None:
        hub.at(11)
        hub.seconds += 100
        hub.at(12)
        states.append(hub.state(tid))

    hub.during = round_meanwhile
    hub.tasks.deliver()
    assert states == [("typing", None)] and hub.state(tid) == ("going", None)


def test_while_its_machine_is_away_the_minute_does_not_run(hub: Metre) -> None:
    tid = hub.due()
    hub.answers = [Unavailable("build-box disconnected")]
    hub.tasks.deliver()
    session_id = hub.run(tid).session_id or ""
    hub.says(session_id, offline=True)
    for n in range(5):
        hub.seconds += 600
        hub.at(11 + n)
    assert hub.state(tid) == ("typing", None)
    hub.says(session_id)
    hub.talk = ["[trigger check-ci] Run 1, planned 13:10."]
    hub.at(17)
    assert hub.state(tid) == ("going", None)


def test_a_single_time_not_known_is_pushed_once(hub: Metre) -> None:
    tid = hub.due(when=ONCE)
    hub.answers = [Unavailable("no answer")]
    hub.tasks.deliver(), hub.at(11)
    hub.seconds = 61
    hub.at(12), hub.at(13)
    assert hub.state(tid) == ("ended", "not_known")
    assert hub.get(tid).plan.ended.why is EndReason.ONCE  # type: ignore[union-attr]
    assert [name for name, _ in hub.pushes] == ["check-ci"] and "cannot be told" in hub.pushes[0][1]


@pytest.mark.parametrize("proved", [True, False])
def test_its_enter_not_taken_is_told_as_today_and_found_when_it_goes(hub: Metre, proved: bool) -> None:
    tid = hub.due(when=ONCE)
    hub.sent = False
    hub.directory.typed_id = lambda sid: "typed-1"
    hub.tasks.deliver()
    assert (
        hub.state(tid) == ("typing", None) and len(hub.undelivered) == 1 and "Enter was not taken" in hub.undelivered[0]
    )
    if proved:
        hub.tasks.proved("typed-1")
        hub.tasks.deliver()
        assert hub.state(tid) == ("going", None)
        return
    hub.at(11)
    hub.seconds = 61
    hub.at(12)
    assert hub.state(tid) == ("ended", "not_known") and hub.pushes == [] and len(hub.keys) == 1  # told once already


# --- archived, paused, deleted meanwhile ------------------------------------------------------------------


@pytest.mark.parametrize("gone", [False, True])
def test_archived_or_gone_while_it_stands_among_the_tasks_it_waits_again(hub: Metre, gone: bool) -> None:
    tid = hub.due(ends={"runs": 1})
    agent = hub.run(tid).session_id or ""
    assert hub.get(tid).plan.runs == 1 and "last run" in hub.held()[0].text  # type: ignore[union-attr]
    hub.engine.continuing = lambda sid: True
    if gone:
        hub.unlisted.add(agent)
    else:
        hub.says(agent, archived_at=NOON)
    hub.tasks.deliver()
    run = hub.run(tid)
    assert (run.state, run.number, run.handed_at) == (RunState.WAITING, None, None) and hub.held() == []
    assert hub.get(tid).plan.runs == 0 and hub.undelivered == []  # type: ignore[union-attr]
    new = hub.agent("new")
    hub.store.reaim(agent, new)
    hub.at(12), hub.tasks.deliver()
    assert hub.state(tid) == ("going", None) and hub.run(tid).session_id == new and hub.run(tid).number == 1
    assert len(hub.keys) == 1 and "This is the last run (1 of 1)" in hub.keys[0]


def test_paused_before_it_is_typed_it_does_not_go_in(hub: Metre) -> None:
    tid = hub.due()
    hub.patch(tid, enabled=False)
    hub.tasks.deliver()
    assert hub.runs(tid) == [(None, "ended", "skipped", "paused", 1)] and hub.keys == [] and hub.held() == []
    assert hub.get(tid).plan.runs == 0  # type: ignore[union-attr]
    hub.patch(tid, enabled=True)
    hub.at(20), hub.tasks.deliver()
    assert hub.run(tid).number == 1 and hub.get(tid).plan.runs == 1  # type: ignore[union-attr]


@pytest.mark.parametrize("column", ["enabled = 0", "approval = 'rejected'"])
def test_switched_off_by_an_older_daemon_behind_a_draft_it_does_not_go_in(hub: Metre, column: str) -> None:
    """The last look, just before it is typed: no plan was touched."""
    tid = hub.due()
    hub.answers = [BoxTaken("a draft")]
    hub.tasks.deliver()
    with hub.store.db.connect() as conn:
        conn.execute(f"UPDATE triggers SET {column}")  # noqa: S608
    hub.tasks.deliver()
    assert hub.keys == [] and hub.held() == []
    hub.at(11)
    assert hub.runs(tid) == [(None, "ended", "skipped", "paused", 1)]


def test_changed_while_it_stands_behind_a_draft_it_goes_in_as_it_is_now(hub: Metre) -> None:
    tid, other = hub.due(), hub.agent("other")
    hub.answers = [BoxTaken("a draft")]
    hub.tasks.deliver()
    hub.patch(tid, instruction="Look at the release", action={"kind": "deliver", "to": other})
    hub.tasks.deliver()
    assert hub.keys == []
    hub.at(11), hub.tasks.deliver()
    assert len(hub.keys) == 1 and "Look at the release" in hub.keys[0] and hub.run(tid).session_id == other
    assert (hub.run(tid).number, hub.get(tid).plan.runs) == (1, 1)  # type: ignore[union-attr]


def test_another_plan_while_it_stands_behind_a_draft_drops_it(hub: Metre) -> None:
    tid = hub.due()
    hub.patch(tid, plan={"when": {"kind": "every", "seconds": 1200}})
    hub.tasks.deliver()
    assert hub.keys == [] and hub.runs(tid) == [(None, "ended", "skipped", "ended", 1)]
    assert hub.get(tid).plan.runs == 0  # type: ignore[union-attr]


# --- the delivery's copy of the queue is old ----------------------------------------------------------------


def test_a_task_that_comes_after_one_given_back_is_not_written_over(hub: Metre) -> None:
    tid = hub.due()
    agent, stale = hub.run(tid).session_id or "", hub.stale()
    hub.patch(tid, instruction="Look at the release")
    task = hub.tasks.repo.add(Task(0, NOON, "mate", "Mate", agent, "Please build it", "held"))
    assert task.id > stale[0].id
    hub.tasks.deliver()
    hub.tasks.repo.held = hub.held_now
    assert [t.text for t in hub.held()] == ["Please build it"] and hub.keys == []
    hub.tasks.deliver()
    assert len(hub.keys) == 1 and "Please build it" in hub.keys[0]


@pytest.mark.parametrize("meanwhile", ["quiet", "fresh_start", "refused", "archived", "gone"])
def test_handed_over_anew_before_the_old_copy_comes_up(hub: Metre, meanwhile: str) -> None:
    tid, other = hub.due(), hub.agent("other")
    old = hub.run(tid).session_id or ""
    hub.stale()
    hub.patch(tid, instruction="Look at the release", action={"kind": "deliver", "to": other})
    hub.at(11)
    said: dict[str, dict[str, Any]] = {
        "fresh_start": {"fresh_start": "clearing"},
        "refused": {"login_terminal": True},
        "archived": {"archived_at": NOON},
    }
    hub.says(old, **said.get(meanwhile, {}))
    if meanwhile == "gone":
        hub.unlisted.add(old)
    hub.tasks.deliver()
    assert hub.keys == [] and hub.state(tid) == ("queued", None)
    hub.tasks.repo.held = hub.held_now
    assert [t.to_id for t in hub.held()] == [other]
    hub.tasks.deliver(), hub.tasks.deliver()
    assert len(hub.keys) == 1 and "Look at the release" in hub.keys[0] and hub.to == [other]
    assert hub.state(tid) == ("going", None) and hub.run(tid).number == 1 and hub.undelivered == []


def test_its_session_went_on_as_another_before_the_old_copy_comes_up(hub: Metre) -> None:
    tid, new = hub.due(), hub.agent("new")
    hub.stale()
    hub.store.reaim(hub.run(tid).session_id or "", new)
    hub.tasks.deliver()
    assert hub.keys == []
    hub.tasks.repo.held = hub.held_now
    hub.tasks.deliver()
    assert hub.to == [new] and hub.state(tid) == ("going", None)


def test_a_delivery_that_ends_while_a_round_looks_is_judged_as_it_is_now(hub: Metre) -> None:
    tid = hub.due(when=ONCE)
    opened = hub.store.runs.open
    old: list[Any] = []
    hub.during = lambda: old.extend(opened())  # the round read its runs while this one was being typed
    hub.answers = [BoxTaken("a draft")]
    hub.tasks.deliver()
    assert old[0].state is RunState.TYPING
    hub.store.runs.open = lambda: old
    for _ in range(3):
        hub.at(11)
        hub.seconds += 61
    hub.store.runs.open = opened
    assert hub.state(tid) == ("queued", None) and hub.pushes == []
    hub.tasks.deliver()
    assert hub.state(tid) == ("going", None) and len(hub.keys) == 1


def test_a_conversation_slow_to_read_holds_no_other_timer_up(hub: Metre) -> None:
    slow = hub.timer(hub.agent("slow"), "a-slow")
    hub.at(10)
    hub.answers = [Unavailable("no answer")]
    hub.tasks.deliver()
    agent = hub.agent("other")
    quick = hub.timer(agent, "b-quick", when={"kind": "once", "at": "2027-01-04T13:12:00"})
    seen: list[str] = []

    def conversation(session_id: str, after: int, limit: int) -> Conversation:
        seen.append(str(hub.run(quick).state))
        return hub.conversation(session_id, after, limit)

    hub.directory.conversation = conversation
    hub.at(12)
    assert seen == ["queued"] and hub.state(slow) == ("typing", None)


def test_two_timers_of_one_session_go_in_one_after_the_other(hub: Metre) -> None:
    agent = hub.agent()
    first, second = hub.timer(agent, "a-first"), hub.timer(agent, "b-second")
    hub.at(10), hub.tasks.deliver()
    hub.at(11), hub.tasks.deliver()  # still listed as idle
    assert hub.state(first) == ("going", None) and hub.runs(second)[0] == (None, "waiting", None, "busy", 1)
    hub.over(first)
    hub.at(12), hub.tasks.deliver()
    assert hub.state(second) == ("going", None) and len(hub.keys) == 2


def test_one_being_typed_is_not_put_back(hub: Metre) -> None:
    tid = hub.due()

    def pause() -> None:
        hub.patch(tid, enabled=False)
        assert hub.store.runs.give_back(hub.run(tid).id) is False
        assert len(hub.held()) == 1 and hub.get(tid).plan.runs == 1  # type: ignore[union-attr]

    hub.during = pause
    hub.tasks.deliver()
    assert hub.state(tid) == ("going", None) and len(hub.keys) == 1


@pytest.mark.parametrize("read", [False, True])
def test_deleted_while_its_task_waits_it_is_not_typed(hub: Metre, read: bool) -> None:
    tid = hub.due()
    if read:  # the delivery has read its queue already
        held = hub.tasks.repo.held()
        hub.tasks.repo.held = lambda: held
    hub.store.delete(tid)
    hub.tasks.deliver()
    assert hub.keys == [] and hub.undelivered == [] and hub.store.runs.open() == []


def test_a_task_an_older_daemon_delivered_is_going(hub: Metre) -> None:
    """It knows no marks: the run still stands on queued."""
    tid = hub.due()
    hub.taken()
    hub.again()
    hub.at(11)
    assert hub.state(tid) == ("going", None)


def test_what_its_session_would_run_as_a_command_ends_it_as_failed(hub: Metre) -> None:
    tid = hub.due()
    hub.says(hub.run(tid).session_id or "", login_terminal=True)
    hub.tasks.deliver()
    assert hub.state(tid) == ("ended", "failed") and hub.keys == []


@pytest.mark.parametrize("once", [True, False])
def test_a_single_time_refused_before_it_is_handed_over_is_told(hub: Metre, once: bool) -> None:
    """Nothing else would say that the owner's reminder is lost."""
    tid = hub.timer(hub.agent(), **({"when": ONCE} if once else {}))
    hub.says(hub.store.get(tid).action.to, login_terminal=True)
    hub.at(10), hub.at(11)
    assert hub.state(tid) == ("ended", "failed") and hub.keys == [] and hub.held() == []
    assert [name for name, _ in hub.pushes] == (["check-ci"] if once else [])
    assert not once or "failed before it was sent (" in hub.pushes[0][1]


def test_a_single_time_refused_among_the_tasks_is_told_once(hub: Metre) -> None:
    """By the push any undelivered task has."""
    tid, told = hub.due(when=ONCE), []
    hub.tasks.undelivered = lambda task, why: told.append(task.run_id)
    hub.says(hub.run(tid).session_id or "", login_terminal=True)
    hub.tasks.deliver(), hub.at(11)
    assert hub.state(tid) == ("ended", "failed") and told == [hub.run(tid).id] and hub.pushes == []


# --- a hub started again ----------------------------------------------------------------------------------


def test_a_session_on_a_computer_that_has_not_linked_since_the_start_is_waited_for(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    """The hub keeps what each computer reported last: its sessions are known, and offline."""
    first = make_app()
    session = first.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="builder"))
    nodes = SqliteNodeRepository(first.state.triggers.db)
    nodes.add(NodeRecord("build-box", "hash", datetime.now(UTC)))
    told = session.model_dump(mode="json") | {"id": "abc", "name": "far"}
    nodes.save(NodeRecord("build-box", "hash", datetime.now(UTC), sessions=[told]))
    hub = Hub(make_app(), tmux, tmp_path)
    hub.app.state.teams.set_role("build-box~abc", "keeper", None)
    hub.app.state.teams.set_project("build-box~abc", "acme/deals")
    by_id, by_role = hub.timer("build-box~abc", "by-id"), hub.timer("keeper@acme/deals", "by-role")
    for minute in (10, 13, 40):
        hub.seconds += 200
        hub.at(minute)
    for tid in (by_id, by_role):
        assert hub.runs(tid)[0] == (None, "waiting", None, "offline", 1)
    assert hub.pushes == [] and hub.held() == []
