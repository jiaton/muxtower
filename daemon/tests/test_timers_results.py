"""How a run ends and what is told of it, with a made-up agent that answers in the ways that matter: says nothing new,
says done, never says anything, forgets it once, says it late or for another's run, fails, asks. A set clock, no real
waiting. Made-up data only."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict, Unavailable
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.decorate import decorate
from muxtower.sessions.failures import prompt_digest
from muxtower.sessions.models import (
    Conversation,
    ConversationItem,
    ConversationItemKind,
    NotifyLevel,
    PendingAction,
    StateSource,
    TurnError,
)
from muxtower.sessions.turns import TurnWatcher
from muxtower.triggers import results
from muxtower.triggers.plans import EndReason, PausedBy, RunState
from tests.fakes import FakeTmux
from tests.test_push import SUB, FakeSender
from tests.test_timers_last_metre import ONCE, Metre
from tests.timers import NOON

PROMPT, REPLY = ConversationItemKind.PROMPT, ConversationItemKind.REPLY
BUSY, IDLE, ERROR = AgentState.BUSY, AgentState.IDLE, AgentState.ERROR


class Agent(Metre):
    """A hub whose one agent answers as a test says."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path) -> None:
        super().__init__(app, tmux, folder)
        self.items: list[tuple[ConversationItemKind, str]] = []
        self.announced: list[str] = []  # the push of a finished turn
        self.late: list[str] = []  # pushed when the hour is over
        self.mono = 0.0
        self.sid = self.agent()
        self.marks = self.directory.marks
        self.wire()

    def wire(self) -> None:
        was = self.app.state.timer_engine.results
        self.results = self.engine.results
        for name in ("finished", "quiet", "pass_on_read", "seen_at"):
            setattr(self.results, name, getattr(was, name))
        self.directory.quieting = self.results.quieting
        self.results.announce = self.results.announce_run = self.announced.append
        self.results.push_held = lambda sid, text: self.late.append(text)
        self.watcher = TurnWatcher(self.directory.turn_finished, self.results)
        self.engine.settling = self.watcher.settling

    def again(self) -> None:
        super().again()
        self.wire()

    def conversation(self, session_id: str, after: int, limit: int) -> Conversation:
        items = [ConversationItem(seq=n, kind=k, text=t) for n, (k, t) in enumerate(self.items, 1)][-limit:]
        return Conversation(session_id=session_id, items=items, latest_seq=len(items))

    def shows(self, state: AgentState = IDLE, seconds: float = 0, **fields: Any) -> None:
        """That state for so long, looked at every two seconds as the loop does."""
        self.says(self.sid, state=state, **fields)
        end = self.mono + seconds
        while True:
            for sid in self.watcher.look(self.directory.list(), self.mono):  # as `run_loop`
                self.directory.turn_finished(sid)
                self.announced.append(f"turn of {sid}")
            if self.mono >= end:
                return
            self.mono += 2

    def starts(self, tid: str, minute: float) -> None:
        """Its time comes, and its text goes in."""
        self.at(minute)
        self.tasks.deliver()
        assert self.run(tid).state is RunState.GOING, self.runs(tid)
        self.items.append((PROMPT, self.keys[-1]))

    def turn(self, tid: str, minute: float, reply: str = "All is well", say: str | None = None, busy: int = 2) -> None:
        self.starts(tid, minute)
        self.shows(BUSY, busy)
        if say:
            getattr(self.results, say)(self.sid, self.get(tid).name)
        self.items.append((REPLY, reply))
        self.shows(IDLE, 8)

    def tries_again(self) -> None:
        """After a failed turn a task goes in at once."""
        self.tasks.releases.due = lambda session: True
        self.tasks.releases.through = lambda session, send: send()

    def result(self, tid: str) -> str:
        run = self.run(tid)
        return str(run.result) if run.state is RunState.ENDED else str(run.state)

    def flagged(self) -> bool:
        """Unread in the lists, where its source (a node) says so by itself."""
        session = self.directory.local.get(self.sid).model_copy(update={"unread": True, "output_at": self.clock})
        return decorate(session, self.directory).unread

    def unread(self) -> bool:
        return bool(self.marks.unread(self.sid, False, NOON))

    def fails(self, kind: ErrorKind = ErrorKind.UNKNOWN, prompt: str | None = None, seconds: float = 8) -> None:
        error = TurnError(kind=kind, since=self.clock + timedelta(seconds=1), prompt=prompt)
        self.shows(ERROR, seconds, pending=PendingAction(state=ERROR, detail="It broke", error=error))


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Agent:
    return Agent(app, tmux, tmp_path)


