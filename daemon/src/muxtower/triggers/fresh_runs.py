"""A timer's fresh start: before a run goes in, its session's agent starts an empty conversation and gets its handover
(`sessions/fresh_start.py`), and the run follows once it has taken that in.

By "quiet" only an hour after the owner last wrote there: what they are in the middle of is never cleared away. Where
their words are not kept (an older machine), its last activity counts, the timer's own runs among it.

The run is marked `clearing` before anything is typed, and a marked run is never cleared again: a stop in between may
cost it the clear, never the conversation twice. `started`: the clear is known to be under way. Then `cleared`, or
`failed`, where it did not work or nobody can tell: the run goes in all the same, and its message says so. Or
`needless`: nobody has used its session yet, so the run goes in at once.

The handover's own turn is not news: nothing is pushed of it and it leaves no unread mark (`Results`), unless the owner
wrote there meanwhile. A failure or a question in it is told as always."""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from muxtower.errors import Conflict, NotSent, box_taken, nothing_to_clear, nothing_typed
from muxtower.sessions.fresh_failures import Failed
from muxtower.sessions.fresh_start import CLOCKS_APART
from muxtower.sessions.models import Session
from muxtower.triggers.models import Trigger
from muxtower.triggers.plan_store import PlanRow
from muxtower.triggers.plans import Fresh, RunReason, RunState, TriggerRun
from muxtower.triggers.run_store import Clear, RunStore

logger = logging.getLogger("muxtower.triggers")

QUIET = timedelta(hours=1)  # since the owner last wrote there
SETTLED = 5.0  # seconds idle once it has started: its handover's turn shows by then, or word that it failed
NO_SIGN = timedelta(seconds=30)  # no more waiting for a clear that nobody saw begin
SAME = timedelta(minutes=2)  # its machine is a while in answering: typed this long after the mark, it is still its own
REFUSED = 120.0  # seconds it is refused, for anything but a draft: the run goes in without


def recent(session: Session, now: datetime) -> datetime | None:
    """When the owner last wrote there, if that is within the hour."""
    at = session.owner_wrote_at or session.updated_at
    return at if at + QUIET > now else None


def seen(session: Session, at: datetime, shown: datetime | None) -> bool:
    """Whether the owner was shown `shown` and goes ahead: the very time of their last words. Activity moves by itself,
    so there any time shown within the hour stands. A later one than is known was never shown."""
    if shown is None:
        return False
    return shown == at if session.owner_wrote_at is not None else at - QUIET < shown <= at


