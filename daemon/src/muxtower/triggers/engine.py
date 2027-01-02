"""Timers going off: a time that comes is claimed as a run that waits; once its session is quiet, the run is handed
over as one of its tasks (`teams/tasks.py`), and goes the way of every task from there. Until then it is not in that
queue, so a timer that waits never holds up a teammate's message.

Every read, decision and write of a plan is one transaction, and sessions are looked at before it, never in it (they
have locks of their own). Blocking; the loop (`timer_loop.py`) calls `round` in a thread. Two at once are safe: a time
is claimed in the database, with the move of the plan's next time."""

import json
import logging
import time
from collections.abc import Callable, Iterable, Set
from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial
from zoneinfo import ZoneInfo

from muxtower.errors import Conflict, NotFound
from muxtower.notify.models import MAX_PUSHED
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import Session
from muxtower.teams.heads import trigger_label
from muxtower.teams.ports import HeldReason
from muxtower.teams.tasks import MISSING_SECONDS, TaskService
from muxtower.triggers import clock
from muxtower.triggers.event_store import KeptEvent
from muxtower.triggers.fresh_runs import FreshRuns
from muxtower.triggers.last_metre import ITEMS, LOOK_AGAIN, LastMetre
from muxtower.triggers.messages import pushed, run_message
from muxtower.triggers.models import DeliverAction, NotifyAction, StartAction, Trigger, TriggerPatch
from muxtower.triggers.nets import ROUNDS, holds_back
from muxtower.triggers.new_runs import NewRuns, skipped_text
from muxtower.triggers.plan_store import OURS, Place, PlanRow, place_of
from muxtower.triggers.planning import following, over
from muxtower.triggers.plans import EndReason, Once, PausedBy, RunBy, RunReason, RunResult, RunState, Tell, TriggerRun
from muxtower.triggers.reminders import Reminders
from muxtower.triggers.results import ITEMS as RESULT_ITEMS
from muxtower.triggers.results import Results
from muxtower.triggers.run_store import Clear, Taken, counts, waits_again
from muxtower.triggers.service import TriggerService
from muxtower.triggers.session_events import SessionEvents

logger = logging.getLogger("muxtower.triggers")

FAILURES = 3  # in a row, and it pauses itself
LATE = timedelta(minutes=1)  # handed over this long after its time, a run is late
PUSH_NOT_KNOWN = "it cannot be told whether its push went out"
APPROVED = ("approved", "not_needed")
OPEN = (RunState.WAITING, RunState.QUEUED, RunState.TYPING, RunState.GOING)
_HELD = {
    HeldReason.PROMPT: RunReason.PROMPT,
    HeldReason.INPUT_BOX: RunReason.DRAFT,
    HeldReason.INPUT_BOX_SHELL: RunReason.DRAFT,
}


def _may_run(trigger: Trigger) -> bool:
    return trigger.enabled and trigger.approval.state in APPROVED


