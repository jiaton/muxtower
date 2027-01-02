"""Finds what sessions do for the triggers that go by it: a turn finished, the owner needed, a turn failed, or a session
that a trigger names ended. It is kept (`event_store.py`), and a run tells of it (`engine.py`). On the hub alone.

Each session is looked at once for all triggers, with the eye `watch_session` has (`sessions/finished.py`). What was
seen of it and the events that come of it are written in one transaction, so that a stop in between neither loses nor
doubles one. A trigger hears only of what was done after it began: whether the last look at a session with nothing left
to tell came after that, by the hub's own clock, as a session's may be off."""

import copy
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from muxtower.concierge.events import Event, tell, what_happened
from muxtower.errors import Conflict, NotFound
from muxtower.nodes.source import SEPARATOR
from muxtower.runtimes.models import AgentState
from muxtower.sessions.finished import Mark, News, Turns
from muxtower.sessions.models import Session
from muxtower.teams.service import Member
from muxtower.teams.tasks import TaskService
from muxtower.triggers.causes import Cause
from muxtower.triggers.event_store import Seen, dump
from muxtower.triggers.messages import first_line
from muxtower.triggers.models import DeliverAction, StartAction, Trigger
from muxtower.triggers.plan_store import OURS, PlanRow, stamp
from muxtower.triggers.session_events import SessionEvent, SessionEvents
from muxtower.triggers.store import TriggerStore

logger = logging.getLogger("muxtower.triggers")

SEEN_LATE = timedelta(minutes=2)  # a run that ended so long before the last look may be whose finish is found now
LOG_LAGS = timedelta(minutes=1)  # after such a run's end a reply that its log does not have is told, whosever it is
STANDS = timedelta(seconds=30)  # a session needs the owner that long before it is told: they may be answering it
ENDED = "ended"


@dataclass(frozen=True)
class Watching:
    trigger: Trigger
    plan: PlanRow
    events: SessionEvents
    sessions: frozenset[str]  # without the one it goes to
    own: frozenset[str] = frozenset()

    def hears(self, what: str, seen: datetime) -> bool:
        wanted = bool(self.events.sessions) if what == ENDED else what in self.events.on
        return wanted and self.plan.start <= seen


def hears_at_all(trigger: Trigger, plan: PlanRow | None) -> bool:
    """Whether what happens now is kept for it."""
    if plan is None or plan.ended is not None or not isinstance(plan.when, SessionEvents):
        return False
    on = trigger.enabled or plan.paused_by in OURS
    return on and trigger.approval.state in ("approved", "not_needed")


