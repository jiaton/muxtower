"""A timer's new session each time: a run starts it with its message as the first prompt, and is followed there as any.

A start takes a while (another machine's, up to minutes) and is done aside, never in the timers' round. The run is
marked `typing`, with no session yet, before anything is started. So a stop in between ends it as not known, for the
session may be there: it is never started twice. Only where nothing was started for certain does it wait again.

The last three of its sessions that are over stay, the ones before are archived. Never one that is at work or needs
the owner, that they pinned or wrote in, or that anything else waits for: those are looked at again after the trigger's
next run. One that a timer or events from outside still go to is at work too. Three at work or waiting for the owner:
the next run is skipped and names them, with one push until a run went in again.

Known limits. An older machine does not tell the owner's words: there, anything that happened in a session after its run
counts as theirs, by that machine's clock. What they type in a node's own terminal in the moment it is archived is lost,
as with any archive."""

import logging
import threading
from collections.abc import Callable
from functools import partial

from muxtower.errors import Conflict, ConflictCode, NotSent, Unavailable
from muxtower.mcp.session_tools import StartArgs
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.models import AgentState, Queue
from muxtower.sessions.models import Session
from muxtower.triggers.models import StartAction, Trigger
from muxtower.triggers.plans import RunReason, RunState, TriggerRun
from muxtower.triggers.service import TriggerService

logger = logging.getLogger("muxtower.triggers")

AT_ONCE = 3  # its sessions at work or waiting for the owner: no more is started
KEPT = 3  # its sessions that are over and stay


def _aside(act: Callable[[], None]) -> None:
    threading.Thread(target=act, name="timer-start", daemon=True).start()


def _open(session: Session) -> bool:
    """At work, or waiting for the owner."""
    return session.state is not AgentState.IDLE or session.needs_you or session.pending is not None


def _in_use(session: Session) -> bool:
    """Not over yet, as its machine tells it, or the owner's own."""
    waits = session.held_inputs or session.unsent or session.fresh_start or session.background_tasks
    asks = session.summary is not None and session.summary.needs
    cannot = session.offline or session.terminal_closed or not session.capabilities.archive
    return bool(_open(session) or waits or asks or cannot or session.pinned or session.queue is not Queue.NONE)


