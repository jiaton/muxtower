"""What sessions do is found once, kept, and told by a run: each turn once, none of its own, none from before. Made-up
data only."""

import asyncio
from collections.abc import Sequence
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict
from muxtower.infra.bus import EventBus
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import Session
from muxtower.triggers import event_loop, event_store
from muxtower.triggers.event_loop import EventLoop
from muxtower.triggers.event_store import KeptEvent
from muxtower.triggers.events import Finder
from muxtower.triggers.messages import first_line, pushed
from muxtower.triggers.models import StartAction
from muxtower.triggers.plan_store import stamp
from muxtower.triggers.plans import EndReason, Ends, Every, PausedBy, RunBy, RunReason, RunResult, RunState
from muxtower.triggers.results import _Turn
from muxtower.triggers.tools import TriggerTools
from tests.fakes import FakeTmux
from tests.session_doings import PROMPT, REPLY, Doings
from tests.session_triggers import events, made, row_of, waiting
from tests.timers import NOON, Hub

ALL = ("finished", "needs_owner", "failed")


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Hub:
    return Hub(app, tmux, tmp_path)


def keep(hub: Hub, trigger_id: str, session_id: str, second: int, line: str, chain: Sequence[str] = ()) -> None:
    """As if it had been found, that many seconds from now."""
    at = stamp(hub.clock + timedelta(seconds=second))
    hub.store.runs.events.add(trigger_id, session_id, "finished", at, "writer", line, chain)


@pytest.fixture
def do(hub: Hub) -> Doings:
    return Doings(hub)


# --- told, and once ---------------------------------------------------------------------------------------


