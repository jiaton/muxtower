"""How a timer's run ends, and what is told of it.

A run that goes is followed in the very pass that looks for finished turns (`sessions/turns.py`), so that one turn is
told once: while a run goes in a session, its finished turn is the run's to tell, as long as the run may still claim
it: where its message is gone from the conversation, turns are told as any. Turns of a few seconds count too.

The result is its own turn's: by its message in the conversation, and what came after it. It never goes for ever, for
it keeps the session's other timers waiting: once its session is idle, a turn that cannot be told from that (the
conversation cleared, the agent stopped or started again) ends as not known after a minute.

What is told: failures and questions push by themselves, as the session's state. Nothing new: no push, no unread mark.
A plain finish is unread, and pushes at once if the agent says `nothing_new` at times, else once an hour at most, the
rest in one push when the hour is over."""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from muxtower.errors import Conflict, NotFound
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.failures import failure_said
from muxtower.sessions.models import ConversationItem, ConversationItemKind, Session, StateSource
from muxtower.sessions.turns import SETTLE_SECONDS
from muxtower.teams.tasks import MISSING_SECONDS, excerpt
from muxtower.triggers.last_metre import LOOK_AGAIN, LOOKED_FOR
from muxtower.triggers.messages import first_line
from muxtower.triggers.models import Trigger
from muxtower.triggers.plan_store import PlanRow
from muxtower.triggers.plans import EndReason, Once, PausedBy, RunReason, RunResult, RunState, Tell, TriggerRun
from muxtower.triggers.run_store import Clear
from muxtower.triggers.service import TriggerService

logger = logging.getLogger("muxtower.triggers")

ITEMS = 500  # of the conversation's end, read once its session is idle
HOUR = timedelta(hours=1)  # between two pushes of plain finishes of one timer
LAST = 3  # runs that tell whether its agent says `nothing_new`
PASS_ON = 30.0  # seconds its session's own machine, a moment behind, is told that nothing is unread
UNDER_WAY = (RunState.TYPING, RunState.GOING)


@dataclass
class _Track:
    worked: bool = False
    idle_since: float | None = None
    gone_since: float | None = None
    looked: float | None = None
    claims: bool = True  # False: its message is not in the conversation, as last looked
    swallowed: bool = False  # a finished turn was left to it to tell


@dataclass(frozen=True)
class _Turn:
    """What the conversation says of a run's turn."""

    there: bool  # its message is, or so much came after it that it is out of sight
    answered: bool  # the agent wrote or did something after it
    others: bool  # another message came after it (or stands there without it): what it does now may be that one's


def _turn(items: list[ConversationItem], run: TriggerRun) -> _Turn:
    line = first_line(run.name, run.number or 0)
    prompts = [n for n, i in enumerate(items) if i.kind is ConversationItemKind.PROMPT]
    own = next((n for n in reversed(prompts) if (items[n].text or "").lstrip().startswith(line)), None)
    if own is None and len(items) < ITEMS:
        return _Turn(False, False, bool(prompts))
    after = items if own is None else items[own + 1 :]
    others = [n for n, i in enumerate(after) if i.kind is ConversationItemKind.PROMPT]
    return _Turn(True, bool(after[: others[0]] if others else after), bool(others))