# --- the agent's ways --------------------------------------------------------------------------------------


def test_nothing_new_neither_pushes_nor_marks(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    for minute in (10, 20, 30):
        hub.turn(tid, minute, say="nothing_new", busy=10)
        assert hub.result(tid) == "nothing_new" and hub.announced == [] and not hub.unread()
    assert hub.at(31) == NOON + timedelta(minutes=40) and hub.late == [] and hub.pushes == []


@pytest.mark.parametrize("opened", [False, True])
def test_unread_before_stays_so_unless_opened_since(hub: Agent, opened: bool) -> None:
    tid = hub.timer(hub.sid)
    hub.says(hub.sid, unread=True)
    hub.starts(tid, 10)
    seen: list[str] = []
    hub.results.quiet = lambda sid, at: seen.append(sid)
    if opened:
        hub.marks.seen(hub.sid, hub.clock + timedelta(seconds=5))
    hub.results.nothing_new(hub.sid, "check-ci")
    hub.shows(BUSY, 4)
    hub.shows(IDLE, 8)
    assert hub.result(tid) == "nothing_new" and seen == ([hub.sid] if opened else [])


@pytest.mark.parametrize("busy", [2, 30])
def test_a_plain_finish_is_told_once_however_short_its_turn(hub: Agent, busy: int) -> None:
    tid = hub.timer(hub.sid)
    hub.turn(tid, 10, busy=busy)
    assert hub.result(tid) == "finished" and hub.announced == [hub.sid] and hub.unread()
    hub.shows(IDLE, 60)
    assert len(hub.announced) == 1


def test_done_ends_the_agents_own_and_pushes(hub: Agent) -> None:
    tid = hub.own_timer(hub.sid)
    hub.turn(tid, 10)
    hub.turn(tid, 20, say="done")
    assert hub.get(tid).plan.ended.why is EndReason.DONE  # type: ignore[union-attr]
    assert hub.result(tid) == "finished" and len(hub.runs(tid)) == 2 and len(hub.announced) == 2


@pytest.mark.parametrize("its_end", [True, False])
def test_done_ends_the_owners_only_where_that_is_its_end(hub: Agent, its_end: bool) -> None:
    tid = hub.timer(hub.sid, ends={"when_done": its_end})
    hub.turn(tid, 10, say="done")
    assert (hub.get(tid).plan.ended is not None) is its_end and hub.result(tid) == "finished"  # type: ignore[union-attr]


def test_one_that_never_says_it_pushes_once_an_hour_with_the_rest_at_its_end(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    for minute in (10, 20, 30, 40, 50, 60):
        hub.turn(tid, minute)
    assert hub.announced == [hub.sid] and hub.late == [] and hub.unread()
    hub.again()  # kept over a restart
    assert hub.at(69.9) == NOON + timedelta(minutes=70)
    hub.at(70)
    assert hub.late == ["check-ci: 5 runs finished, last 14:00"]
    for later in (70.1, 131):  # a moment and an hour after
        hub.at(later)
        assert len(hub.late) == 1


def test_what_the_owner_has_seen_since_is_not_pushed_later(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    for minute in (10, 20, 30):
        hub.turn(tid, minute)
    hub.marks.seen(hub.sid, NOON + timedelta(minutes=25))
    hub.at(70)
    assert hub.late == ["check-ci: 1 run finished, 13:30"]
    hub.shows(IDLE)
    hub.tasks.deliver()
    hub.items.append((PROMPT, hub.keys[-1]))
    hub.shows(BUSY, 2)
    hub.shows(IDLE, 8)
    hub.marks.seen(hub.sid, NOON + timedelta(minutes=71))
    hub.at(140)
    assert len(hub.late) == 1


def test_nothing_new_counts_for_no_look_of_the_owner(hub: Agent) -> None:
    """A finish held back, then a run with nothing new: the finish is still pushed."""
    tid = hub.timer(hub.sid)
    hub.turn(tid, 10)
    hub.turn(tid, 20)
    hub.turn(tid, 30, say="nothing_new")
    hub.at(70)
    assert hub.late == ["check-ci: 1 run finished, 13:20"]


def test_forgotten_once_then_a_finding(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    hub.turn(tid, 10, say="nothing_new")
    hub.turn(tid, 20)
    hub.turn(tid, 30, "The CI is broken")
    assert hub.announced == [hub.sid] * 2


def test_after_three_plain_ones_its_message_says_so(hub: Agent) -> None:
    hub.engine.has_tools = lambda session: True
    tid, told = hub.timer(hub.sid), "None of your last three runs said so"
    for minute in (10, 20, 30):
        hub.turn(tid, minute)
        assert told not in hub.keys[-1]
    hub.turn(tid, 40, say="nothing_new")
    assert told in hub.keys[-1]
    hub.turn(tid, 50)
    assert told not in hub.keys[-1]


def test_said_late_or_by_another_session(hub: Agent) -> None:
    other, tid = hub.agent("other"), hub.timer(hub.sid)
    with pytest.raises(Conflict, match="no run of check-ci goes"):
        hub.results.nothing_new(hub.sid, "check-ci")
    hub.starts(tid, 10)
    with pytest.raises(Conflict, match="went to another session"):
        hub.results.nothing_new(other, "check-ci")
    with pytest.raises(Conflict, match="went to another session"):
        hub.results.done(other, "check-ci")
    hub.shows(BUSY, 4)
    hub.shows(IDLE, 8)
    with pytest.raises(Conflict, match="Run 1 of check-ci is over already"):
        hub.results.nothing_new(hub.sid, "check-ci")
    assert hub.result(tid) == "finished" and len(hub.announced) == 1


def test_renamed_while_it_goes_both_names_are_its(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    hub.patch(tid, name="watch-ci")
    for name in ("check-ci", "watch-ci"):
        assert hub.results.nothing_new(hub.sid, name).trigger_id == tid


def test_only_on_failure_or_need_a_finish_is_unread_and_never_pushed(hub: Agent) -> None:
    tid = hub.timer(hub.sid, tell="needs")
    hub.turn(tid, 10)
    hub.turn(tid, 20)
    hub.at(200)
    assert hub.announced == [] and hub.late == [] and hub.unread()


def test_a_reminder_pushes_though_answered_in_a_moment(hub: Agent) -> None:
    tid = hub.timer(hub.sid, when=ONCE)
    hub.turn(tid, 10, busy=0)
    assert hub.announced == [hub.sid] and hub.get(tid).plan.ended.why is EndReason.ONCE  # type: ignore[union-attr]


def test_a_single_time_right_after_a_run_now_pushes_too(hub: Agent) -> None:
    tid = hub.timer(hub.sid, when=ONCE)
    hub.press(tid)
    hub.turn(tid, 0)
    hub.turn(tid, 10)
    assert hub.announced == [hub.sid] * 2 and hub.store.runs.held_pushes() == {}


def test_the_loop_looks_for_held_ones_while_a_finish_is_being_told(hub: Agent) -> None:
    """A run's end wakes the loop, whose round may come in the middle: one push."""
    tid, finished = hub.timer(hub.sid), hub.results.finished

    def meanwhile(session_id: str) -> None:
        assert hub.results.push_due(hub.clock) is None
        finished(session_id)

    hub.results.finished = meanwhile
    hub.turn(tid, 10)
    assert hub.announced == [hub.sid] and hub.late == []
    hub.at(80)
    assert hub.late == []


def test_stopped_before_its_push_it_is_pushed_late(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    hub.results.finished = lambda sid: 1 / 0
    hub.turn(tid, 10)
    assert hub.result(tid) == "finished" and hub.announced == []
    hub.again()
    hub.at(11)
    assert hub.late == ["check-ci: 1 run finished, 13:10"]


def test_held_ones_are_not_put_off_by_those_that_push_at_once(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    hub.turn(tid, 10)
    hub.turn(tid, 20)  # held
    for minute, say in ((30, "nothing_new"), (40, None), (50, "nothing_new"), (60, None)):
        hub.turn(tid, minute, say=say)
    hub.at(70)
    assert len(hub.announced) == 3 and hub.late == ["check-ci: 1 run finished, 13:20"]


def test_done_on_the_owners_timer_that_goes_on_is_a_plain_finish(hub: Agent) -> None:
    hub.engine.has_tools = lambda session: True
    tid = hub.timer(hub.sid)
    for minute in (10, 20, 30, 40):
        hub.turn(tid, minute, say="done")
    assert hub.announced == [hub.sid] and "None of your last three runs said so" in hub.keys[-1]
    hub.at(70)
    assert hub.late == ["check-ci: 3 runs finished, last 13:40"]


# --- failures ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("by", ["route", "older daemon"])
def test_three_failures_in_a_row_pause_it_with_one_push(hub: Agent, by: str) -> None:
    hub.tries_again()
    tid = hub.timer(hub.sid)
    for n, minute in enumerate((10, 20, 30), 1):
        hub.clock = NOON + timedelta(minutes=minute)
        hub.starts(tid, minute)
        hub.fails(prompt=prompt_digest(hub.keys[-1]))
        assert hub.result(tid) == "failed" and "It broke" in (hub.run(tid).detail or "")
        assert (hub.get(tid).paused_by is PausedBy.FAILURES) is (n == 3)
    assert len(hub.pushes) == 1 and "its last 3 runs failed" in hub.pushes[0][1]
    assert hub.announced == [] and hub.get(tid).plan.next_at is None  # type: ignore[union-attr]
    if by == "route":
        hub.patch(tid, enabled=True)
    else:  # an older daemon, which knows no plan
        with hub.store.db.connect() as conn:
            conn.execute("UPDATE triggers SET enabled = 1")
        hub.at(31)
    hub.starts(tid, 41)
    hub.fails(prompt=prompt_digest(hub.keys[-1]))
    assert hub.get(tid).enabled  # counted anew


def test_the_owners_own_pause_forgets_the_failures_before_it(hub: Agent) -> None:
    hub.tries_again()
    tid = hub.timer(hub.sid)
    for minute in (10, 20):
        hub.starts(tid, minute)
        hub.fails()
    hub.patch(tid, enabled=False)
    hub.patch(tid, enabled=True)
    hub.starts(tid, 30)
    hub.fails()
    assert hub.get(tid).enabled and hub.pushes == []


@pytest.mark.parametrize("between", ["limit", "finished", "nothing_new"])
def test_what_is_no_failure(hub: Agent, between: str) -> None:
    hub.tries_again()
    tid = hub.timer(hub.sid)
    for minute in (10, 20):
        hub.starts(tid, minute)
        hub.fails()
    if between == "limit":
        hub.starts(tid, 30)
        hub.fails(ErrorKind.USAGE_LIMIT)
        assert hub.runs(tid)[-1][2:4] == ("failed", "limit")
    else:
        hub.turn(tid, 30, say="nothing_new" if between == "nothing_new" else None)
    assert hub.get(tid).enabled
    hub.starts(tid, 40)
    hub.fails()
    assert hub.get(tid).enabled is (between != "limit")


def test_the_failure_it_was_sent_after_is_not_its_own(hub: Agent) -> None:
    hub.tries_again()
    tid = hub.timer(hub.sid)
    error = TurnError(kind=ErrorKind.UNKNOWN, since=NOON, prompt="before")
    pending = PendingAction(state=ERROR, detail="Old", error=error)
    hub.says(hub.sid, state=ERROR, pending=pending)
    hub.starts(tid, 10)
    hub.shows(ERROR, 20, pending=pending)
    assert hub.result(tid) == "going"
    hub.shows(BUSY, 4)
    hub.items.append((REPLY, "Fine"))
    hub.shows(IDLE, 8)
    assert hub.result(tid) == "finished"


# --- the turn is its own ----------------------------------------------------------------------------------


def test_the_owner_writes_in_its_turn_and_it_is_told_as_any(hub: Agent) -> None:
    tid = hub.timer(hub.sid, tell="needs")
    hub.starts(tid, 10)
    hub.shows(BUSY, 4)
    hub.results.nothing_new(hub.sid, "check-ci")
    hub.items += [(REPLY, "Looking"), (PROMPT, "And the docs?"), (REPLY, "They are fine")]
    hub.shows(BUSY, 4)
    hub.shows(IDLE, 8)
    assert hub.result(tid) == "nothing_new" and hub.announced == [hub.sid] and hub.unread()


@pytest.mark.parametrize("fails", [False, True])
def test_the_owner_writes_after_its_turn_and_that_one_is_not_the_runs(hub: Agent, fails: bool) -> None:
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    hub.shows(BUSY, 4)
    hub.items.append((REPLY, "Fine"))
    hub.shows(IDLE, 2)
    hub.items.append((PROMPT, "And the docs?"))
    if fails:  # without a look in between
        hub.fails(prompt=prompt_digest("And the docs?"))
        assert hub.result(tid) == "finished" and hub.pushes == []
        return
    hub.shows(BUSY, 10)
    assert hub.result(tid) == "finished" and hub.announced == []
    hub.items.append((REPLY, "They are fine"))
    hub.shows(IDLE, 8)
    assert hub.announced == [f"turn of {hub.sid}"]


def test_a_failure_nobody_names_after_another_message_is_not_claimed(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    hub.shows(BUSY, 4)
    hub.items += [(REPLY, "Fine"), (PROMPT, "And the docs?")]
    hub.fails(seconds=70)
    assert hub.result(tid) == "not_known"


def test_a_turn_that_ends_in_a_question(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    hub.shows(BUSY, 4)
    asks = {"needs_attention": True}
    hub.shows(AgentState.NEEDS_ANSWER, 600, **asks)
    assert hub.result(tid) == "going" and hub.announced == []  # its session needs the owner, who is told by that
    hub.shows(BUSY, 4)
    hub.items.append((REPLY, "Done so"))
    hub.shows(IDLE, 8)
    assert hub.result(tid) == "finished" and hub.announced == [hub.sid]


@pytest.mark.parametrize("seen_idle", [False, True])
def test_cleared_and_written_to_the_owners_turn_is_told(hub: Agent, seen_idle: bool) -> None:
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    hub.shows(BUSY, 4)
    hub.items = []
    if seen_idle:
        hub.shows(IDLE, 2)
    hub.items = [(PROMPT, "Something else")]
    hub.shows(BUSY, 10)
    hub.items.append((REPLY, "Yes"))
    hub.shows(IDLE, 8)
    assert hub.announced == [f"turn of {hub.sid}"] and hub.unread()
    assert hub.result(tid) == "not_known"


def test_cleared_and_written_to_again_and_again_every_turn_is_told(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    hub.again()  # started again: nobody saw it work
    hub.items = []
    for n in (1, 2, 3):
        hub.items += [(PROMPT, f"Question {n}"), (REPLY, "Yes")]
        hub.shows(BUSY, 10)
        hub.shows(IDLE, 8)
        assert hub.announced == [f"turn of {hub.sid}"] * n
    assert hub.result(tid) == "not_known"


def test_a_short_turn_right_after_a_look_is_looked_at_too(hub: Agent, monkeypatch: pytest.MonkeyPatch) -> None:
    """However far apart the looks at one that stands idle are."""
    monkeypatch.setattr(results, "LOOK_AGAIN", 40)
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    hub.items = []
    hub.shows(IDLE, 8)
    hub.items = [(PROMPT, "Something else"), (REPLY, "Yes")]
    hub.shows(BUSY, 6)
    hub.shows(IDLE, 8)
    assert hub.announced == [f"turn of {hub.sid}"] and hub.result(tid) == "not_known"


def test_nothing_new_then_cleared_and_written_to(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    hub.shows(BUSY, 4)
    hub.results.nothing_new(hub.sid, "check-ci")
    hub.items = [(PROMPT, "Something else"), (REPLY, "Yes")]
    hub.shows(BUSY, 10)
    hub.shows(IDLE, 8)
    assert hub.result(tid) == "nothing_new" and hub.announced == [f"turn of {hub.sid}"] and hub.unread()


def test_a_turn_left_to_a_run_that_cannot_claim_it_is_unread_at_least(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    hub.shows(BUSY, 10)

    def gone(*_: Any) -> Conversation:
        raise Unavailable("its conversation cannot be read now")

    hub.directory.conversation = gone
    hub.results._tracks.clear()  # it was not followed then
    hub.shows(IDLE, 40)
    assert hub.result(tid) == "going" and not hub.unread() and hub.announced == []
    hub.shows(IDLE, 30)
    assert hub.result(tid) == "not_known" and hub.unread()


def test_its_message_not_there_yet_is_waited_for(hub: Agent) -> None:
    """Typed, still listed as idle, and the conversation a moment behind: not taken for cleared."""
    tid = hub.timer(hub.sid)
    hub.items = [(PROMPT, "Before"), (REPLY, "Yes")]
    hub.starts(tid, 10)
    own = hub.items.pop()
    hub.shows(IDLE, 12)
    assert hub.result(tid) == "going"
    hub.items += [own, (REPLY, "Fine")]
    hub.shows(BUSY, 4)
    hub.shows(IDLE, 8)
    assert hub.result(tid) == "finished" and hub.announced == [hub.sid]


# --- never for ever ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("case", ["cleared", "never_started", "stopped", "unanswered", "unreadable"])
def test_one_that_cannot_be_told_ends_within_a_minute_or_so(hub: Agent, case: str) -> None:
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    fields: dict[str, Any] = {}
    if case != "never_started":
        hub.shows(BUSY, 4)
    if case == "never_started" or case == "unreadable":
        pass
    elif case == "cleared":
        hub.items = []
    elif case == "stopped":
        fields = {"state_source": StateSource.STALE_HOOK}
    else:
        fields = {"unanswered": {"text": "hello"}}
    if case == "unreadable":

        def gone(*_: Any) -> Conversation:
            raise Unavailable("its conversation cannot be found here")

        hub.directory.conversation = gone
        hub.again()  # and nothing in memory says it worked
    hub.shows(IDLE, 50, **fields)
    assert hub.result(tid) == "going"
    hub.shows(IDLE, 20, **fields)
    assert hub.result(tid) == "not_known" and hub.pushes == [] and hub.late == []
    assert hub.get(tid).enabled and hub.store.runs.open() == [] and not hub.unread()


@pytest.mark.parametrize("gone", ["archived", "unlisted"])
def test_its_session_is_archived_or_gone_while_it_goes(hub: Agent, gone: str) -> None:
    tid = hub.timer(hub.sid, when=ONCE)
    hub.starts(tid, 10)
    hub.shows(BUSY, 4)
    if gone == "archived":
        hub.shows(BUSY, 2, archived_at=NOON)
    else:
        hub.unlisted.add(hub.sid)
        hub.shows(BUSY, 100)
        assert hub.result(tid) == "going"
        hub.shows(BUSY, 30)
    assert hub.result(tid) == "not_known" and len(hub.pushes) == 1 and "how its run ended" in hub.pushes[0][1]


def test_continued_in_a_terminal_it_goes_on_there(hub: Agent) -> None:
    tid, new = hub.timer(hub.sid), hub.agent("new")
    hub.starts(tid, 10)
    hub.results.continuing = lambda sid: True
    hub.shows(BUSY, 20, archived_at=NOON)
    assert hub.result(tid) == "going"
    hub.store.reaim(hub.sid, new)
    hub.sid = new
    hub.items.append((REPLY, "Fine"))
    hub.shows(IDLE, 8)
    assert hub.result(tid) == "finished" and hub.announced == [new]


def test_started_again_while_it_goes_its_end_is_still_found(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    hub.shows(BUSY, 4)
    hub.results.nothing_new(hub.sid, "check-ci")
    hub.again()
    hub.items.append((REPLY, "Nothing"))
    hub.shows(IDLE, 8)
    assert hub.result(tid) == "nothing_new"


def test_its_machine_away_it_waits(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    hub.shows(BUSY, 4)
    hub.shows(IDLE, 300, offline=True)
    assert hub.result(tid) == "going"
    hub.items.append((REPLY, "Fine"))
    hub.shows(IDLE, 8)
    assert hub.result(tid) == "finished"


def test_an_old_failure_seen_while_its_machine_is_away_is_no_work_of_its(hub: Agent) -> None:
    hub.tries_again()
    tid = hub.timer(hub.sid)
    error = TurnError(kind=ErrorKind.UNKNOWN, since=NOON, prompt="before")
    fields = {"pending": PendingAction(state=ERROR, detail="Old", error=error), "needs_attention": True}
    hub.says(hub.sid, state=ERROR, **fields)
    hub.starts(tid, 10)
    hub.shows(ERROR, 10, offline=True, **fields)
    hub.shows(IDLE, 70)  # its message stands there, and nothing came of it
    assert hub.result(tid) == "not_known"


def test_a_turn_longer_than_what_is_read_of_the_conversation(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    hub.items += [(ConversationItemKind.TOOL, f"step {n}") for n in range(600)]
    hub.shows(BUSY, 4)
    hub.shows(IDLE, 8)
    assert hub.result(tid) == "finished"


# --- beside other turns -----------------------------------------------------------------------------------


def test_the_turn_before_it_is_told_first(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    hub.shows(BUSY, 20)
    hub.shows(IDLE, 2)
    hub.at(10)
    assert hub.runs(tid) == [(None, "waiting", None, "busy", 1)]
    hub.shows(IDLE, 6)
    assert hub.announced == [f"turn of {hub.sid}"]
    hub.turn(tid, 11, say="nothing_new", busy=10)
    assert len(hub.announced) == 1 and hub.unread()


def test_trouble_with_one_run_stops_neither_the_others_nor_the_turns(hub: Agent) -> None:
    other = hub.agent("other")
    hub.results.observe = lambda *a: 1 / 0
    hub.says(other, state=BUSY)
    hub.shows(IDLE, 10)
    hub.says(other, state=IDLE)
    hub.shows(IDLE, 8)
    assert hub.announced == [f"turn of {other}"]


# --- unread, from a node --------------------------------------------------------------------------------


def test_a_sources_own_unread_flag_counts_for_nothing_after_nothing_new(hub: Agent) -> None:
    """A node finds the turn finished too, and says unread by its own marks."""
    tid = hub.timer(hub.sid)
    passed: list[str] = []
    hub.results.pass_on_read = passed.append
    hub.turn(tid, 10, say="nothing_new", busy=10)
    marks, end = hub.marks, hub.clock
    assert not marks.unread(hub.sid, True, end) and marks.get(hub.sid).seen_at is None
    assert marks.unread(hub.sid, True, end + timedelta(seconds=1))
    type(marks)(marks.repo)  # read again, as at a start
    assert not type(marks)(marks.repo).unread(hub.sid, True, end)
    hub.shows(IDLE, 60)
    assert 5 < len(passed) < 20


def test_the_app_asks_the_runs_whether_a_flag_is_shown(app: FastAPI) -> None:
    assert app.state.directory.quieting == app.state.timer_engine.results.quieting


def test_a_sources_flag_does_not_show_for_a_moment_either(hub: Agent) -> None:
    """A node finds the turn finished about two seconds before the run ends here."""
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    hub.shows(BUSY, 4)
    assert hub.flagged()  # nothing said yet
    hub.results.nothing_new(hub.sid, "check-ci")
    seen, quiet = [hub.flagged()], hub.results.quiet

    def quiets(sid: str, at: datetime) -> None:
        seen.append(hub.flagged())
        quiet(sid, at)
        seen.append(hub.flagged())

    hub.results.quiet = quiets
    hub.store.changed = lambda: seen.append(hub.flagged())  # each time clients read the list
    hub.shows(IDLE, 8)
    assert hub.result(tid) == "nothing_new" and not hub.results.quieting(hub.sid)
    assert len(seen) >= 5 and not any(seen) and not hub.flagged()


@pytest.mark.parametrize("opened", [False, True])
def test_the_flag_of_a_session_unread_before_shows(hub: Agent, opened: bool) -> None:
    tid = hub.timer(hub.sid)
    hub.says(hub.sid, unread=True)
    hub.starts(tid, 10)
    if opened:  # since then
        hub.marks.seen(hub.sid, hub.clock + timedelta(seconds=2))
    hub.results.nothing_new(hub.sid, "check-ci")
    assert hub.results.quieting(hub.sid) is opened


def test_marked_unread_by_hand_it_shows_meanwhile(hub: Agent) -> None:
    hub.starts(hub.timer(hub.sid), 10)
    hub.results.nothing_new(hub.sid, "check-ci")
    assert not hub.flagged()
    hub.directory.mark_read(hub.sid, False)
    assert hub.results.quieting(hub.sid) and hub.flagged()


@pytest.mark.parametrize("how", ["failed", "others", "archived", "deleted", "dropped", "a node now"])
def test_however_the_run_ends_the_flag_shows_again(hub: Agent, how: str) -> None:
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    hub.shows(BUSY, 4)
    hub.results.nothing_new(hub.sid, "check-ci")
    told: list[bool] = []
    hub.store.changed = lambda: told.append(hub.results.quieting(hub.sid))
    if how == "failed":
        hub.fails()
    elif how == "others":
        hub.items.append((PROMPT, "And the docs?"))
        hub.shows(IDLE, 8)
    elif how == "archived":
        hub.shows(IDLE, 0, archived_at=hub.clock)
    elif how == "deleted":
        assert hub.client.delete(f"/v1/triggers/{tid}", headers=hub.auth).status_code == 204
        hub.shows(BUSY, 2)
    elif how == "dropped":
        hub.store.runs.set(hub.run(tid).id, [RunState.GOING], state=RunState.ENDED, result="not_known")
        hub.shows(BUSY, 2)
    else:
        hub.service.keeps_timers = lambda: False
        hub.shows(BUSY, 2)
    assert not hub.results.quieting(hub.sid) and hub.flagged()
    assert how == "a node now" or told[-1] is False  # clients are told once it shows


# --- a run given back is no task not delivered ----------------------------------------------------------


def test_a_timer_merely_changed_is_not_listed_as_not_delivered(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    hub.at(10)
    repo = hub.tasks.repo
    past = datetime(2020, 1, 1, tzinfo=UTC)

    def listed() -> list[list[str]]:
        latest = repo.latest_to([hub.sid], 9).get(hub.sid, [])
        return [[t.status for t in found] for found in (repo.involving(hub.sid, 9), repo.since(past, 9), latest)]

    assert listed() == [["held"]] * 3
    hub.patch(tid, enabled=False)
    assert listed() == [[]] * 3
    hub.patch(tid, enabled=True)
    hub.at(20)
    hub.sent, hub.directory.typed_id = False, lambda sid: "typed-1"
    hub.tasks.deliver()
    assert listed() == [["undeliverable"]] * 3  # it stands in the input box: that is for the owner to see


# --- as the app wires it ------------------------------------------------------------------------------------


def test_held_finishes_reach_the_devices_that_take_finished_turns(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    wired = app.state.timer_engine.results.push_held  # before the tests' own takes its place
    hub = Agent(app, tmux, tmp_path)
    app.state.push.sender = sender = FakeSender()
    hub.client.post("/v1/push/subscriptions", json=SUB, headers=hub.auth)
    quiet = {**SUB, "endpoint": "https://push.example/quiet", "done": False}
    hub.client.post("/v1/push/subscriptions", json=quiet, headers=hub.auth)
    assert app.state.turn_watcher.runs is app.state.timer_engine.results
    hub.says(hub.sid, state=BUSY)  # whatever it does by then
    wired(hub.sid, "check-ci: 2 runs finished, last 14:50")
    ((endpoint, payload),) = sender.sent
    assert endpoint == SUB["endpoint"] and "2 runs finished, last 14:50" in payload
    hub.marks.set_notify(hub.sid, "needs")
    hub.says(hub.sid, notify=NotifyLevel.NEEDS)
    wired(hub.sid, "check-ci: 2 runs finished, last 15:50")
    assert len(sender.sent) == 1


def test_a_daemon_that_is_a_node_follows_no_run(hub: Agent) -> None:
    tid = hub.timer(hub.sid)
    hub.starts(tid, 10)
    hub.service.keeps_timers = lambda: False
    hub.shows(BUSY, 10)
    hub.shows(IDLE, 100)
    assert hub.result(tid) == "going" and hub.announced == [f"turn of {hub.sid}"]