class NewRuns:
    def __init__(self, service: TriggerService, find: Callable[[str], Session | None]) -> None:
        self.store, self.runs = service.store, service.store.runs
        self.find = find
        # Set by the engine:
        self.message: Callable[[TriggerRun, Trigger, bool], str | None] = lambda _run, _trigger, _tools: None
        self.failed: Callable[[TriggerRun, str], object] = lambda _run, _why: None
        self.not_known: Callable[[TriggerRun], object] = lambda _run: None
        self.no_mode: Callable[[str, str], object] = lambda _trigger_id, _why: None
        self.has_timer: Callable[[str], bool] = lambda _sid: False  # a trigger still goes to it
        self.busy: Callable[[str], bool] = lambda _sid: False  # something else goes there, or waits to
        # Set by the app:
        self.start: Callable[[StartArgs, str, str], str] = self._cannot
        self.online: Callable[[str | None], bool] = lambda _machine: True
        self.has_tools: Callable[[StartAction], bool] = lambda _action: False
        self.lacks_mode: Callable[[str | None, str, str | None], bool] = lambda _machine, _runtime, _mode: False
        self.archive: Callable[[str, Callable[[], bool], str], object] = lambda _sid, _may, _actor: None
        self.box: Callable[[str], BoxState] = lambda _sid: BoxState.EMPTY
        self.aside: Callable[[Callable[[], None]], None] = _aside
        # A run's own session was started (`causes.py`): set by the app.
        self.began: Callable[[int, str], object] = lambda _run, _sid: None
        self._starting: set[int] = set()  # being started by this very process
        self._tidying = threading.Lock()

    @staticmethod
    def _cannot(_args: StartArgs, _actor: str, _approved: str) -> str:
        raise Conflict("sessions cannot be started here")

    def started_by_us(self, run_id: int) -> bool:
        return run_id in self._starting

    def _at_work(self, session: Session) -> bool:
        return _open(session) or self.has_timer(session.id)

    def too_many(self, trigger_id: str) -> str | None:
        """Those of its sessions that are at work or wait for the owner, by name, where no more may start."""
        sessions = [s for r in self.runs.made(trigger_id) if (s := self.find(r.session_id or "")) is not None]
        names = [s.name for s in sessions if s.archived_at is None and self._at_work(s)]
        return ", ".join(names) if len(names) >= AT_ONCE else None

    def go(self, run: TriggerRun, trigger: Trigger, action: StartAction) -> None:
        """Marks it, and starts its session aside."""
        self._starting.add(run.id)
        try:
            text = self.message(run, trigger, self.has_tools(action))
        except BaseException:
            self._starting.discard(run.id)
            raise
        if text is None:  # paused, or changed meanwhile
            self._starting.discard(run.id)
            return
        self.aside(partial(self._go, run, trigger, action, text))

    def _go(self, run: TriggerRun, trigger: Trigger, action: StartAction, text: str) -> None:
        try:
            self._start(run, trigger, action, text)
        except Exception:
            logger.exception("run %s of %s: what came of its start is not written down", run.id, trigger.name)
        finally:
            self._starting.discard(run.id)
            self.store.touched()
        self.tidy(trigger.id)

    def _start(self, run: TriggerRun, trigger: Trigger, action: StartAction, text: str) -> None:
        approved = self.store.approved_mode(trigger.id, run.id, trigger.content)
        if approved is None:
            self.runs.not_started(run.id)
            return
        args = StartArgs(cwd=action.cwd, machine=action.machine, role=action.role, project=action.project,
                         runtime=action.runtime, prompt=text)  # fmt: skip
        try:
            session_id = self.start(args, f"trigger {trigger.name}", approved)
        except NotSent:
            self.runs.not_started(run.id, RunReason.OFFLINE)
        except Unavailable as exc:
            logger.warning("run %s of %s: whether its session was started is not known: %s", run.id, trigger.name, exc)
            self.not_known(run)
        except Exception as exc:  # noqa: BLE001 - told as the run's failure
            if isinstance(exc, Conflict) and exc.response.code is ConflictCode.MODE_GONE:
                self.runs.not_started(run.id)
                self.no_mode(trigger.id, str(exc))
            else:
                self.failed(run, str(exc))
        else:
            self.began(run.id, session_id)
            if not self.runs.set(run.id, [RunState.TYPING], state=RunState.GOING, session_id=session_id, made=1):
                logger.warning("%s was deleted as its run started session %s: it stays", trigger.name, session_id)

    # --- the ones before -----------------------------------------------------------------------------

    def tidy(self, trigger_id: str) -> None:
        """Blocking. Archives its sessions that are over, but for the last three."""
        with self._tidying:  # two at once would each keep three of their own
            over = []
            for run in self.runs.made(trigger_id):
                session = self.find(run.session_id or "")
                if session is None or session.archived_at is not None:
                    continue
                if run.state is RunState.ENDED and not self._at_work(session):
                    over.append((run, session))
            for run, session in over[KEPT:]:
                try:
                    if self._may_archive(run, session.id):
                        actor = f"trigger {self.store.get(trigger_id).name}"
                        self.archive(session.id, partial(self._may_archive, run, session.id), actor)
                except Exception as exc:  # noqa: BLE001 - it stays, until after the next run
                    logger.info("session %s of an earlier run stays: %s", session.id, exc)

    def _may_archive(self, run: TriggerRun, session_id: str) -> bool:
        """Everything that keeps it, as it is now: asked as it is chosen, and again in the moment it is archived."""
        session = self.find(session_id)
        if session is None or _in_use(session) or self.has_timer(session_id) or self.busy(session_id):
            return False
        return not self._theirs(run, session) and self.box(session_id) not in (BoxState.TAKEN, BoxState.SHELL)

    def _theirs(self, run: TriggerRun, session: Session) -> bool:
        """Whether the owner wrote there, also while its start was under way: both times are its own machine's. In
        doubt they did."""
        if session.owner_wrote_at is None:
            return run.ended_at is None or session.updated_at > run.ended_at
        return session.owner_wrote_at > session.created_at

    def ended(self, run: TriggerRun) -> None:
        """A run is over: one of its trigger's sessions may be one too many."""
        if run.session_id is not None and any(r.id == run.id for r in self.runs.made(run.trigger_id)):
            self.aside(partial(self.tidy, run.trigger_id))


def skipped_text(name: str, sessions: str) -> str:
    return f"{name}: no new run, {AT_ONCE} sessions it started are at work or wait for you: {sessions}"