def test_a_finished_turn_is_told_in_a_run_of_its_own(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    do.finishes(writer, "The chapter is done")
    do.look()
    do.look()
    assert do.kept(tid) == [("writer", "finished")]
    lines = do.told(tid).split("\n")
    assert lines[0].startswith("[trigger tell-me") and "Look at what it says" in lines
    at = next(n for n, line in enumerate(lines) if line.startswith(f'session_id="{writer}"'))
    assert "finished a turn" in lines[at] and "The chapter is done" in lines[at] and lines[at - 1] == ""
    run = hub.run(tid)
    assert (run.by, run.state, run.told and (run.told.count, run.told.what)) == (
        RunBy.EVENT, RunState.ENDED, (1, "finished"),
    )  # fmt: skip
    do.look()
    hub.engine.round()
    assert do.kept(tid) == [] and hub.held() == []


def test_several_come_in_one_run_and_later_ones_in_the_next(hub: Hub, do: Doings) -> None:
    writer, tester, pm = hub.agent("writer"), hub.agent("tester"), hub.agent("pm")
    tid = made(hub, pm, events(writer, tester, on=ALL))
    do.look()
    do.finishes(writer, "one")
    do.fails(tester, kind="server_error")
    do.look()
    hub.engine.round()  # claimed, and in the same round handed over
    do.finishes(writer, "two")
    do.look()
    hub.engine.round()
    [task] = hub.held()
    assert (
        task.text.count('session_id="') == 2 + task.text.count('read_session(session_id="') and "two" not in task.text
    )
    hub.over(tid)
    assert "two" in do.told(tid)


def test_a_turn_that_ended_while_the_hub_was_down_is_told_once(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    do.finishes(writer, "while it was down")
    old = do.finder
    for _ in range(2):  # started again, and again
        finder = Finder(hub.store, old.tasks, old.turns, old.now)
        do.loop = EventLoop(finder, lambda: True, hub.store.touched)
        do.look()
    assert do.kept(tid) == [("writer", "finished")]


def test_an_event_and_the_mark_are_written_together(hub: Hub, do: Doings, monkeypatch: pytest.MonkeyPatch) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    do.finishes(writer, "done")
    kept = hub.store.runs.events
    with monkeypatch.context() as broken:
        broken.setattr(kept, "see", lambda *_: 1 / 0)
        do.look()
    assert do.kept(tid) == []
    do.look()
    assert do.kept(tid) == [("writer", "finished")]


def test_a_mark_that_cannot_be_read_is_a_new_baseline(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    do.finishes(writer, "done")
    with hub.store.db.connect() as conn:
        conn.execute('UPDATE trigger_marks SET mark = \'{"of": "another version"}\'')
    do.finder._seen = None
    do.look()
    assert do.kept(tid) == []
    do.finishes(writer, "next")
    do.look()
    assert do.kept(tid) == [("writer", "finished")]


# --- only what came after it began ------------------------------------------------------------------------


def test_what_was_finished_before_it_was_made_is_not_told(hub: Hub, do: Doings) -> None:
    writer, pm, other = hub.agent("writer"), hub.agent("pm"), hub.agent("other")
    first = made(hub, other, events(writer), "first")
    do.look()
    do.finishes(writer, "before")
    do.later()
    tid = made(hub, pm, events(writer))  # the hub has not looked since that turn
    do.look()
    assert do.kept(tid) == [] and do.kept(first) == [("writer", "finished")]
    do.finishes(writer, "after")
    do.look()
    assert do.kept(tid) == [("writer", "finished")]


def test_made_while_the_session_is_at_work_its_finish_is_told(hub: Hub, do: Doings) -> None:
    writer, pm, other = hub.agent("writer"), hub.agent("pm"), hub.agent("other")
    made(hub, other, events(writer), "first")
    do.look()
    do.works(writer)
    do.look()
    tid = made(hub, pm, events(writer))
    do.look()
    do.later()
    do.replies(writer, "done")
    do.look()
    assert do.kept(tid) == [("writer", "finished")]


def test_that_it_was_looked_at_while_at_work_outlives_a_restart(hub: Hub, do: Doings) -> None:
    writer, pm, other = hub.agent("writer"), hub.agent("pm"), hub.agent("other")
    made(hub, other, events(writer), "first")
    do.works(writer)
    do.look()
    do.look()
    tid = made(hub, pm, events(writer))
    do.look()  # nothing about the writer changed
    do.finder._seen = None
    do.replies(writer, "done")
    do.look()
    assert do.kept(tid) == [("writer", "finished")]


def test_gone_on_with_during_a_run_it_hears_that_runs_finish(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    hub.patch(tid, enabled=False)
    do.finishes(writer, "while it was paused")  # and the hub did not look
    timer = run_in(hub, do, writer)
    do.replies(writer, "nearly")
    hub.patch(tid, enabled=True)
    do.look()
    do.works(writer, "yes")
    do.replies(writer, "done")
    hub.engine.end(hub.run(timer), RunResult.FINISHED, others=False)
    do.look()
    assert do.kept(tid) == [("writer", "finished")]


def test_a_long_forgotten_mark_tells_nothing(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    hub.patch(tid, enabled=False)
    do.finishes(writer, "while it was paused")
    do.later(3600)
    hub.patch(tid, enabled=True)
    do.look()
    assert do.kept(tid) == []


@pytest.mark.parametrize("by", [PausedBy.ROUNDS, PausedBy.AWAY])
def test_paused_by_itself_it_keeps_what_comes(hub: Hub, do: Doings, by: PausedBy) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    hub.engine._pause(hub.get(tid), row_of(hub, tid), by, hub.clock)
    do.finishes(writer, "meanwhile")
    do.look()
    hub.engine.round()
    assert do.kept(tid) == [("writer", "finished")] and hub.held() == []
    do.later()
    hub.patch(tid, enabled=True)
    assert "meanwhile" in do.told(tid)


def paused_during_a_run(hub: Hub, do: Doings, by: PausedBy | None) -> tuple[str, str, str]:
    """Paused, by itself or by its owner (None), while a run goes in the session it goes by, which has answered."""
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer, on=ALL))
    do.look()
    if by is None:
        hub.patch(tid, enabled=False)
    else:
        hub.engine._pause(hub.get(tid), row_of(hub, tid), by, hub.clock)
    timer = run_in(hub, do, writer)
    do.look()
    do.later()
    do.replies(writer, "done")
    do.look()
    do.later()
    return tid, timer, writer


@pytest.mark.parametrize("by", [PausedBy.ROUNDS, PausedBy.AWAY, None])
def test_go_on_after_our_own_pause_loses_nothing_that_was_under_way(hub: Hub, do: Doings, by: PausedBy | None) -> None:
    tid, timer, _ = paused_during_a_run(hub, do, by)
    before = row_of(hub, tid).start
    hub.patch(tid, enabled=True)
    assert (row_of(hub, tid).start == before) is (by is not None)  # after its owner's pause: from now on
    hub.engine.end(hub.run(timer), RunResult.FINISHED, others=False)
    do.look()
    do.look()
    assert do.kept(tid) == ([("writer", "finished")] if by else [])


def test_go_on_while_the_owner_is_needed_there_is_told(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer, on=ALL))
    do.works(writer)
    do.look()
    hub.engine._pause(hub.get(tid), row_of(hub, tid), PausedBy.ROUNDS, hub.clock)
    do.asks(writer)
    do.look()
    do.later(10)
    hub.patch(tid, enabled=True)
    do.look(25)
    assert do.kept(tid) == [("writer", "needs_owner")]


def test_a_clock_put_back_makes_a_new_one_wait_for_it_and_touches_no_older(hub: Hub, do: Doings) -> None:
    writer, pm, other = hub.agent("writer"), hub.agent("pm"), hub.agent("other")
    older = made(hub, other, events(writer), "older")
    do.later(3600)
    newer = made(hub, pm, events(writer), "newer")
    hub.clock -= timedelta(hours=1)
    do.look()
    do.finishes(writer, "within the hour")
    do.look()
    assert do.kept(older) == [("writer", "finished")] and do.kept(newer) == []
    do.look(3600)
    do.finishes(writer, "after it")
    do.look()
    assert do.kept(newer) == [("writer", "finished")]


def test_paused_by_its_owner_what_waits_is_dropped(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    do.finishes(writer, "done")
    do.look()
    hub.patch(tid, enabled=False)
    assert do.kept(tid) == []
    hub.engine.round()
    assert hub.held() == []


def handed_over(hub: Hub, do: Doings, **how: object) -> str:
    """One whose run stands among the tasks with what it took, and after which more came."""
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer), **how)  # type: ignore[arg-type]
    do.look()
    do.finishes(writer, "taken")
    do.look()
    hub.engine.round()
    assert hub.run(tid).state is RunState.QUEUED and do.kept(tid) == []
    do.finishes(writer, "came after")
    do.look()
    return tid


def rows_kept(hub: Hub) -> int:
    with hub.store.db.connect() as conn:
        return int(conn.execute("SELECT COUNT(*) AS n FROM trigger_events").fetchone()["n"])


@pytest.mark.parametrize("by", ["pause", "change", "end", "archived"])
def test_what_a_dropped_run_took_goes_with_it(hub: Hub, do: Doings, by: str) -> None:
    tid = handed_over(hub, do)
    match by:
        case "pause":
            hub.patch(tid, enabled=False)
            assert hub.runs(tid) == [(None, "ended", "skipped", "paused", 1)]
        case "change":
            when = {"kind": "every", "seconds": 600}
            hub.patch(tid, plan={"when": when, "events": None})
        case "end":
            hub.store.plans.save(tid, replace(row_of(hub, tid), ends=Ends(on=hub.clock.date())))
            hub.clock += timedelta(days=1)
            hub.store.runs.drop(hub.run(tid).id, hub.clock, RunReason.ENDED)
            hub.store.plans.end(tid, hub.clock, EndReason.DATE)
        case "archived":
            hub.engine._pause(hub.get(tid), row_of(hub, tid), None, hub.clock)
    assert rows_kept(hub) == 0
    hub.engine.round()
    assert hub.held() == []


def test_paused_for_its_archived_session_what_waits_goes_too(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    keep(hub, tid, writer, 0, "line")
    hub.engine._pause(hub.get(tid), row_of(hub, tid), None, hub.clock)
    assert rows_kept(hub) == 0


def test_a_run_that_finds_no_session_takes_what_it_was_to_tell_with_it(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    keep(hub, tid, writer, 0, "line")
    run = hub.store.runs.claim(tid, "tell-me", RunBy.EVENT, hub.clock)
    assert hub.engine.end(run, RunResult.SKIPPED, RunReason.NO_SESSION)
    assert rows_kept(hub) == 0  # or each round would skip it again


@pytest.mark.parametrize("queued", [True, False])
def test_an_agent_that_makes_its_own_anew_starts_anew(hub: Hub, do: Doings, queued: bool) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer), whose="agent", by=pm)
    do.look()
    do.finishes(writer, "done")
    do.look()
    if queued:
        hub.engine.round()
        assert hub.run(tid).state is RunState.QUEUED
    hub.service.planner.own(pm, "tell-me", "Look again", Every(seconds=600), Ends(runs=3), False)
    assert rows_kept(hub) == 0 and hub.held() == []


@pytest.mark.parametrize("queued", [True, False])
@pytest.mark.parametrize("by", [PausedBy.ROUNDS, PausedBy.AWAY])
def test_what_a_run_dropped_for_our_own_pause_took_goes_with_go_on(
    hub: Hub, do: Doings, by: PausedBy, queued: bool
) -> None:
    tid = handed_over(hub, do)
    if not queued:
        assert hub.store.runs.give_back(hub.run(tid).id)
    hub.engine._pause(hub.get(tid), row_of(hub, tid), by, hub.clock)
    assert do.kept(tid) == [("writer", "finished")] * 2
    assert hub.runs(tid) == [] and row_of(hub, tid).runs == 0  # told later: nothing was skipped
    hub.engine.round()
    assert hub.held() == [] and do.kept(tid) == [("writer", "finished")] * 2
    do.later(3 * 3600)
    hub.patch(tid, enabled=True)
    text = do.told(tid)
    assert '"taken"' in text and "came after" in text
    assert "Run 1, set off at 13:00. " in text  # by the first of them, hours ago


# --- what is no event -------------------------------------------------------------------------------------


def test_needing_the_owner_is_told_once_it_stands(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer, on=ALL))
    do.look()
    do.works(writer)
    do.look()
    do.asks(writer)
    do.look()
    do.look(20)
    assert do.kept(tid) == [] and do.finder.waits
    do.works(writer)  # answered in time
    do.look()
    do.asks(writer)
    do.look()
    do.look(29)
    assert do.kept(tid) == []
    do.look(2)
    do.look(60)
    assert do.kept(tid) == [("writer", "needs_owner")]