class Finder:
    def __init__(self, store: TriggerStore, tasks: TaskService, turns: Turns, now: Callable[[], datetime]) -> None:
        self.store, self.events, self.runs, self.db = store, store.runs.events, store.runs, store.db
        self.tasks, self.directory, self.turns, self.now = tasks, tasks.directory, turns, now
        # Set by the app: each computer, with whether its link is up and its list came; whether another session takes
        # the place of one that is archived or gone.
        self.here: Callable[[], Mapping[str, bool]] = dict
        self.goes_on: Callable[[str], bool] = lambda _sid: False
        self.cause: Callable[[str], Cause | None] = lambda _sid: None  # what its turn came from (`causes.py`)
        self.waits = False  # for something that no change may tell of
        self.hears = True  # whether any trigger goes by what sessions do, as last looked
        self._seen: dict[str, Seen] | None = None
        self._kept: dict[str, tuple[str, datetime]] = {}  # of those, as they are written down
        self._needed: dict[str, datetime] = {}  # since when a session was seen to need the owner, not told yet

    # --- whom each trigger means ---------------------------------------------------------------------

    def own(self, trigger: Trigger, everyone: list[Member] | None = None) -> set[str]:
        """The sessions whose doing is its own: the one it goes to now, those it started."""
        if isinstance(trigger.action, StartAction):
            return {r.session_id for r in self.runs.made(trigger.id) if r.session_id}
        if not isinstance(trigger.action, DeliverAction):
            return set()
        try:
            return {trigger.action.to, self.tasks.receiver(trigger.action.to, None, everyone).session.id}
        except (NotFound, Conflict):
            return {trigger.action.to}

    def _watching(self, sessions: list[Session], plans: Mapping[str, PlanRow]) -> list[Watching]:
        if not any(isinstance(p.when, SessionEvents) and p.ended is None for p in plans.values()):
            return []
        on = [(t, p) for t in self.store.all() if hears_at_all(t, p := plans.get(t.id)) and p is not None]
        everyone = self.tasks.teams.members(sessions) if on else []
        found = []
        for trigger, plan in on:
            assert isinstance(plan.when, SessionEvents)
            means = set(plan.when.sessions) or self.of_project(plan.when.project or "", everyone)
            own = self.own(trigger, everyone)
            found.append(Watching(trigger, plan, plan.when, frozenset(means - own), frozenset(own)))
        return found

    def of_project(self, project: str, everyone: list[Member]) -> set[str]:
        wanted = " ".join(project.split()).lower()
        return {
            m.session.id
            for m in everyone
            if m.project.lower() == wanted
            and not m.session.hidden
            and m.session.id != self.directory.concierge_id
            and m.session.archived_at is None
        }

    def gone(self, session_id: str, session: Session | None, here: Mapping[str, bool]) -> bool:
        """Only where that is certain. Missing from the lists says so only of a computer that is there, or that was
        taken off; a session on Remote Control alone can be missing for a while."""
        if session is not None:
            return session.archived_at is not None and not self.goes_on(session_id)
        node, _, its_own = session_id.partition(SEPARATOR)
        if not its_own or not here.get(node, True):
            return False
        return not self.goes_on(session_id) and self.directory.find(session_id) is None

    # --- a look --------------------------------------------------------------------------------------

    def look(self, sessions: list[Session], now: datetime) -> bool:
        """Blocking. `sessions`: all of them, as listed from `now` on: a trigger made since is not told what they had
        done before it. Whether anything came of it that a run may tell, or that ends a trigger."""
        self.waits = False
        plans = self.store.plans.all()
        watching = self._watching(sessions, plans)
        self.hears = bool(watching)
        came = False
        for w in watching:  # the owner may have been at it, which takes a slowing off
            came |= self.store.nets.wrote(w.trigger.id, w.sessions | w.own)
        if self._seen is None:
            self._seen = self.events.seen()
            self._kept = {sid: (dump(s.mark) if s.mark else "", s.at) for sid, s in self._seen.items()}
        while self.events.carried:
            old, new = self.events.carried.pop(0)
            if (seen := self._seen.pop(old, None)) is not None:
                self._seen.setdefault(new, seen)
            self._kept.pop(old, None)
        listed = {s.id: s for s in sessions}
        self._name(plans, listed)
        wanted = {sid for w in watching for sid in w.sessions}
        if unwatched := self._seen.keys() - wanted:
            self.events.unsee(unwatched)
            for sid in unwatched:
                del self._seen[sid]
                self._kept.pop(sid, None)
        self._needed = {sid: at for sid, at in self._needed.items() if sid in wanted}
        if not wanted:
            return came
        here, runs_in = self.here(), self.runs.going_in()
        for session_id in sorted(wanted):
            concerned = [w for w in watching if session_id in w.sessions]
            try:
                session = listed.get(session_id)
                if self.gone(session_id, session, here):
                    came |= self._ended(session_id, session, concerned, now)
                elif session is None or session.offline or session.archived_at is not None:
                    continue
                elif session.state is not AgentState.UNKNOWN:
                    came |= self._look_at(session, concerned, now, session_id in runs_in)
            except Exception:  # one session's trouble never hides the others
                logger.exception("could not look at session %s for triggers", session_id)
                self.waits = True
        return came

    def _name(self, plans: Mapping[str, PlanRow], listed: dict[str, Session]) -> None:
        """What those it names are called, for the time after them: also of a trigger that is paused or not approved."""
        for trigger_id, plan in plans.items():
            if not isinstance(plan.when, SessionEvents) or not plan.when.sessions or plan.ended is not None:
                continue
            known = self.events.names(trigger_id)
            names = {sid: listed[sid].name if sid in listed else known.get(sid, sid) for sid in plan.when.sessions}
            if names != known:
                self.events.call(trigger_id, names)

    def _look_at(self, session: Session, concerned: list[Watching], now: datetime, run_goes: bool) -> bool:
        assert self._seen is not None
        seen = self._seen.get(session.id)
        if seen is None or seen.mark is None or all(w.plan.start > seen.at for w in concerned):
            # Nobody listened when it was last looked at: from here on.
            self._keep(session.id, Seen(self.turns.baseline(session), now), concerned)
            return False
        needs_owner = session.needs_attention and session.state is not AgentState.ERROR
        if needs_owner and seen.mark.state != session.state.value:
            since = self._needed.setdefault(session.id, now)
            if now - since < STANDS:
                self.waits = True
                return False
        else:
            self._needed.pop(session.id, None)
        mark = copy.deepcopy(seen.mark)
        news = self.turns.news(session, mark)
        if news is None:
            self.waits = self.waits or mark.held
            self._keep(session.id, Seen(mark, seen.at if mark.held else now), concerned)
            return False
        if news.kind != SessionEvent.NEEDS_OWNER and run_goes:  # its end comes first: it says what the turn was
            self.waits = True
            return False
        told = self._to_tell(session, seen, news, now)
        if told is None:
            self.waits = True
            return False
        if not told:
            self._keep(session.id, Seen(mark, now), concerned)
            return False
        event = Event(0, now, session.id, session.name, None, news.kind)
        line = what_happened(tell(event, session, told[0]))
        at = self._at(session, mark, news, now)
        self._needed.pop(session.id, None)
        return self._keep(session.id, Seen(mark, now), concerned, (news.kind, at, session.name, line), seen.at)

    def _to_tell(self, session: Session, seen: Seen, news: News, now: datetime) -> list[News] | None:
        """The news as it is told; none, where it is no news to a trigger. None: that cannot be said yet."""
        if news.kind == SessionEvent.FAILED:
            goes_on = session.continues is not None and session.continues.state in ("waits", "typing")
            return [] if goes_on else [news]
        if news.kind != SessionEvent.FINISHED or not (quiet := self.runs.quiet_since(session.id, seen.at - SEEN_LATE)):
            return [news]
        # A run there had nothing new: its own turn is none, any other that finished meanwhile is.
        assert seen.mark is not None
        heads = [first_line(r.name, r.number or 0) for r in quiet]
        sure, said = self.turns.not_of(session, seen.mark.told, news.said or "", heads)
        if not sure:
            ended = quiet[-1].ended_at
            waits = ended is not None and timedelta(0) <= now - ended < LOG_LAGS  # less: the clock was put back
            return None if waits else [news]  # once too often, never lost
        return [News(news.kind, news.after, news.latest, said)] if said is not None else []

    def _at(self, session: Session, mark: Mark, news: News, now: datetime) -> str:
        """The turn's own time where it has one: a turn seen twice is one event."""
        if news.kind == SessionEvent.NEEDS_OWNER:
            return stamp(self._needed.get(session.id, now))
        if news.kind == SessionEvent.FAILED:
            error = session.pending.error if session.pending else None
            return stamp(error.since if error is not None and error.since is not None else now)
        return stamp(datetime.fromtimestamp(mark.told.at, UTC) if mark.told.at is not None else now)

    def _ended(self, session_id: str, session: Session | None, concerned: list[Watching], now: datetime) -> bool:
        assert self._seen is not None
        seen = self._seen.get(session_id)
        if seen is not None and seen.mark is None:
            return False
        names = {sid: name for w in concerned for sid, name in self.events.names(w.trigger.id).items()}
        name = session.name if session is not None else names.get(session_id, session_id)
        line = what_happened(Event(0, now, session_id, name, None, ENDED))
        before = seen.at if seen is not None else None
        self._keep(session_id, Seen(None, now), concerned, (ENDED, stamp(now), name, line), before)
        return True  # also where nobody is told: a trigger may have ended with it

    def _keep(
        self, session_id: str, seen: Seen, concerned: list[Watching],
        event: tuple[str, str, str, str] | None = None, before: datetime | None = None,
    ) -> bool:  # fmt: skip
        """Written down, with the event (what, when, the session's name, its line) for each trigger that began `before`
        the last look and still stands as it was read."""
        assert self._seen is not None
        as_text = dump(seen.mark) if seen.mark is not None else ""
        kept = self._kept.get(session_id)
        # Most looks find nothing: what is kept is then as good, unless a trigger began since.
        if (
            event is None
            and kept is not None
            and kept[0] == as_text
            and all(w.plan.start <= kept[1] for w in concerned)
        ):
            self._seen[session_id] = seen
            return False
        came = False
        cause = self.cause(session_id) if event is not None and event[0] != ENDED else None  # its end is no turn
        chain = cause.chain if cause is not None else []
        with self.db.transaction():
            if event is not None and before is not None:
                what, at, name, line = event
                for w in concerned:
                    if not (w.hears(what, before) and self._as_read(w)):
                        continue
                    came_round = w.trigger.id in chain
                    if came_round and cause is not None and cause.direct:  # straight of its own run
                        self.runs.stopped(w.trigger.id, w.trigger.name, datetime.fromisoformat(at), seen.at)
                        came = True
                        continue
                    came |= self.events.add(w.trigger.id, session_id, what, at, name, line, chain, came_round)
            self.events.see(session_id, seen)
        self._seen[session_id], self._kept[session_id] = seen, (as_text, seen.at)
        return came

    def _as_read(self, w: Watching) -> bool:
        plan = self.store.plans.get(w.trigger.id)
        if plan is None or (plan.start, plan.when) != (w.plan.start, w.plan.when):
            return False
        return hears_at_all(self.store.get(w.trigger.id), plan)