class TimerEngine:
    def __init__(self, service: TriggerService, tasks: TaskService) -> None:
        self.service = service
        self.store, self.plans, self.runs = service.store, service.store.plans, service.store.runs
        self.db = service.store.db
        self.tasks = tasks
        # Set by the app:
        self.continuing: Callable[[str], bool] = lambda _sid: False  # a Continue in terminal of it is not over
        self.has_tools: Callable[[Session], bool] = lambda _session: False  # its agent can call muxtower's tools
        self.clock: Callable[[], float] = time.monotonic
        self._missing: dict[int, float] = {}  # a run whose session is not found → since when
        self._started = False
        self._later: list[datetime] = []  # when one that is slowed down may go off again
        directory = tasks.directory
        self.metre = LastMetre(
            self.runs, lambda sid: directory.find(sid), lambda sid: directory.conversation(sid, 0, ITEMS).items,
            self.end, self._may_go_on, lambda: self.clock(),
        )  # fmt: skip
        self.metre.changed = self.store.touched
        self.results = Results(
            service,
            lambda sid: directory.find(sid),
            lambda sid: directory.conversation(sid, 0, RESULT_ITEMS).items,
            self.end,
        )
        self.results.continuing = lambda sid: self.continuing(sid)
        self.fresh = FreshRuns(self.runs, lambda: self.clock(), self._as_it_was)
        self.fresh.changed = self.store.touched
        self.fresh.find = lambda sid: directory.find(sid)
        self.new = NewRuns(service, lambda sid: directory.find(sid))
        self.new.message, self.new.not_known = self._marked, self._not_known
        self.new.failed, self.new.no_mode = self._not_sent, self._no_mode
        self.new.busy, self.new.has_timer = self._busy, self._has_timer
        self.reminders = Reminders(service)
        self.reminders.first = lambda trigger, run, now: (
            found[0] if (found := self._numbered(trigger, run, now, state=RunState.TYPING, session_id=None)) else None
        )
        self.reminders.next, self.reminders.not_known = self._once_more, self._not_known
        self.reminders.end = lambda run, result, why: self.end(run, result, detail=why)
        service.planner.hurry = self.reminders.hurry
        service.planner.session = self._reached
        self.settling: Callable[[str], bool] = lambda _sid: False  # idle, its last turn not told yet (`turns.py`)

    # --- a round -------------------------------------------------------------------------------------

    def round(self) -> datetime | None:
        """Blocking. What is due, then what waits. When the next time comes; None: none does."""
        now = self.service.now()
        self.fresh.again.clear()
        self._later.clear()
        self.reminders.again.clear()
        if not self._started:
            self._started = True
            self._alone("(all)", lambda: self._clear(now))
        for trigger_id, plan in self.plans.all().items():
            if plan.when is None or plan.ended is not None:
                continue
            self._alone(trigger_id, partial(self.look, trigger_id, now))
        for run in self.runs.open():
            if run.state is RunState.WAITING:
                self._alone(run.trigger_id, partial(self._hand_over, run, now))
        for run in self.runs.open():  # after them: a conversation that is slow to read holds none up
            if run.state in (RunState.QUEUED, RunState.TYPING):
                self._alone(run.trigger_id, partial(self._look_for, run))
        times = [p.next_at for p in self.plans.all().values() if p.next_at is not None and p.next_at > now]
        times += self.fresh.again + self.reminders.again + self._later
        if any(r.state is RunState.TYPING for r in self.runs.open()):
            times.append(now + timedelta(seconds=LOOK_AGAIN))
        self._alone("(pushes)", lambda: times.append(at) if (at := self.results.push_due(now)) else None)
        return min(times, default=None)

    @staticmethod
    def _alone(trigger_id: str, act: Callable[[], object]) -> None:
        """One timer's trouble never stops the others."""
        try:
            act()
        except Exception:
            logger.exception("timer %s: this round failed", trigger_id)

    def waits(self) -> bool:
        """Whether a run waits for its session, so that a change of one matters."""
        return any(r.state is RunState.WAITING and not waits_again(r) for r in self.runs.open())

    def _clear(self, now: datetime) -> None:
        """Once, at the start: what an older or a newer daemon left."""
        with self.db.transaction() as conn:
            kept = {r["id"] for r in conn.execute("SELECT id FROM triggers")}
            for gone in self.plans.all().keys() - kept:
                self.plans.delete(gone)
            for gone in self.runs.orphans():
                self.runs.forget(gone)
            self.runs.end_unreadable(now)

    def _may_go_on(self, trigger_id: str) -> bool:
        """Whether a run handed over may still be typed."""
        try:
            return _may_run(self.store.get(trigger_id))
        except NotFound:
            return False

    def _as_it_was(self, trigger: Trigger) -> bool:
        """Whether it may run, and nobody changed it since it was read. Not by its run, which its fresh start marks."""
        now = self.store.get(trigger.id)
        return _may_run(now) and now.model_copy(update={"run": trigger.run}) == trigger

    # --- its time ------------------------------------------------------------------------------------

    def look(self, trigger_id: str, now: datetime) -> None:
        """One timer: ended or paused if its session is archived, else its time claimed or skipped."""
        try:
            action = self.store.get(trigger_id).action
        except NotFound:  # deleted meanwhile
            return
        to = action.to if isinstance(action, DeliverAction) else None
        archived = to is not None and self._archived(to)
        before = after = self.plans.get(trigger_id)
        say: str | None = None
        kind = "paused"
        with self.db.transaction():
            plan = self.plans.get(trigger_id)
            if plan is None or plan.when is None or plan.ended is not None:
                return
            trigger = self.store.get(trigger_id)
            if trigger.action != action:
                return
            if not _may_run(trigger):
                self._stand_still(trigger, plan, now)
            elif plan.place is not place_of(action):  # an older daemon changed it
                self._pause(trigger, plan, None, now)
                say = f"{trigger.name} paused: where it goes was changed by an older muxtower. Look at it"
            elif archived and plan.whose == "agent":
                self._without_run(trigger, plan, now, False, RunReason.ENDED)
                self.plans.end(trigger_id, now, EndReason.ARCHIVED)
            elif archived:
                self._pause(trigger, plan, PausedBy.ARCHIVED, now)
                say = f"{trigger.name} paused: its session was archived"
            else:
                if plan.paused_by is not None:  # an older daemon switched it on: from now on, as a resume
                    start = now if isinstance(plan.when, SessionEvents) else plan.start  # a timer's grid stays
                    plan = replace(plan, paused_by=None, next_at=None, start=start)
                    self.plans.save(trigger_id, plan)
                if (why := self._move(trigger, plan, now)) is not None:
                    say, kind = f"{trigger.name} paused: {why}", f"held back {now}"  # each pause is told
            after = self.plans.get(trigger_id)
        if say is not None:
            self.service.push_once(trigger, kind, say)
        if after != before:
            self.store.touched()

    def _archived(self, to: str) -> bool:
        session = self.tasks.directory.find(to)
        return session is not None and session.archived_at is not None and not self.continuing(session.id)

    def _without_run(self, trigger: Trigger, plan: PlanRow, now: datetime, keep: bool, reason: RunReason) -> PlanRow:
        """Its run dropped, if it is not typed yet; the plan as it stands then. Without `keep`, all that waits to be
        told too."""
        dropped = trigger.run is not None and self.runs.drop(trigger.run.id, now, reason, keep=keep)
        if not keep:
            self.runs.events.drop(trigger.id)
        if dropped:
            return self.plans.get(trigger.id) or plan
        return plan

    def _stand_still(self, trigger: Trigger, plan: PlanRow, now: datetime) -> None:
        """Not enabled, whoever switched it off, or not approved (an older daemon's card, answered no): no time is
        told and no run waits."""
        plan = self._without_run(trigger, plan, now, plan.paused_by in OURS, RunReason.PAUSED)
        if plan.next_at is not None:
            self.plans.save(trigger.id, replace(plan, next_at=None))

    def _pause(self, trigger: Trigger, plan: PlanRow, by: PausedBy | None, now: datetime) -> None:
        self.store.update(trigger.id, TriggerPatch(enabled=False), owner=False)
        plan = self._without_run(trigger, plan, now, by in OURS, RunReason.PAUSED)
        self.plans.save(trigger.id, replace(plan, next_at=None, paused_by=by))

    def _move(self, trigger: Trigger, plan: PlanRow, now: datetime) -> str | None:
        """Claims its time, or skips it while its run before is under way, and moves the plan past every time that
        has come, all in the caller's transaction. Why it paused itself instead; None: it did not."""
        assert plan.when is not None
        under_way = self.runs.open_of(trigger.id)
        if isinstance(plan.when, SessionEvents):  # it never has a next time
            return self._take_up(trigger, plan, now, under_way)
        if plan.next_at is None:  # its last run is under way or over, or an older daemon left none
            if under_way is None:
                self._go_on(trigger.id, plan, now)
            return None
        if plan.next_at > now or (under_way is not None and isinstance(plan.when, Once)):
            return None  # a single time is not lost to a Run now: it goes off after it
        planned, last_day = plan.next_at, None if isinstance(plan.when, Once) else plan.ends.on
        missed = clock.passed(plan.when, ZoneInfo(plan.zone), plan.start, planned, now, last_day)
        if under_way is None:
            before = next(iter(self.runs.of(trigger.id, 1)), None)  # a single time waits for a Run now to be over
            waited = before is not None and before.ended_at is not None and before.ended_at > planned
            why = RunReason.PREVIOUS if waited else RunReason.HUB_OFF
            claimed = self.runs.claim(trigger.id, trigger.name, RunBy.PLAN, planned)
            if isinstance(claimed, TriggerRun) and now - planned >= LATE:
                self.runs.set(claimed.id, [RunState.WAITING], reason=why)
            if claimed is not Taken.PLACE and missed is not None:
                self.runs.skip(trigger.id, trigger.name, missed[0], now, RunReason.HUB_OFF, missed[1])
        else:
            times = 1 + (missed[1] if missed else 0)
            self.runs.skip(trigger.id, trigger.name, planned, now, RunReason.PREVIOUS, times)
        self.plans.save(trigger.id, replace(plan, next_at=following(plan, now)))
        return None

    def _take_up(self, trigger: Trigger, plan: PlanRow, now: datetime, under_way: TriggerRun | None) -> str | None:
        """What its sessions did and no run tells of yet: one run for all of it. Asked first whether it is over, which
        nothing else may have noticed yet: what waits goes with its end. Then whether it is held back (`nets.py`),
        also for a run that waits: what came since may be its own work coming back."""
        if under_way is not None and under_way.state is not RunState.WAITING:
            return None
        if under_way is None:
            self._go_on(trigger.id, plan, now)
        kept = self.runs.events.waiting(trigger.id, under_way.id if under_way is not None else None)
        if kept and holds_back(trigger, plan):
            found = self.store.nets.pauses(trigger.id, plan, any(e.came_round for e in kept), now)
            if found is not None:
                self._pause(trigger, plan, found[0], now)
                return found[1]
            if under_way is None and (later := self.store.nets.next_from(trigger.id, now)) is not None:
                self._later.append(later)
                return None
        if kept and under_way is None:
            self.runs.claim(trigger.id, trigger.name, RunBy.EVENT, now, self._chain(trigger.id, kept))
        return None

    @staticmethod
    def _chain(trigger_id: str, kept: list[KeptEvent]) -> list[str]:
        """The triggers that led to these, each once, without this one."""
        return [t for t in dict.fromkeys(t for e in kept for t in e.chain) if t != trigger_id]

    def _none_left(self, trigger_id: str, plan: PlanRow) -> bool:
        """Every session it names is gone, and that was told."""
        named = plan.when.sessions if isinstance(plan.when, SessionEvents) else []
        return self.runs.events.gone(named) and not self.runs.events.waiting(trigger_id)

    def _go_on(self, trigger_id: str, plan: PlanRow, now: datetime) -> None:
        """No run and no next time: its next one from now on, or its end. One that goes by what sessions do never has a
        next time, and goes on until its end is reached."""
        if isinstance(plan.when, SessionEvents):
            if (why := over(plan, now)) is not None:
                self.plans.end(trigger_id, now, why)
            elif self._none_left(trigger_id, plan):
                self.plans.end(trigger_id, now, EndReason.ARCHIVED)
            return
        later = following(plan, now)
        if later is not None:
            self.plans.save(trigger_id, replace(plan, next_at=later))
        elif isinstance(plan.when, Once):
            self.plans.end(trigger_id, now, EndReason.ONCE)
        elif plan.ends.runs is not None and plan.runs >= plan.ends.runs:
            self.plans.end(trigger_id, now, EndReason.RUNS)
        else:
            self.plans.end(trigger_id, now, EndReason.DATE)

    # --- handed over ---------------------------------------------------------------------------------

    def _hand_over(self, run: TriggerRun, now: datetime) -> None:
        trigger = self.store.get(run.trigger_id)
        if waits_again(run) and not self._is_reminder(run, trigger):  # changed since its last try
            self.runs.no_reminder(run.id)
            run = self.runs.get(run.id) or run
        if isinstance(trigger.action, StartAction):
            self._start_new(run, trigger, trigger.action)
            return
        if isinstance(trigger.action, NotifyAction):
            self._only_push(run, trigger, now)
            return
        session, gone = self._session(trigger.action.to, run)
        if session is None:
            if gone is not None:
                self.end(run, RunResult.SKIPPED, RunReason.NO_SESSION)
                text = f"{trigger.name}: a run was skipped, {trigger.action.to} could not be reached ({gone})"
                self.service.push_once(trigger, "gone", text)
            return
        clear = self.fresh.looked_at(run, session)
        waits, why = self._waits_for(session)
        if waits:
            self.fresh.waits_for_it(run.id)
            if clear is not None and why is RunReason.BUSY and run.reason is not None:
                return  # at work on its fresh start: what it waited for before says more
            if (run.reason, run.session_id) != (why, session.id):
                self.runs.set(run.id, [RunState.WAITING], reason=why, session_id=session.id)
                self.store.touched()
            return
        plan = self.plans.get(trigger.id)
        if plan is None or plan.when is None or not self.fresh.ready(run, trigger, plan, session, now):
            return
        clear, _ = self.runs.clear_of(run.id)
        not_fresh = clear is Clear.FAILED
        label, tools = trigger_label(trigger.name), self.has_tools(session)
        says = tools and trigger.plan is not None and trigger.plan.tell is Tell.ALWAYS
        never_says = says and self.results.never_says(trigger)
        can_go = self._readable(run, session)
        try:  # before the transaction: it looks at the session. The number changes nothing of it
            text = self._text(trigger, plan, run, 1, now, False, tools, never_says, not_fresh)
            self.tasks.check_run(session, text, label)
        except Conflict as exc:
            self._not_sent(run, str(exc))
            return
        with self.db.transaction():
            # As it was before its fresh start, whose own turn is no news.
            unread = {} if clear is not None else {"unread": int(session.unread)}
            numbered = self._numbered(
                trigger, run, now, {trigger.action.to, session.id}, can_go,
                state=RunState.QUEUED, session_id=session.id, **unread,
            )  # fmt: skip
            if numbered is None:
                return
            plan, number, last = numbered
            text = self._text(trigger, plan, run, number, now, last, tools, never_says, not_fresh)
            self.tasks.add_run(session.id, text, label, run.id)
        self._missing.pop(run.id, None)
        self.tasks.wake()
        self.tasks.changed()
        self.store.touched()

    def _readable(self, run: TriggerRun, session: Session) -> set[int]:
        """What may be typed there of what this run would tell: one refused is left out, as for a watcher."""
        found = set()
        for kept in self.runs.events.waiting(run.trigger_id, run.id) if run.by is RunBy.EVENT else []:
            try:
                self.tasks.directory.refuse_unowned_text(session, kept.line)
                found.add(kept.id)
            except Conflict as exc:
                logger.warning("trigger %s: an event is not told to %s: %s", run.trigger_id, session.id, exc)
                self.runs.events.delete([kept.id])
        return found

    def _take(self, run: TriggerRun, own: Set[str], only: set[int] | None) -> bool:
        """In the caller's transaction: all that no run told yet goes in with this one, but what the session it goes to
        did itself. `only`: those that were looked at. False: nothing is left, and the run is gone."""
        events = self.runs.events
        kept = events.waiting(run.trigger_id, run.id)
        events.delete(e.id for e in kept if e.session_id in own)
        kept = [e for e in kept if e.session_id not in own]
        taken = [e for e in kept if only is None or e.id in only]
        if not taken:
            self.runs.unclaim(run.id)
            return False
        events.take(run.id, (e.id for e in taken))
        chain = json.dumps([*self._chain(run.trigger_id, taken), run.trigger_id])
        self.runs.set(run.id, [RunState.WAITING], chain=chain)
        return True

    def _may_go(self, trigger: Trigger, run: TriggerRun) -> tuple[PlanRow, TriggerRun] | None:
        """In the caller's transaction: its plan and the run as they are, if it still waits and nothing changed."""
        if not self._as_it_was(trigger):
            return None
        plan, waiting = self.plans.get(trigger.id), self.runs.get(run.id)
        if plan is None or plan.when is None or plan.ended is not None or waiting is None:
            return None
        return (plan, waiting) if waiting.state is RunState.WAITING else None

    def _once_more(self, trigger: Trigger, run: TriggerRun) -> PlanRow | None:
        """A reminder's next try (`reminders.py`): numbered and counted at its first."""
        with self.db.transaction():
            if (found := self._may_go(trigger, run)) is None or not waits_again(found[1]):
                return None
            self.runs.set(run.id, [RunState.WAITING], state=RunState.TYPING)
            return found[0]

    def _numbered(
        self,
        trigger: Trigger,
        run: TriggerRun,
        now: datetime,
        own: Set[str] = frozenset(),
        only: set[int] | None = None,
        **values: object,
    ) -> tuple[PlanRow, int, bool] | None:
        """It goes now, in the caller's transaction: counted, and given its number. Its plan then, the number, and
        whether none comes after it. None: paused, or changed meanwhile: the next round goes by what it is now."""
        if (found := self._may_go(trigger, run)) is None:
            return None
        plan, waiting = found
        held = run.by is RunBy.EVENT and holds_back(trigger, plan)
        if held and self._too_often(run, own, now):  # came since the last look: the next one pauses it
            return None
        if run.by is RunBy.EVENT and not self._take(run, own, only):
            return None
        came_round = held and any(e.came_round for e in self.runs.events.of(run.id))
        rounds = self.store.nets.rounds(trigger.id, now) + 1 if came_round else None
        number = self.runs.next_number(trigger.id, trigger.name)
        if counts(run):
            plan = replace(plan, runs=plan.runs + 1)
            if plan.next_at is not None and following(plan, now) is None:
                plan = replace(plan, next_at=None)  # its number of runs is reached
            self.plans.save(trigger.id, plan)
        late = counts(run) and now - run.planned_at >= LATE
        self.runs.set(run.id, [RunState.WAITING], number=number, name=trigger.name, handed_at=now, late=int(late),
                      reason=waiting.reason if late else None, round=rounds, **values)  # fmt: skip
        if held:
            self.store.nets.handed(trigger.id, now)
        none_after = plan.next_at is None
        if isinstance(plan.when, SessionEvents):
            none_after = over(plan, now) is not None or self._none_left(trigger.id, plan)
        return plan, number, counts(run) and none_after

    def _too_often(self, run: TriggerRun, own: Set[str], now: datetime) -> bool:
        kept = self.runs.events.waiting(run.trigger_id, run.id)
        came_round = any(e.came_round for e in kept if e.session_id not in own)
        return came_round and self.store.nets.rounds(run.trigger_id, now) >= ROUNDS

    def _not_sent(self, run: TriggerRun, why: str) -> None:
        """It failed before its agent had it. A single time has no next one, nor a task whose push would tell."""
        plan, trigger = self.plans.get(run.trigger_id), self.store.get(run.trigger_id)
        if self.end(run, RunResult.FAILED, detail=why) and plan is not None and isinstance(plan.when, Once):
            text = f"{trigger.name}: its run failed before it was sent ({why.rstrip('.')})"
            self.service.push_once(trigger, "failed", text)

    @staticmethod
    def _is_reminder(run: TriggerRun, trigger: Trigger) -> bool:
        """A single time that is only a push, run by its plan: tried again where no device took it."""
        once = trigger.plan is not None and isinstance(trigger.plan.when, Once)
        return isinstance(trigger.action, NotifyAction) and once and run.by is RunBy.PLAN

    def _only_push(self, run: TriggerRun, trigger: Trigger, now: datetime) -> None:
        """Its text to the owner's devices. Marked before it goes out: a stop in between never sends it twice."""
        if self._is_reminder(run, trigger):
            self.reminders.go(run, trigger, now)
            return
        with self.db.transaction():
            if self._numbered(trigger, run, now, state=RunState.TYPING, session_id=None) is None:
                return
            told, text = self.runs.events.of(run.id), trigger.instruction or ""
        try:
            text = pushed(told, text, MAX_PUSHED) if told else text
            failed = None if self.service.push(trigger.name, text) else "no device took the push"
        except Exception:
            logger.exception("timer %s: could not push", trigger.id)
            failed = "it could not be pushed"
        self.end(run, RunResult.FAILED if failed else RunResult.FINISHED, detail=failed)

    # --- a new session each time (`new_runs.py`) -----------------------------------------------------

    def _start_new(self, run: TriggerRun, trigger: Trigger, action: StartAction) -> None:
        plan = self.plans.get(trigger.id)
        if plan is None or plan.when is None or plan.place is not Place.NEW:
            return
        if not self.new.online(action.machine):
            if (run.reason, run.session_id) != (RunReason.OFFLINE, None):
                self.runs.set(run.id, [RunState.WAITING], reason=RunReason.OFFLINE, session_id=None)
                self.store.touched()
        elif self.new.lacks_mode(action.machine, action.runtime, action.permission_mode):
            self._no_mode(trigger.id, f"{action.runtime} has no permission mode {action.permission_mode} there")
        elif (sessions := self.new.too_many(trigger.id)) is not None:
            told = self.runs.skipped_for_sessions(trigger.id)
            if self.end(run, RunResult.SKIPPED, RunReason.SESSIONS, detail=sessions) and not told:
                # One push until a run went again; a kind of its own, as a second time may come within the hour.
                self.service.push_once(trigger, f"sessions {run.id}", skipped_text(trigger.name, sessions))
        else:
            self.new.go(run, trigger, action)

    def _marked(self, run: TriggerRun, trigger: Trigger, tools: bool) -> str | None:
        """Written down before its session is started; its message. None: not now."""
        now = self.service.now()
        never_says = tools and trigger.plan is not None and trigger.plan.tell is Tell.ALWAYS
        never_says = never_says and self.results.never_says(trigger)
        with self.db.transaction():
            made = {r.session_id for r in self.runs.made(trigger.id) if r.session_id}
            numbered = self._numbered(trigger, run, now, made, state=RunState.TYPING, session_id=None, unread=0)
            if numbered is None:
                return None
            plan, number, last = numbered
            text = self._text(trigger, plan, run, number, now, last, tools, never_says)
        self.store.touched()
        return text

    def _no_mode(self, trigger_id: str, why: str) -> None:
        """The mode its sessions run in, which the owner approved, is gone: never another in its place."""
        now = self.service.now()
        with self.db.transaction():
            trigger, plan = self.store.get(trigger_id), self.plans.get(trigger_id)
            if plan is None or plan.when is None or plan.ended is not None or not _may_run(trigger):
                return
            self._pause(trigger, plan, PausedBy.MODE, now)
        self.store.touched()
        self.service.push_once(trigger, "mode", f"{trigger.name} paused: {why}")

    def _has_timer(self, session_id: str) -> bool:
        """One that still goes to it: a timer that will go off again (one that ended, or that anyone paused, has no
        next time), or one for events from outside, or for what sessions do, that is on and approved."""
        plans = self.plans.all()
        return any(
            isinstance(t.action, DeliverAction) and t.action.to == session_id and self._goes_off(t, plans.get(t.id))
            for t in self.store.all()
        )

    @staticmethod
    def _goes_off(trigger: Trigger, plan: PlanRow | None) -> bool:
        if plan is None:
            return trigger.enabled and trigger.approval.state == "approved"
        if isinstance(plan.when, SessionEvents):
            # Paused by itself for running so much without the owner, it goes on with one tap.
            on = trigger.enabled or plan.paused_by in OURS
            return on and trigger.approval.state in APPROVED and plan.ended is None
        return plan.next_at is not None

    def _busy(self, session_id: str) -> bool:
        """Something goes there, waits to, or takes its place."""
        return (
            self.continuing(session_id)
            or self.settling(session_id)
            or any(r.session_id == session_id for r in self.runs.open())
            or any(t.to_id == session_id for t in self.tasks.repo.held())
        )

    def _text(
        self, trigger: Trigger, plan: PlanRow, run: TriggerRun, number: int, now: datetime, last: bool, tools: bool,
        never_says: bool, not_fresh: bool = False,
    ) -> str:  # fmt: skip
        return run_message(
            trigger.name, trigger.instruction or "", plan, number, run.by, run.planned_at, now, last=last, tools=tools,
            never_says=never_says, not_fresh=not_fresh,
            name_of=partial(self._name_of, trigger.id), told=self.runs.events.of(run.id),
            came_round=came.round if (came := self.runs.get(run.id)) is not None else None,
        )  # fmt: skip

    def _name_of(self, trigger_id: str, session_id: str) -> str:
        session = self.tasks.directory.find(session_id)
        return session.name if session is not None else self.runs.events.names(trigger_id).get(session_id, session_id)

    def _session(self, to: str, run: TriggerRun) -> tuple[Session | None, str | None]:
        """Whom it goes to now, by the rule of a delivery; or why it cannot be told. Neither: it may come back (its
        machine has not reported yet, a role that is passed on, which nobody or two hold for a moment, a Continue in
        terminal under way)."""
        try:
            session = self.tasks.receiver(to, None).session
        except (NotFound, Conflict) as exc:
            if self.continuing(to):
                return None, None
            since = self._missing.setdefault(run.id, self.clock())
            if self.clock() - since < MISSING_SECONDS:
                return None, None
            del self._missing[run.id]
            return None, str(exc)
        self._missing.pop(run.id, None)
        if session.archived_at is not None:
            return None, None if self.continuing(session.id) else f"{session.name} is archived"
        return session, None

    def _reached(self, to: str) -> Session | None:
        try:
            return self.tasks.receiver(to, None).session
        except (NotFound, Conflict):
            return None

    def _waits_for(self, session: Session) -> tuple[bool, RunReason | None]:
        """Whether it is not quiet, and why where there is a word for it. After a failed turn: as long as its tasks
        would wait too (`releases.py`), so that one that failed is tried again and a limit waited for."""
        if session.offline:
            return True, RunReason.OFFLINE
        if session.fresh_start is not None or session.state in (AgentState.BUSY, AgentState.UNKNOWN):
            return True, RunReason.BUSY
        if session.state == AgentState.ERROR:
            if not self.tasks.releases.due(session):
                error = session.pending.error if session.pending else None
                limited = error is not None and error.kind == ErrorKind.USAGE_LIMIT
                return True, RunReason.LIMIT if limited else None
        elif session.state != AgentState.IDLE:
            return True, RunReason.PROMPT
        if session.unsent is not None:
            return True, RunReason.DRAFT
        if self.settling(session.id):  # else the turn before would end as this run's, and nobody hear of it
            return True, RunReason.BUSY
        # Another timer's run is in there: two at once would share one turn, and one result.
        if any(r.session_id == session.id and r.state in (RunState.TYPING, RunState.GOING) for r in self.runs.open()):
            return True, RunReason.BUSY
        # Something else is on its way in, or stands before what keeps it out.
        held = next((t for t in self.tasks.repo.held() if t.to_id == session.id), None)
        if held is None:
            return False, None
        return True, _HELD.get(HeldReason(held.held_reason), RunReason.BUSY) if held.held_reason else RunReason.BUSY

    def _look_for(self, run: TriggerRun) -> None:
        """One that may have gone in (`last_metre.py`). Not known in the end: a single time is said once, as it will
        not come again; a repeating one takes its next time."""
        if run.state is RunState.TYPING and run.session_id is None:  # its session was being started, or its push sent
            if not self.new.started_by_us(run.id):  # muxtower stopped in between: it may be there
                self._not_known(run)
            return
        if self.metre.look(run.id) is False:
            self._not_known(run)

    def left_behind(self, session_id: str) -> None:
        """Another session takes its place, which does not hold its conversation: a run typed there cannot be followed
        any more. Safe to do twice."""
        for run in self.runs.open():
            if run.session_id == session_id and run.state is RunState.TYPING:
                self._not_known(run)
            elif run.session_id == session_id and run.state is RunState.GOING:
                self.results.left_behind(run)

    def _not_known(self, run: TriggerRun) -> None:
        _, told = self.runs.task_of(run.id)
        plan = self.plans.get(run.trigger_id)
        trigger = self.store.get(run.trigger_id) if plan is not None else None  # None: deleted meanwhile
        detail = PUSH_NOT_KNOWN if trigger is not None and self._is_reminder(run, trigger) else None
        if not self.end(run, RunResult.NOT_KNOWN, detail=detail, was=[RunState.TYPING]) or told:
            return
        if plan is not None and trigger is not None and isinstance(plan.when, Once):
            text = f"{trigger.name}: it cannot be told whether its run reached its session. Look there"
            if plan.place is Place.NEW:
                text = f"{trigger.name}: it cannot be told whether its new session was started. Look in the list"
            elif plan.place is Place.PUSH:
                text = f"{trigger.name}: {PUSH_NOT_KNOWN}: {trigger.instruction}"
            self.service.push_once(trigger, "not known", text)

    # --- its end -------------------------------------------------------------------------------------

    def end(
        self, run: TriggerRun, result: RunResult, reason: RunReason | None = None, detail: str | None = None,
        was: Iterable[RunState] = OPEN, held_push: int = 0, others: bool | None = None,
    ) -> bool:  # fmt: skip
        """A run is over, and its timer goes on, or ends with it. `others`: another message came into its turn. False:
        it had ended already, or is none of `was`."""
        now, say = self.service.now(), None
        with self.db.transaction():
            if result is RunResult.SKIPPED and reason is not None:
                done = self.runs.drop(run.id, now, reason, detail)
            else:
                values: dict[str, object] = {"reason": reason} if reason is not None else {}
                if others is not None:
                    values["others"] = int(others)
                done = self.runs.set(run.id, was, state=RunState.ENDED, result=result, ended_at=now, detail=detail,
                                     held_push=held_push, **values)  # fmt: skip
            plan = self.plans.get(run.trigger_id)
            if done and plan is not None and plan.when is not None and plan.ended is None:
                trigger = self.store.get(run.trigger_id)
                plan = self._counted(trigger.id, plan, result, reason)
                if plan.next_at is None and _may_run(trigger):
                    self._go_on(trigger.id, plan, now)
                    plan = self.plans.get(trigger.id) or plan
                if plan.failures >= FAILURES and plan.ended is None and _may_run(trigger):
                    self._pause(trigger, replace(plan, failures=0), PausedBy.FAILURES, now)
                    say = f"{trigger.name} paused: its last {FAILURES} runs failed" + (f" ({detail})" if detail else "")
        if say is not None:
            self.service.push_once(trigger, "failures", say)
        if done:
            self._missing.pop(run.id, None)
            self.store.touched()
            self.new.ended(run)
        return done

    def _counted(self, trigger_id: str, plan: PlanRow, result: RunResult, reason: RunReason | None) -> PlanRow:
        """Its failures in a row. A usage limit is none, and one that is not known says nothing."""
        failures = plan.failures
        if result is RunResult.FAILED and reason is not RunReason.LIMIT:
            failures += 1
        elif result in (RunResult.FINISHED, RunResult.NOTHING_NEW):
            failures = 0
        if failures != plan.failures:
            plan = replace(plan, failures=failures)
            self.plans.save(trigger_id, plan)
        return plan