def test_a_limit_that_is_waited_out_is_none_until_it_did_not_go_on(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer, on=ALL))
    do.look()
    do.works(writer)
    do.look()
    do.reading.add(writer)
    do.fails(writer)
    do.look()
    assert do.kept(tid) == [] and do.finder.waits  # whether it goes on is not known yet
    do.reading.clear()
    do.fails(writer, "waits")
    do.look()
    assert do.kept(tid) == []
    do.fails(writer, "over")
    do.look()
    do.look()
    assert do.kept(tid) == [("writer", "failed")]


def test_only_what_it_goes_by_is_kept(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer, on=("failed",)))
    do.look()
    do.finishes(writer, "done")
    do.look()
    assert do.kept(tid) == []


# --- a run there -----------------------------------------------------------------------------------------


def run_in(hub: Hub, do: Doings, session_id: str) -> str:
    """A timer of it whose run has gone in."""
    timer = hub.timer(session_id, "its-own")
    hub.clock += timedelta(minutes=10)
    hub.engine.round()
    hub.taken()
    run = hub.run(timer)
    hub.store.runs.set(run.id, [RunState.QUEUED, RunState.TYPING], state=RunState.GOING)
    do.works(session_id, first_line(run.name, run.number or 0) + "\nLook at the CI")
    return timer