class FreshRuns:
    def __init__(self, runs: RunStore, clock: Callable[[], float], may_go: Callable[[Trigger], bool]) -> None:
        self.runs, self.clock, self.may_go = runs, clock, may_go
        # Set by the app: types the clear command into a session; `SessionDirectory.fresh_start`.
        self.clear: Callable[[str], object] = self._cannot
        self.find: Callable[[str], Session | None] = lambda _sid: None
        self.changed: Callable[[], object] = lambda: None
        # Set by the app: whether the owner asked to resume what stands there (`sessions/resumes.py`).
        self.resumes: Callable[[str], bool] = lambda _sid: False
        self.again: list[datetime] = []  # when to look again, of this round
        self._idle: dict[int, float] = {}  # by run: since when it has been idle after its clear
        self._refused: dict[int, float] = {}

    @staticmethod
    def _cannot(_sid: str) -> None:
        raise Conflict("this session cannot start fresh from muxtower")

    def looked_at(self, run: TriggerRun, session: Session) -> Clear | None:
        """Each round, before anything is decided: its mark. Of another session than it goes to now, it counts for
        nothing; and a clear seen under way has begun, whatever became of the call."""
        word, _ = self.runs.clear_of(run.id)
        if run.session_id not in (None, session.id):
            self._forget(run.id)
            self.runs.set(run.id, [RunState.WAITING], fresh=None, fresh_at=None, seen_wrote_at=None,
                          session_id=session.id)  # fmt: skip
            return None
        if word is Clear.CLEARING and session.fresh_start is not None:
            self.runs.set(run.id, [RunState.WAITING], fresh=Clear.STARTED)
            return Clear.STARTED
        if word is Clear.STARTED and session.fresh_start is not None:
            self._idle.pop(run.id, None)
        return word

    def ready(self, run: TriggerRun, trigger: Trigger, plan: PlanRow, session: Session, now: datetime) -> bool:
        """Of a session that is quiet: whether its run may go in now."""
        word, at = self.runs.clear_of(run.id)
        if word is None:
            if plan.fresh is Fresh.OFF:
                return True
            if self.resumes(session.id):
                return self._waits(run, session, RunReason.LIMIT)
            if plan.fresh is Fresh.QUIET and session.capabilities.fresh_start:
                if (at := self._in_use(run, session, now)) is not None:
                    self._refused.pop(run.id, None)
                    self.again.append(at + QUIET)
                    return self._waits(run, session, RunReason.NOT_QUIET)
            return self._clear(run, trigger, plan, session, now)
        if word is Clear.STARTED:
            since = self._idle.setdefault(run.id, self.clock())
            if self.clock() - since < SETTLED:
                self.again.append(now + timedelta(seconds=SETTLED))
                return False
            return self._is(run, Clear.CLEARED)
        if word is Clear.CLEARING:
            assert at is not None
            if at <= now < at + NO_SIGN:
                self.again.append(at + NO_SIGN)
                return False
            return self._is(run, Clear.FAILED)
        return True

    def _in_use(self, run: TriggerRun, session: Session, now: datetime) -> datetime | None:
        """When the owner wrote there, if it is too short ago to clear it. A Run now is asked before it is made, and is
        then held to what was seen: words written since keep it waiting as any run. (So would one of an agent's, if
        agents ever have a Run now: it could confirm nothing.)"""
        at, shown = recent(session, now), self.runs.seen_wrote(run.id)
        if at is None or (shown is not None and (at <= shown or session.owner_wrote_at is None)):
            return None
        return at

    def waits_for_it(self, run_id: int) -> None:
        """It waits for its session: what refused the clear before is over, and its time is counted anew."""
        self._refused.pop(run_id, None)

    def _waits(self, run: TriggerRun, session: Session, why: RunReason) -> bool:
        if (run.reason, run.session_id) != (why, session.id):
            self.runs.set(run.id, [RunState.WAITING], reason=why, session_id=session.id)
            self.changed()
        return False

    def _is(self, run: TriggerRun, word: Clear) -> bool:
        self._forget(run.id)
        return self.runs.set(run.id, [RunState.WAITING], fresh=word)

    def _clear(self, run: TriggerRun, trigger: Trigger, plan: PlanRow, session: Session, now: datetime) -> bool:
        session = self.find(session.id) or session  # as it is now: the round may have read it a while ago
        can = session.capabilities.fresh_start
        with self.runs.db.transaction():
            if not self.may_go(trigger) or self.runs.clear_of(run.id)[0] is not None:
                return False  # paused, changed or marked meanwhile: the next round goes by what it is now
            if can and plan.fresh is Fresh.QUIET and self._in_use(run, session, now) is not None:
                self.again.append(now)  # written to just now: that round says so
                return False
            word = Clear.CLEARING if can else Clear.FAILED
            if not self.runs.set(run.id, [RunState.WAITING], fresh=word, fresh_at=now, session_id=session.id,
                                 unread=int(session.unread)):  # fmt: skip
                return False
        if not can:
            return True
        try:
            self.clear(session.id)
        except Exception as exc:  # noqa: BLE001 - what it says decides
            return self._not_cleared(run, session, now, exc)
        self._refused.pop(run.id, None)
        self.runs.set(run.id, [RunState.WAITING], fresh=Clear.STARTED)
        self.changed()
        return False

    def _not_cleared(self, run: TriggerRun, session: Session, now: datetime, exc: Exception) -> bool:
        if not nothing_typed(exc):
            logger.warning("run %s: whether its session was cleared cannot be told: %s", run.id, type(exc).__name__)
            self.again.append(now + NO_SIGN)
            return False  # marked as it is: seen under way, or given up on
        if nothing_to_clear(exc):
            return self._is(run, Clear.NEEDLESS)
        since = self._refused.setdefault(run.id, self.clock())
        if not isinstance(exc, NotSent) and not box_taken(exc) and self.clock() - since >= REFUSED:
            logger.info("run %s: its session was not cleared: %s", run.id, exc)
            return self._is(run, Clear.FAILED)
        self.runs.set(run.id, [RunState.WAITING], fresh=None, fresh_at=None)
        if isinstance(exc, NotSent) or box_taken(exc):
            self._refused.pop(run.id, None)
        why = RunReason.OFFLINE if isinstance(exc, NotSent) else RunReason.DRAFT if box_taken(exc) else RunReason.BUSY
        return self._waits(run, session, why)

    def failed(self, session_id: str, failed: Failed) -> bool:
        """A fresh start of this session failed: whether it was a run's own, which then goes in and says so itself."""
        for run in self.runs.open():
            word, at = self.runs.clear_of(run.id)
            if run.session_id != session_id or word is None or at is None or word in (Clear.FAILED, Clear.NEEDLESS):
                continue
            if failed.started is None:  # an older node's word, which comes at once
                if word is Clear.CLEARED:
                    continue
            elif not at - CLOCKS_APART <= failed.started <= at + SAME:
                continue  # another one's, told late or asked for since
            self._forget(run.id)
            self.runs.set(run.id, list(RunState), fresh=Clear.FAILED)
            self.changed()
            return True
        return False

    def _forget(self, run_id: int) -> None:
        self._idle.pop(run_id, None)
        self._refused.pop(run_id, None)
