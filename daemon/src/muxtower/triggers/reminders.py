"""A reminder: a single time that is only a push. One that no device took is tried again for up to an hour.

"No device took it" means: the push service refused it for each, or was not reached, for certain. Its run waits again
then, and keeps its number and `handed_at`, the time of its first try: a run that waits with a number is such a one. The
time of the last try is kept here alone: after a restart one goes at once, if the hour is not over, then the steps left.
A push that may have gone out is never tried again: its run ends as not known, which is pushed once, with the text."""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from muxtower.notify.ports import Reached
from muxtower.triggers.messages import clock_time
from muxtower.triggers.models import Trigger
from muxtower.triggers.plan_store import PlanRow
from muxtower.triggers.plans import RunReason, RunResult, RunState, TriggerRun
from muxtower.triggers.run_store import waits_again
from muxtower.triggers.service import TriggerService

logger = logging.getLogger("muxtower.triggers")

STEPS = tuple(timedelta(minutes=m) for m in (1, 2, 5, 10, 20, 40, 60))  # after the first try
SLACK = timedelta(minutes=1)  # the last step may be looked at this late
LATE = timedelta(minutes=1)  # out this long after its time, it says when it was due


class Reminders:
    def __init__(self, service: TriggerService) -> None:
        self.service, self.runs = service, service.store.runs
        self.again: list[datetime] = []  # when to look again, of this round
        self._tried: dict[int, datetime] = {}  # run → its last try, by this very process
        # Set by the engine: marks it `typing` if it may still go (its plan then), and what ends it.
        self.first: Callable[[Trigger, TriggerRun, datetime], PlanRow | None] = lambda _trigger, _run, _now: None
        self.next: Callable[[Trigger, TriggerRun], PlanRow | None] = lambda _trigger, _run: None
        self.end: Callable[[TriggerRun, RunResult, str | None], object] = lambda _run, _result, _why: None
        self.not_known: Callable[[TriggerRun], object] = lambda _run: None

    def hurry(self, run_id: int) -> None:
        """The owner's Run now: its next try goes in the coming round. Its hour stays."""
        self._tried.pop(run_id, None)

    def go(self, run: TriggerRun, trigger: Trigger, now: datetime) -> None:
        first = run.handed_at if waits_again(run) else None
        if first is not None:
            if now > first + STEPS[-1] + SLACK:  # muxtower, or this machine, was off meanwhile
                self._over(run, "no device took the push")
                return
            at = self._after(first, self._tried[run.id]) if run.id in self._tried else now
            if at is not None and at > now:
                self.again.append(at)
                return
        plan = self.first(trigger, run, now) if first is None else self.next(trigger, run)
        if plan is None:
            return
        due = clock_time(run.planned_at, plan.zone, now) if now - run.planned_at >= LATE else None
        try:
            reached = self.service.remind(trigger.name, trigger.instruction or "", due)
        except Exception:
            logger.exception("reminder %s: whether it was pushed is not known", trigger.id)
            reached = Reached(took=0, doubt=1, left=1)
        if reached.took:
            self._over(run, None)
        elif reached.doubt:
            self._tried.pop(run.id, None)
            self.not_known(run)
        elif not reached.left:
            self._over(run, "no device has notifications on")
        elif (at := self._after(first or now, now)) is None:
            self._over(run, "no device took the push")
        else:
            with self.runs.db.transaction():
                self.runs.set(run.id, [RunState.TYPING], state=RunState.WAITING)
                is_now = self.service.store.plans.get(trigger.id)
                # Given a new time while it was out: that change left alone what was being pushed.
                other = is_now is not None and (is_now.start, is_now.when) != (plan.start, plan.when)
                if other:
                    self.runs.drop(run.id, now, RunReason.ENDED)
            if other:
                self._tried.pop(run.id, None)
            else:
                self._tried[run.id] = now
                self.again.append(at)
            self.service.store.touched()

    @staticmethod
    def _after(first: datetime, tried: datetime) -> datetime | None:
        return next((first + step for step in STEPS if first + step > tried), None)

    def _over(self, run: TriggerRun, why: str | None) -> None:
        self._tried.pop(run.id, None)
        self.end(run, RunResult.FAILED if why else RunResult.FINISHED, why)