@pytest.mark.parametrize(
    ("result", "others", "told"),
    [("nothing_new", 0, False), ("finished", 0, True), ("nothing_new", 1, True), ("nothing_new", None, True)],
)
def test_a_runs_finish_waits_for_its_end_and_is_none_if_nothing_was_new(
    hub: Hub, do: Doings, result: str, others: int | None, told: bool
) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    timer = run_in(hub, do, writer)
    do.look()
    do.replies(writer, "looked")
    do.look()
    assert do.kept(tid) == [] and do.finder.waits  # what the turn was is not known before its run ended
    flag = None if others is None else bool(others)
    hub.engine.end(hub.run(timer), RunResult(result), others=flag)
    do.look()
    do.look()
    assert do.kept(tid) == ([("writer", "finished")] if told else [])


@pytest.mark.parametrize(("turn", "kept"), [(_Turn(True, True, False), 0), (_Turn(True, True, True), 1), (None, None)])
def test_whether_another_message_came_is_kept_as_the_run_ends(
    hub: Hub, do: Doings, turn: _Turn | None, kept: int | None
) -> None:
    writer = hub.agent("writer")
    timer = run_in(hub, do, writer)
    session = hub.app.state.directory.find(writer)
    assert hub.engine.results._finished(hub.run(timer), session, turn, worked=True)
    with hub.store.db.connect() as conn:
        assert [r["others"] for r in conn.execute("SELECT others FROM trigger_runs")] == [kept]


