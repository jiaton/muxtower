"""A run on its way into its session, marked so that its text is never typed twice: `typing` just before the first key;
back to `queued` where clearly nothing was typed; `going` once it is delivered. Found on `typing` with nobody typing
it (muxtower stopped, a node that did not answer, an Enter not taken), it is looked for in the conversation by its
first line, never typed again: there, it is going; not there within a minute, it is not known.

The delivery of tasks (`teams/tasks.py`, as `RunMarks`) makes the marks; the engine's rounds look."""

import logging
from collections.abc import Callable
from datetime import datetime

from muxtower.sessions.models import ConversationItem, ConversationItemKind, Session
from muxtower.triggers.messages import first_line
from muxtower.triggers.plans import RunResult, RunState, TriggerRun
from muxtower.triggers.run_store import RunStore

logger = logging.getLogger("muxtower.triggers")

LOOKED_FOR = 60.0  # seconds a run that may have gone in is looked for, while its session can be reached
LOOK_AGAIN = 5.0
ITEMS = 200  # of the conversation's end


class LastMetre:
    def __init__(
        self, runs: RunStore, find: Callable[[str], Session | None], items: Callable[[str], list[ConversationItem]],
        end: Callable[..., bool], may_run: Callable[[str], bool], clock: Callable[[], float],
    ) -> None:  # fmt: skip
        self.runs, self.find, self.items, self.end, self.clock = runs, find, items, end, clock
        self.may_run = may_run  # whether a trigger is there, switched on and approved
        self.changed: Callable[[], object] = lambda: None
        self._by_us: set[int] = set()  # being typed now, by this process
        self._since: dict[int, float] = {}  # first looked for

    # --- the delivery's marks ------------------------------------------------------------------------

    def typing(self, run_id: int) -> bool:
        """Just before its first key. False: it is not to be typed (typed already, or its timer is gone, paused or
        rejected since: then it waits again, and the next round drops it)."""
        self._by_us.add(run_id)
        with self.runs.db.transaction():
            run = self.runs.get(run_id)
            if run is None or run.state is not RunState.QUEUED:
                return False
            if not self.may_run(run.trigger_id):
                self.runs.give_back(run_id)
                return False
            return self.runs.set(run_id, [RunState.QUEUED], state=RunState.TYPING)

    def not_typed(self, run_id: int) -> None:
        self.runs.set(run_id, [RunState.TYPING], state=RunState.QUEUED)

    def going(self, run_id: int) -> None:
        if self.runs.set(run_id, [RunState.TYPING], state=RunState.GOING):
            self._since.pop(run_id, None)
            self.changed()

    def back(self, run_id: int) -> bool:
        """Its session is archived or gone: it waits again, out of the session's tasks."""
        given = self.runs.give_back(run_id)
        if given:
            self.changed()
        return given

    def refused(self, run_id: int, why: str) -> None:
        if (run := self.runs.get(run_id)) is not None:
            self.end(run, RunResult.FAILED, detail=why)

    def landed(self, run_id: int) -> None:
        """Whatever came of it, nobody types it any more."""
        self._by_us.discard(run_id)

    # --- looked for ----------------------------------------------------------------------------------

    def look(self, run: TriggerRun, now: datetime) -> bool | None:
        """A run `queued` or `typing`: whether it can be told that it goes; None: not yet, or nothing to tell."""
        task, _ = self.runs.task_of(run.id)
        if run.id in self._by_us or (run.state is RunState.QUEUED and task == "held"):
            return None
        # Queued without a task that waits: an older daemon, which knows no marks, took it.
        self.runs.set(run.id, [RunState.QUEUED], state=RunState.TYPING)
        if task == "delivered":
            self.going(run.id)
            return True
        session = self.find(run.session_id) if run.session_id else None
        if session is not None and session.offline:
            return None  # its conversation cannot be read, yet
        since = self._since.setdefault(run.id, self.clock())
        if session is not None and self._said(session, run):
            self.going(run.id)
            return True
        if self.clock() - since < LOOKED_FOR:
            return None
        del self._since[run.id]
        return False

    def _said(self, session: Session, run: TriggerRun) -> bool:
        if run.number is None:
            return False
        try:
            items = self.items(session.id)
        except Exception as exc:  # noqa: BLE001 - no conversation to read, or not now
            logger.info("run %s: %s's conversation cannot be read (%s)", run.id, session.id, type(exc).__name__)
            return False
        line = first_line(run.name, run.number)
        return any(i.kind is ConversationItemKind.PROMPT and (i.text or "").lstrip().startswith(line) for i in items)