class Results:
    def __init__(
        self, service: TriggerService, find: Callable[[str], Session | None],
        items: Callable[[str], list[ConversationItem]], end: Callable[..., bool],
    ) -> None:  # fmt: skip
        self.service, self.store = service, service.store
        self.runs, self.plans = service.store.runs, service.store.plans
        self.find, self.items, self.end = find, items, end
        # Set by the app:
        self.continuing: Callable[[str], bool] = lambda _sid: False
        self.finished: Callable[[str], object] = lambda _sid: None  # its turn's unread mark
        self.quiet: Callable[[str, datetime], object] = lambda _sid, _at: None  # none for this one
        self.pass_on_read: Callable[[str], object] = lambda _sid: None
        self.announce: Callable[[str], object] = lambda _sid: None  # the push of a finished turn
        self.announce_run: Callable[[str], object] = lambda _sid: None  # a run's own: also the concierge's pushes
        self.push_held: Callable[[str, str], object] = lambda _sid, _text: None
        self.seen_at: Callable[[str], datetime | None] = lambda _sid: None  # when the owner last opened it
        self._tracks: dict[int, _Track] = {}
        self._taken: set[str] = set()
        self._pushing: set[int] = set()  # finishes being pushed now, by whom it was decided
        self._lock = threading.Lock()
        self._passing: dict[str, float] = {}  # told that nothing is unread, until
        self._quieting: dict[str, int] = {}  # by session: its run that goes and said it has nothing new
        self._clearing: dict[str, int] = {}  # by session: the run it takes in its handover for (`fresh_runs.py`)

    # --- followed ------------------------------------------------------------------------------------

    def observe(self, sessions: list[Session], now: float) -> None:
        """Blocking. One pass over the runs that go. `now`: monotonic."""
        self._taken, self._clearing = set(), {}
        if not self.service.keeps_timers():
            self._quieting.clear()
            return
        under_way = [r for r in self.runs.open() if r.state in UNDER_WAY and r.session_id]
        self._taken = {r.session_id for r in under_way if r.session_id}
        clears = self.runs.clears()
        listed = {s.id: s for s in sessions} if under_way or self._passing or clears else {}
        silent = {run_id for run_id, c in clears.items() if self._silent(run_id, *c, listed.get(c[0]))}
        for run in under_way:
            if run.state is RunState.GOING:
                try:
                    self._follow(run, listed.get(run.session_id or "") or self.find(run.session_id or ""), now)
                except Exception:
                    logger.exception("run %s: cannot tell how it goes", run.id)
        for over in self._tracks.keys() - {r.id for r in under_way}:
            del self._tracks[over]
        going = {r.id for r in under_way}
        for run_id in set(self._quieting.values()) - going - silent:  # dropped, or its trigger deleted
            self._no_longer_quieting(run_id)
        for session_id, until in list(self._passing.items()):
            session = listed.get(session_id)
            if now >= until or session is None or session.unread:
                del self._passing[session_id]
            else:
                self.pass_on_read(session_id)

    def _silent(self, run_id: int, session_id: str, word: Clear, since: datetime, session: Session | None) -> bool:
        """Its session takes in its handover for a run, or did: no news, unless the owner wrote there since."""
        wrote = session.owner_wrote_at if session else None
        if wrote is not None and wrote > since:
            return False
        if word is not Clear.CLEARED:
            self._clearing[session_id] = run_id
        if not self.runs.was_unread(run_id):
            self._quieting.setdefault(session_id, run_id)
        return True

    def quieting(self, session_id: str) -> bool:
        """Whether its source's own unread flag is not shown now: a run goes there that has nothing new, in a session
        that was read. A node finds that turn finished a moment before the run ends here. Asked for each session
        listed, so from memory: after a restart in that moment the flag may show until the run ends."""
        return session_id in self._quieting

    def _no_longer_quieting(self, run_id: int) -> None:
        for session_id, quieting in list(self._quieting.items()):
            if quieting == run_id:
                self._quieting.pop(session_id, None)
                self.store.touched()  # clients read the list again

    def takes(self, session_id: str) -> bool:
        """Asked of each turn that finished there in this pass: whether it is a run's, told here. What the run then
        cannot claim keeps its unread mark. So is the one turn in which its session took in the handover."""
        if (run_id := self._clearing.pop(session_id, None)) is not None:
            return self.runs.set(run_id, [RunState.WAITING], fresh=Clear.CLEARED)
        if session_id not in self._taken:
            return False
        for run in self.runs.open():
            if run.session_id == session_id and run.id in self._tracks:
                self._tracks[run.id].swallowed = True
        return True

    def _follow(self, run: TriggerRun, session: Session | None, now: float) -> None:
        track = self._tracks.setdefault(run.id, _Track())
        if session is None or (session.archived_at is not None and not self.continuing(session.id)):
            track.gone_since = now if track.gone_since is None else track.gone_since
            if session is not None or now - track.gone_since >= MISSING_SECONDS:
                self._over(run, session, RunResult.NOT_KNOWN)
            return
        track.gone_since = None
        if session.state == AgentState.BUSY and not session.offline:
            if track.idle_since is not None and (turn := self._read(run, session)) is not None and turn.others:
                # It was idle, and works on another message: its own turn is over. That one's end is told as any.
                if turn.there or track.worked:
                    self._over(run, session, RunResult.FINISHED if turn.there else RunResult.NOT_KNOWN, tell=False)
                    return
            track.worked, track.idle_since, track.looked, track.claims = True, None, None, True
            return
        quiet = session.state in (AgentState.IDLE, AgentState.ERROR) and session.fresh_start is None
        if session.offline or session.archived_at is not None or not quiet:
            track.worked = track.worked or session.on_prompt
            track.idle_since = track.looked = None
            return
        track.idle_since = now if track.idle_since is None else track.idle_since
        if not track.claims:
            self._taken.discard(session.id)
        idle = now - track.idle_since
        if idle < SETTLE_SECONDS or (track.looked is not None and now - track.looked < LOOK_AGAIN):
            return
        track.looked = now
        turn = self._read(run, session)
        # Cleared, and written to: what it did since is another message's. Where nobody saw it work, its own may only
        # not be there yet.
        replaced = turn is not None and not turn.there and turn.others
        track.claims = turn is None or turn.there or (self.runs.said(run.id) is not None and not replaced)
        if not track.claims:
            self._taken.discard(session.id)
        if session.state == AgentState.ERROR:
            done = self._failed(run, session, turn)
        else:
            done = self._finished(run, session, turn, track.worked)
        if not done and (idle >= LOOKED_FOR or (replaced and track.worked)):
            self._over(run, session, RunResult.NOT_KNOWN)

    def _read(self, run: TriggerRun, session: Session) -> _Turn | None:
        """None: its conversation cannot be read."""
        try:
            return _turn(self.items(session.id), run)
        except Exception as exc:  # noqa: BLE001 - none to read, or not now
            logger.info("run %s: %s's conversation cannot be read (%s)", run.id, session.id, type(exc).__name__)
            return None

    def _finished(self, run: TriggerRun, session: Session, turn: _Turn | None, worked: bool) -> bool:
        if self.runs.said(run.id) is None:
            # The owner stopped it, or it ended without a word: how is not known.
            if session.state_source == StateSource.STALE_HOOK or session.unanswered is not None:
                return False
            if not (worked if turn is None else turn.there and (worked or turn.answered)):
                return False
        there = turn is None or turn.there or not turn.others
        self._over(run, session, RunResult.FINISHED, others=turn is not None and turn.others, tell=there,
                   seen=turn is not None)  # fmt: skip
        return True

    def _failed(self, run: TriggerRun, session: Session, turn: _Turn | None) -> bool:
        """Its last turn failed: this run's? By the message whose turn it was, where its machine says that."""
        error = session.pending.error if session.pending else None
        delivered, prompt, before = self.runs.delivered(run.id)
        if error is not None:
            old = error.since == before if delivered else run.handed_at is not None and error.since < run.handed_at
            if old:  # the one before it, which it was sent after
                return False
        if (error is None or error.prompt is None or error.prompt != prompt) and turn is not None:
            if not turn.there:
                return False
            if turn.others:  # another message's turn, after its own
                if error is None or error.prompt is None or prompt is None:
                    return False
                self._over(run, session, RunResult.FINISHED, others=True)
                return True
        limited = error is not None and error.kind == ErrorKind.USAGE_LIMIT
        said = excerpt(session.pending.detail) if session.pending and session.pending.detail else ""
        self._over(run, session, RunResult.FAILED, reason=RunReason.LIMIT if limited else None,
                   detail=failure_said(session) + (f": {said}" if said else ""))  # fmt: skip
        return True

    def left_behind(self, run: TriggerRun) -> None:
        """Its session is over, and the one in its place does not hold its message: its agent's own word, else not
        known."""
        said = self.runs.said(run.id) is not None
        self._over(run, None, RunResult.FINISHED if said else RunResult.NOT_KNOWN, tell=False)

    # --- told ----------------------------------------------------------------------------------------

    def _over(
        self, run: TriggerRun, session: Session | None, result: RunResult, *, others: bool = False, tell: bool = True,
        reason: RunReason | None = None, detail: str | None = None, seen: bool = True,
    ) -> None:  # fmt: skip
        """`others`: another message came into its turn, so its end is told as any turn's. `seen`: whether that could be
        looked at."""
        word, plan, now = self.runs.said(run.id), self.plans.get(run.trigger_id), self.service.now()
        trigger = self.store.get(run.trigger_id)
        if result is RunResult.FINISHED and word == RunResult.NOTHING_NEW:
            result = RunResult.NOTHING_NEW
        plain = result is RunResult.FINISHED and tell and not others
        pushes = plain and plan is not None and plan.tell is Tell.ALWAYS
        last_word = plan is not None and plan.ended is not None and plan.ended.why is EndReason.DONE
        at_once = plan is not None and (last_word or isinstance(plan.when, Once) or self._free(run, now))
        # Held until it is pushed, in the transaction that ends it: a stop in between loses none. Whose push it is, is
        # decided before that, for a round of the loop may look for held ones the moment it is written.
        with self._lock:
            if pushes and at_once:
                self._pushing.add(run.id)
        try:
            if self.end(run, result, reason=reason, detail=detail, was=[RunState.GOING], held_push=int(pushes),
                        others=(others or not tell) if seen else None):  # fmt: skip
                self._told(run, session, result, trigger, plan, now, others, tell, pushes and at_once)
        finally:
            with self._lock:
                self._pushing.discard(run.id)
            self._no_longer_quieting(run.id)  # last: what is told of it has set the session's marks by now

    def _told(
        self, run: TriggerRun, session: Session | None, result: RunResult, trigger: Trigger, plan: PlanRow | None,
        now: datetime, others: bool, tell: bool, push: bool,
    ) -> None:  # fmt: skip
        """Once it has ended."""
        track = self._tracks.get(run.id) or _Track()
        if result is RunResult.NOT_KNOWN:
            if track.swallowed and session is not None:  # a turn finished there, whosever it was
                self.finished(session.id)
            if plan is not None and isinstance(plan.when, Once):
                self.service.push_once(
                    trigger, "not known", f"{trigger.name}: it cannot be told how its run ended. Look there"
                )
            return
        if session is None or result is RunResult.FAILED or not tell:
            return
        if result is RunResult.NOTHING_NEW and not others:
            if not self._was_unread(run):
                self.quiet(session.id, now)
                self._passing[session.id] = (track.looked or 0.0) + PASS_ON
            return
        self.finished(session.id)
        if others:
            self.announce(session.id)
        elif push:
            self.announce_run(session.id)
        if push:
            self._pushed(run.trigger_id, [run.id], now)

    def _pushed(self, trigger_id: str, run_ids: list[int], now: datetime) -> None:
        """The hour starts with it, but not for finishes still held back: theirs goes on, or they would wait for ever
        behind an agent whose others push at once."""
        with self.store.db.transaction():
            self.runs.pushed(run_ids)
            if trigger_id not in self.runs.held_pushes():
                self.plans.pushed(trigger_id, now)

    def _was_unread(self, run: TriggerRun) -> bool:
        """Before this run, and not opened since: it stays so."""
        seen = self.seen_at(run.session_id or "")
        return self.runs.was_unread(run.id) and not (seen and run.handed_at and seen > run.handed_at)

    def _free(self, run: TriggerRun, now: datetime) -> bool:
        """Whether a plain finish pushes at once: its agent says `nothing_new` at times, or no push for an hour."""
        if any(r.result is RunResult.NOTHING_NEW for r in self.runs.ended(run.trigger_id, LAST)):
            return True
        last = self.plans.pushed_at(run.trigger_id)
        return last is None or now - last >= HOUR

    def never_says(self, trigger: Trigger) -> bool:
        """Three plain finishes in a row: its next message says what comes of that."""
        last = self.runs.ended(trigger.id, LAST)
        return len(last) == LAST and all(r.result is RunResult.FINISHED for r in last)

    def push_due(self, now: datetime) -> datetime | None:
        """Pushes what was held back, once its timer's hour is over. When the next one is."""
        times = []
        for trigger_id, rows in self.runs.held_pushes().items():
            with self._lock:
                held = [r for r in rows if r.id not in self._pushing and self.runs.holds_push(r.id)]
            if not held:
                continue
            plan, last = self.plans.get(trigger_id), self.plans.pushed_at(trigger_id)
            if last is not None and now - last < HOUR:
                times.append(last + HOUR)
                continue
            seen = {r.session_id: self.seen_at(r.session_id or "") for r in held}  # each may have a session of its own
            fresh = [r for r in held if r.ended_at and ((at := seen[r.session_id]) is None or r.ended_at > at)]
            if fresh and plan is not None and plan.tell is Tell.ALWAYS:
                at = (fresh[-1].ended_at or now).astimezone(ZoneInfo(plan.zone))
                runs = "1 run finished," if len(fresh) == 1 else f"{len(fresh)} runs finished, last"
                self.push_held(fresh[-1].session_id or "", f"{self.store.get(trigger_id).name}: {runs} {at:%H:%M}")
                self._pushed(trigger_id, [r.id for r in held], now)
            self.runs.pushed([r.id for r in held])  # those the owner has seen, or wants no push of
        return min(times, default=None)

    # --- what its agent says -------------------------------------------------------------------------

    def nothing_new(self, session_id: str, name: str) -> TriggerRun:
        """Of the run that goes in this session: it ends without a push or an unread mark."""
        with self.store.db.transaction():
            run = self._its_run(session_id, name)
            self.runs.set(run.id, UNDER_WAY, said=RunResult.NOTHING_NEW)
        if not self._was_unread(run):
            self._quieting[session_id] = run.id
        return run

    def done(self, session_id: str, name: str) -> Literal["ended", "paused", "goes_on"]:
        """What it was for is reached. What becomes of the timer: an agent's own ends, the owner's only where that is
        its end. One the owner paused meanwhile stays paused: an ended one could be made anew."""
        with self.store.db.transaction():
            run = self._its_run(session_id, name)
            if self.runs.said(run.id) is None:
                self.runs.set(run.id, UNDER_WAY, said=EndReason.DONE)
            plan = self.plans.get(run.trigger_id)
            ends = plan is not None and plan.when is not None and (plan.whose == "agent" or plan.ends.when_done)
            paused = plan is not None and plan.paused_by is PausedBy.OWNER
            if ends and not paused:
                self.plans.end(run.trigger_id, self.service.now(), EndReason.DONE)
        self.store.touched()
        return "goes_on" if not ends else "paused" if paused else "ended"

    def _its_run(self, session_id: str, name: str) -> TriggerRun:
        """By the name its message says, or the one its timer has by now."""
        try:
            trigger_id = self.store.by_name(name).id
        except NotFound:
            trigger_id = ""
        runs = [r for r in self.runs.open() if r.name == name or r.trigger_id == trigger_id]
        for run in runs:
            if run.state in UNDER_WAY and run.session_id == session_id:
                return run
        if any(r.state in UNDER_WAY for r in runs):
            raise Conflict(f"the run of {name} that goes now went to another session: only that one can say so")
        last = self.runs.last(trigger_id)
        if last is not None and last.session_id == session_id:
            raise Conflict(f"Run {last.number} of {name} is over already: say so before you end your turn")
        raise Conflict(f"no run of {name} goes in this session")