def test_another_turn_beside_a_run_with_nothing_new_is_told(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    timer = run_in(hub, do, writer)
    do.look()
    do.replies(writer, "nothing there")
    hub.engine.end(hub.run(timer), RunResult.NOTHING_NEW, others=False)
    do.finishes(writer, "The chapter is done")  # before the hub looked again
    do.look()
    [event] = hub.store.runs.events.waiting(tid)
    assert "The chapter is done" in event.line


@pytest.mark.parametrize("late", ["hook", "log"])
@pytest.mark.parametrize("quiet", [True, False])
def test_a_runs_finish_that_is_seen_late_is_judged_by_its_run(hub: Hub, do: Doings, late: str, quiet: bool) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.finishes(writer, "before")
    do.stops(writer, "before")
    do.look()
    timer = run_in(hub, do, writer)
    do.look()
    hub.says(writer, state=AgentState.IDLE, last_message="before")
    if late == "hook":
        do.item(writer, REPLY, "looked")
    hub.engine.end(hub.run(timer), RunResult.NOTHING_NEW if quiet else RunResult.FINISHED, others=False)
    do.look()
    do.look()  # it has ended, and its finish cannot be read yet
    assert do.kept(tid) == []
    do.stops(writer, "looked")
    do.look()
    if late == "log":
        do.look()
        do.item(writer, REPLY, "looked")
    do.look()
    do.look()
    assert do.kept(tid) == ([] if quiet else [("writer", "finished")])


@pytest.mark.parametrize("cut", [False, True])
def test_another_turns_finish_is_not_taken_for_the_quiet_runs_while_its_log_lags(
    hub: Hub, do: Doings, cut: bool
) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    timer = run_in(hub, do, writer)
    do.look()
    do.replies(writer, "nothing there")
    hub.engine.end(hub.run(timer), RunResult.NOTHING_NEW, others=False)
    do.later()
    do.stops(writer, "The chapter…" if cut else "The chapter is done")  # before the hub looked, and before the log
    do.look()
    assert do.kept(tid) == [] and do.finder.waits
    do.item(writer, PROMPT, "go on")
    do.item(writer, REPLY, "The chapter is done")
    do.look()
    do.look()
    assert do.kept(tid) == [("writer", "finished")]


def test_a_log_that_never_has_the_reply_is_not_waited_for_for_ever(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    timer = run_in(hub, do, writer)
    do.replies(writer, "nothing there")
    hub.engine.end(hub.run(timer), RunResult.NOTHING_NEW, others=False)
    do.look()
    do.later()
    do.stops(writer, "never in the log")
    do.look()
    assert do.kept(tid) == [] and do.finder.waits
    do.look(50)
    assert do.kept(tid) == [] and do.finder.waits
    do.look(10)  # a minute after that run's end
    do.look()
    assert do.kept(tid) == [("writer", "finished")]


def test_a_reply_that_only_begins_the_same_is_not_the_one_waited_for(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    timer = run_in(hub, do, writer)
    do.look()
    do.replies(writer, "Done: nothing there")
    hub.engine.end(hub.run(timer), RunResult.NOTHING_NEW, others=False)
    do.later()
    do.stops(writer, "Done")  # another turn's, whole, and not in the log yet
    do.look()
    assert do.kept(tid) == [] and do.finder.waits
    do.item(writer, PROMPT, "go on")
    do.item(writer, REPLY, "Done")
    do.look()
    assert do.kept(tid) == [("writer", "finished")]


def test_a_clock_put_back_does_not_make_a_reply_wait(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    timer = run_in(hub, do, writer)
    do.look()
    do.replies(writer, "nothing there")
    hub.engine.end(hub.run(timer), RunResult.NOTHING_NEW, others=False)
    hub.clock -= timedelta(hours=1)
    do.stops(writer, "never in the log")
    do.look()
    do.look()
    assert do.kept(tid) == [("writer", "finished")]


def test_the_owner_needed_during_a_run_is_told_and_its_finish_once(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer, on=ALL))
    do.look()
    timer = run_in(hub, do, writer)
    do.look()
    do.asks(writer)
    do.look()
    do.look(31)
    assert do.kept(tid) == [("writer", "needs_owner")]
    do.works(writer, "yes")
    do.look()
    do.replies(writer, "done")
    do.look()
    hub.engine.end(hub.run(timer), RunResult.FINISHED, others=False)
    do.look()
    do.look()
    assert do.kept(tid) == [("writer", "needs_owner"), ("writer", "finished")]


def test_one_made_during_a_run_hears_its_finish(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    timer = run_in(hub, do, writer)
    tid = made(hub, pm, events(writer))
    do.look()
    do.replies(writer, "done")
    hub.engine.end(hub.run(timer), RunResult.FINISHED, others=False)
    do.look()
    assert do.kept(tid) == [("writer", "finished")]


# --- itself ----------------------------------------------------------------------------------------------


def test_what_the_session_it_goes_to_does_is_left_out(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer", "writer"), hub.agent("pm", "pm")
    tid = made(hub, pm, events(project="acme/deals"))
    do.look()
    do.finishes(pm, "mine")
    do.finishes(writer, "theirs")
    do.look()
    assert do.kept(tid) == [("writer", "finished")]


def test_left_out_as_it_is_handed_over_too(hub: Hub, do: Doings) -> None:
    writer, tester, pm = hub.agent("writer"), hub.agent("tester"), hub.agent("pm")
    tid = made(hub, pm, events(writer, tester))
    do.look()
    do.finishes(writer, "of the writer")
    do.finishes(tester, "of the tester")
    do.look()
    hub.store.reaim(pm, writer)  # it goes to the writer now
    text = do.told(tid)
    assert "of the tester" in text and "of the writer" not in text


def test_a_run_left_with_nothing_was_never_there(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    kept = hub.store.runs.events
    kept.add(tid, pm, "finished", "2027-01-04T12:00:00", "pm", "pm finished")
    hub.engine.round()
    assert hub.held() == [] and hub.runs(tid) == [] and row_of(hub, tid).runs == 0
    assert rows_kept(hub) == 0  # or each round would try it again


def test_hidden_archived_and_others_projects_are_not_of_the_project(hub: Hub, do: Doings) -> None:
    writer, hidden, pm, other = (hub.agent(n, n) for n in ("writer", "hidden", "pm", "other"))
    hub.app.state.teams.set_project(other, "acme/else")
    hub.says(hidden, hidden=True)
    made(hub, pm, events(project="Acme/Deals"))
    [watching] = do.finder._watching(hub.app.state.directory.list(), hub.store.plans.all())
    assert watching.sessions == {writer}


def test_nor_are_the_concierge_and_the_sessions_it_started_itself(hub: Hub, do: Doings) -> None:
    writer, helper, concierge = (hub.agent(n, n) for n in ("writer", "helper", "concierge"))
    tid = made(hub, None, events(project="acme/deals"))
    hub.app.state.directory.concierge_id = concierge
    trigger = hub.get(tid).model_copy(update={"action": StartAction(project="acme/deals", runtime="claude")})
    run = waiting(hub, tid)
    hub.store.runs.set(run.id, [RunState.WAITING], session_id=helper, made=1)
    assert do.finder.own(trigger) == {helper}
    [watching] = do.finder._watching(hub.app.state.directory.list(), hub.store.plans.all())
    assert watching.sessions == {writer, helper}  # of one that starts none, the helper is as any


# --- ended ------------------------------------------------------------------------------------------------


def test_one_of_several_gone_is_told_once_and_the_last_ends_it(hub: Hub, do: Doings) -> None:
    writer, tester, pm = hub.agent("writer"), hub.agent("tester"), hub.agent("pm")
    tid = made(hub, pm, events(writer, tester))
    do.look()
    hub.says(writer, archived_at=hub.clock)
    do.look()
    do.look()
    assert do.kept(tid) == [("writer", "ended")]
    assert "ended" in do.told(tid) and row_of(hub, tid).ended is None
    hub.says(tester, archived_at=hub.clock)
    do.look()
    assert "last run (no session it names is left)." in do.told(tid)
    do.later()
    hub.engine.round()
    ended = row_of(hub, tid).ended
    assert ended is not None and ended.why is EndReason.ARCHIVED


def test_one_that_goes_on_as_another_is_not_gone(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    do.finder.goes_on = lambda sid: sid == writer
    hub.says(writer, archived_at=hub.clock)
    do.look()
    assert do.kept(tid) == []


def test_missing_from_a_computer_that_is_not_there_is_not_gone(hub: Hub, do: Doings) -> None:
    pm = hub.agent("pm")
    away = "attic~0123456789ab"
    tid = made(hub, pm, events(away))
    writer = hub.agent("writer")
    first = made(hub, pm, events(writer), "other")
    do.finder.here = lambda: {"attic": False}
    do.look()
    assert hub.store.runs.events.gone([away]) is False
    do.finder.here = lambda: {"attic": True}
    do.look()
    assert hub.store.runs.events.gone([away]) is True
    hub.engine.round()
    assert row_of(hub, tid).ended is not None and row_of(hub, first).ended is None


def test_a_session_followed_to_its_next_id_keeps_what_was_seen(hub: Hub, do: Doings) -> None:
    writer, successor, pm = hub.agent("writer"), hub.agent("writer-2"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    before = do.finder._seen and do.finder._seen[writer]
    hub.store.reaim(writer, successor)
    do.finishes(successor, "at once")  # before the hub looked again
    do.look()
    with hub.store.db.connect() as conn:
        kept = [r["session_id"] for r in conn.execute("SELECT session_id FROM trigger_marks")]
    assert before is not None and kept == [successor]
    assert do.kept(tid) == [("writer-2", "finished")]


def test_one_that_is_gone_is_called_as_it_was_last(hub: Hub, do: Doings) -> None:
    writer, pm, state = hub.agent("writer"), hub.agent("pm"), hub.app.state
    tid = made(hub, pm, events(writer), whose="agent", by=pm)
    tools = TriggerTools(
        hub.store, state.team_tasks, state.audit, lambda *_: None, hub.service.planner, hub.engine.results
    )
    do.look()
    hub.unlisted.add(writer)
    trigger = hub.get(tid)
    assert trigger.plan is not None
    assert tools._timer_line(trigger, trigger.plan, pm).startswith("tell-me · when writer finishes · ")
    assert hub.engine._name_of(tid, writer) == "writer"


# --- how much ---------------------------------------------------------------------------------------------


def test_twenty_lines_then_how_many_more(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    for n in range(27):
        hub.store.runs.events.add(
            tid, writer, "finished", stamp(hub.clock + timedelta(seconds=n)), "writer", f"line {n:02}"
        )
    lines = do.told(tid).split("\n")
    assert [x for x in lines if x.startswith("line ")] == [f"line {n:02}" for n in range(20)]
    assert lines[lines.index("line 19") + 1] == "and 7 more"


def test_the_oldest_go_past_the_most_kept_and_are_counted(
    hub: Hub, do: Doings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(event_store, "MOST_KEPT", 3)
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    for n in range(6):
        hub.store.runs.events.add(
            tid, writer, "finished", stamp(hub.clock + timedelta(seconds=n)), "writer", f"line {n}"
        )
    lines = do.told(tid).split("\n")
    assert [x for x in lines if x.startswith("line ")] == ["line 3", "line 4", "line 5"] and "and 3 more" in lines


def test_a_line_its_session_may_not_be_sent_is_left_out(hub: Hub, do: Doings, monkeypatch: pytest.MonkeyPatch) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    for word in ("good", "bad"):
        hub.store.runs.events.add(
            tid, writer, "finished", stamp(hub.clock + timedelta(seconds=len(word))), "writer", f"line {word}"
        )
    directory = hub.app.state.directory
    refuse = directory.refuse_unowned_text

    def refuses(session: object, text: str) -> None:
        if text == "line bad":
            raise Conflict("not that")
        refuse(session, text)

    directory.refuse_unowned_text = refuses
    check = hub.app.state.team_tasks.check_run

    def checks(*args: object) -> None:  # one comes between the look at the session and the hand-over
        keep(hub, tid, writer, 60, "line unseen")
        check(*args)

    with monkeypatch.context() as meanwhile:
        meanwhile.setattr(hub.app.state.team_tasks, "check_run", checks)
        text = do.told(tid)
    assert "line good" in text and "line bad" not in text and "line unseen" not in text
    assert "line unseen" in do.told(tid)  # the next one's


# --- the run ----------------------------------------------------------------------------------------------


def test_given_back_it_keeps_its_own_and_later_ones_join(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    kept = hub.store.runs.events
    kept.add(tid, writer, "finished", stamp(hub.clock), "writer", "line one")
    hub.engine.round()
    run = hub.run(tid)
    assert hub.store.runs.give_back(run.id)
    kept.add(tid, writer, "finished", stamp(hub.clock + timedelta(seconds=1)), "writer", "line two")
    text = do.told(tid)
    assert "line one" in text and "line two" in text and len(hub.runs(tid)) == 1


def test_it_ends_by_its_last_day_though_nothing_happens(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer), last_day=hub.clock.date())
    do.look()
    hub.clock += timedelta(days=1)
    hub.store.runs.events.add(tid, writer, "finished", stamp(hub.clock), "writer", "line")
    hub.engine.round()
    assert row_of(hub, tid).ended is not None and hub.runs(tid) == [] and do.kept(tid) == []


def test_only_a_push_says_who_first_and_nothing_of_what_was_said(hub: Hub, do: Doings) -> None:
    writer = hub.agent("writer")
    tid = made(hub, None, events(writer))
    do.look()
    do.finishes(writer, "The secret chapter")
    do.look()
    hub.engine.round()
    assert hub.pushes == [("tell-me", "writer finished. Look at what it says")]
    assert hub.run(tid).state is RunState.ENDED


def test_what_they_said_is_not_kept_past_the_run(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    do.finishes(writer, "The chapter is done")
    do.look()
    do.told(tid)
    with hub.store.db.connect() as conn:
        assert [r["line"] for r in conn.execute("SELECT line FROM trigger_events")] == [""]
    hub.store.delete(tid)
    with hub.store.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM trigger_events").fetchone()["n"] == 0


def test_a_hub_that_joined_another_looks_at_nothing(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    made(hub, pm, events(writer))
    do.loop.is_hub = lambda: False
    do.look()
    assert hub.store.runs.events.seen() == {}


def test_the_triggers_that_led_to_it_are_the_runs_each_once_and_itself_last(hub: Hub, do: Doings) -> None:
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    for n, chain in enumerate((["trg_a", "trg_b"], ["trg_b", tid, "trg_c"])):
        hub.store.runs.events.add(
            tid, writer, "finished", stamp(hub.clock + timedelta(seconds=n)), "writer", "line", chain
        )
    hub.engine.round()
    with hub.store.db.connect() as conn:
        [row] = conn.execute("SELECT chain FROM trigger_runs WHERE trigger_id = ?", (tid,)).fetchall()
    assert row["chain"] == f'["trg_a", "trg_b", "trg_c", "{tid}"]'


def test_a_pushs_names_give_way_to_its_instruction() -> None:
    def did(n: int, what: str = "finished") -> KeptEvent:
        return KeptEvent(n, NOON, "t", f"s{n}", what, f"{n} " + "long name " * 20, "", [], 1)

    instruction = "x" * 200
    text = pushed([did(1), did(2)], instruction, 300)
    assert len(text) <= 300 and text.endswith(f". {instruction}") and text.startswith("1 long name")
    assert pushed([did(n) for n in range(5)], "Look", 300) == "5 sessions finished. Look"
    assert pushed([did(n) for n in range(5)] + [did(9, "failed")], "Look", 300) == "6 sessions did something. Look"


def test_the_loop_looks_at_each_change_and_again_while_it_waits(
    hub: Hub, do: Doings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(event_loop, "SETTLE", 0.0)
    looks = 0

    def look() -> None:
        nonlocal looks
        looks += 1

    monkeypatch.setattr(do.loop, "look", look)

    async def until(count: int) -> None:
        async with asyncio.timeout(5):
            while looks < count:
                await asyncio.sleep(0.005)
        await asyncio.sleep(0.05)
        assert looks == count

    async def run() -> None:
        bus = EventBus()
        task = asyncio.create_task(do.loop.run_loop(bus))
        await until(1)  # as it starts, and then not by itself
        bus.publish("sessions", None)
        await until(2)
        do.loop.wake()  # a trigger changed
        await until(3)
        monkeypatch.setattr(event_loop, "LOOK_AGAIN", 0.01)
        do.finder.waits = True
        do.loop.wake()  # from here on by itself
        async with asyncio.timeout(5):
            while looks < 7:
                await asyncio.sleep(0.005)
        task.cancel()

    asyncio.run(run())


class Looks:
    """The real looks of a running loop, counted."""

    def __init__(self, do: Doings, monkeypatch: pytest.MonkeyPatch) -> None:
        self.count, self.bus, look = 0, EventBus(), do.loop.look

        def counted() -> None:
            look()
            self.count += 1

        monkeypatch.setattr(do.loop, "look", counted)

    async def reach(self, count: int) -> None:
        async with asyncio.timeout(5):
            while self.count < count:
                await asyncio.sleep(0.005)

    async def changes(self, seconds: float) -> int:
        """Sessions change all that time. How many looks came of it."""
        before = self.count
        for _ in range(int(seconds / 0.01)):
            self.bus.publish("sessions", None)
            await asyncio.sleep(0.01)
        return self.count - before


def test_with_no_trigger_that_goes_by_sessions_it_looks_rarely_and_a_new_one_ends_that_pause(
    hub: Hub, do: Doings, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (event_loop.SETTLE, event_loop.SETTLE_UNHEARD) == (1.0, 10.0)
    monkeypatch.setattr(event_loop, "SETTLE", 0.02)
    monkeypatch.setattr(event_loop, "SETTLE_UNHEARD", 60.0)
    writer, pm = hub.agent("writer"), hub.agent("pm")
    hub.timer(pm)  # goes by the clock
    looks = Looks(do, monkeypatch)

    async def run() -> None:
        task = asyncio.create_task(do.loop.run_loop(looks.bus))
        await looks.reach(1)
        assert await looks.changes(0.3) == 0  # one look, then the long pause
        tid = made(hub, pm, events(writer))  # in the middle of it
        await looks.reach(2)
        do.finishes(writer, "The chapter is done")
        assert await looks.changes(0.3) > 2
        assert do.kept(tid) == [("writer", "finished")]
        before = looks.count
        hub.patch(tid, enabled=False)
        await looks.reach(before + 1)
        await asyncio.sleep(0.1)  # a look that had begun before it
        assert await looks.changes(0.3) == 0
        before = looks.count
        hub.patch(tid, enabled=True)
        await looks.reach(before + 1)
        assert await looks.changes(0.3) > 2
        task.cancel()

    asyncio.run(run())


def test_paused_for_running_so_much_it_still_listens(hub: Hub, do: Doings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(event_loop, "SETTLE", 0.02)
    monkeypatch.setattr(event_loop, "SETTLE_UNHEARD", 60.0)
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    hub.engine._pause(hub.get(tid), row_of(hub, tid), PausedBy.ROUNDS, hub.clock)
    looks = Looks(do, monkeypatch)

    async def run() -> None:
        task = asyncio.create_task(do.loop.run_loop(looks.bus))
        await looks.reach(1)
        assert await looks.changes(0.3) > 2
        task.cancel()

    asyncio.run(run())


@pytest.mark.parametrize("older", [False, True])
def test_a_turn_that_ended_between_the_list_and_a_new_trigger_is_not_its(hub: Hub, do: Doings, older: bool) -> None:
    """Of a session that only its state tells of. `older`: another trigger has listened all along, and hears of it."""
    writer, pm = hub.agent("writer"), hub.agent("pm")
    before = made(hub, pm, events(writer), name="before") if older else None
    do.unread.add(writer)
    hub.says(writer, state=AgentState.BUSY)
    do.look()
    directory, sessions, tids = hub.app.state.directory, hub.app.state.directory.list, []

    def listed() -> list[Session]:
        found: list[Session] = sessions()
        if not tids:
            do.later()
            hub.says(writer, state=AgentState.IDLE, last_message="Done")
            do.later()
            tids.append(made(hub, pm, events(writer)))
        return found

    directory.list = listed
    for _ in range(3):
        do.look()
    assert do.kept(tids[0]) == []
    assert before is None or do.kept(before) == [("writer", "finished")]
    hub.says(writer, state=AgentState.BUSY)
    do.look()
    hub.says(writer, state=AgentState.IDLE, last_message="The next one")
    do.look()
    assert do.kept(tids[0]) == [("writer", "finished")]


def test_sessions_are_listed_once_a_look(hub: Hub, do: Doings) -> None:
    made(hub, hub.agent("pm"), events(hub.agent("writer")))
    directory, listed = hub.app.state.directory, 0
    sessions = directory.list

    def counted() -> list[Session]:
        nonlocal listed
        listed += 1
        found: list[Session] = sessions()
        return found

    directory.list = counted
    do.look()
    assert listed == 1


def test_a_changed_trigger_is_looked_at_at_once(hub: Hub, do: Doings, monkeypatch: pytest.MonkeyPatch) -> None:
    woken: list[str] = []
    monkeypatch.setattr(do.loop, "wake", lambda: woken.append("events"))
    made(hub, hub.agent("pm"), events(hub.agent("writer")))
    assert woken
