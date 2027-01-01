"""Sessions the owner asked to resume after a usage limit: what stands of that, by the hub's clock, and what the app is
told of it (`Session.continues`, by muxtower). One row a session, for one failure. The computer types the line
(`limit_resume.py`); the hub keeps what came of it, as a computer that stops in the middle cannot say.

Where a row stands it decides what is shown; else the agent's own word does (`limits_over.py`); else a resume is
offered, where the limit has a time and the session's computer can do it."""

import logging
import threading
from collections.abc import Callable, Container, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from muxtower.errors import Conflict, ConflictCode
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.runtimes.running import may_ask
from muxtower.sessions.failures import TOLD_AGAIN
from muxtower.sessions.limits_over import GRACE
from muxtower.sessions.models import Continues, ResumeTap, ResumeWhy, Session, TurnError
from muxtower.sessions.resumes_store import Resume, ResumesStore, ResumeState
from muxtower.sessions.resumes_told import BLOCKED_FOR, Telling
from muxtower.teams.releases import AFTER_RESET

logger = logging.getLogger("muxtower.sessions")

LATE = timedelta(hours=12)  # after its time: nothing is typed any more, the owner decides


@dataclass(frozen=True)
class _Blocked:
    tapped_at: datetime  # of its row
    why: ResumeWhy
    since: datetime  # something was in its way at every look from then on


@dataclass
class _Aside:
    """A row that made way for a message of the owner's while that is on its way in."""

    row: Resume
    passing: int = 1  # messages on their way
    went: bool = False  # one of them went in, or may have; or it was cancelled: it does not come back


def _changed() -> Conflict:
    return Conflict("this usage limit is not as it was shown", code=ConflictCode.LIMIT_CHANGED)


def _limit(session: Session) -> TurnError | None:
    """The usage limit its last turn failed on, while that stands."""
    error = session.pending.error if session.pending and session.state == AgentState.ERROR else None
    return error if error is not None and error.kind == ErrorKind.USAGE_LIMIT else None


def _agent_waits(error: TurnError, now: datetime) -> bool:
    """Its own goes first, as long after its time as it is given (`limits_over.py`)."""
    return error.wait == "waits" and (error.wait_until is None or now < error.wait_until + GRACE)


class Resumes:
    def __init__(
        self,
        store: ResumesStore,
        clock: Callable[[], datetime],
        limited: Callable[[Session], datetime | None],
        joined: Callable[[], bool],
    ) -> None:
        """`limited`: until when its account's plan refuses requests, where the hub knows that. `joined`: this daemon is
        a node of a hub, which does all this for it."""
        self.store, self.clock, self.limited, self.joined = store, clock, limited, joined
        self._lock = threading.Lock()
        self._rows = {row.session_id: row for row in store.all()}
        self._aside: dict[str, _Aside] = {}
        self._count = 0  # of the rows set or put back, in order
        self._set: dict[str, int] = {}  # by session: its number in that order
        # What its box or its screen shows that keeps a row out, as the last look found it. Never kept: found anew.
        self._blocked: dict[str, _Blocked] = {}
        # Of a line typed and not sent: the tap its row is of, where its box was empty again at the last look.
        self._clear: dict[str, datetime] = {}
        # The taps on "now" under a card that said a helper may still run. After a restart the owner is asked again.
        self._though_running: dict[str, datetime] = {}

    def rows(self) -> list[Resume]:
        with self._lock:
            return list(self._rows.values())

    def put(self, row: Resume) -> None:
        with self._lock:
            self._put(row)

    def _put(self, row: Resume) -> None:
        self.store.write([row], [])
        self._rows[row.session_id] = row
        self._count += 1
        self._set[row.session_id] = self._count

    def count(self) -> int:
        """Taken before a list is made: a row set after that is not judged by the list (`follow`)."""
        with self._lock:
            return self._count

    def _resets(self, session: Session, resets_at: datetime) -> datetime:
        """When its limit is over: what its agent said, or its plan, whichever is later."""
        return max(resets_at, self.limited(session) or resets_at)

    # --- what the app is told --------------------------------------------------------------------------------

    def continues(self, session: Session, agents: Continues | None) -> Continues | None:
        """`Session.continues`, from what its agent's own wait makes of it. Without the lock, as
        `LimitsOver.continues`."""
        said = self._continues(session, agents)
        if said is not None and "now" in said.taps and may_ask(session.background_tasks):
            return said.model_copy(update={"why": "running"})  # said before that tap, which then counts for it
        return said

    def _continues(self, session: Session, agents: Continues | None) -> Continues | None:
        if session.archived_at is not None:
            return None
        row = self._rows.get(session.id)
        stands = self._stands(session, row) if row is not None else None
        if stands is not None and not self.joined():
            return self._of_row(session, stands)
        error, pending = _limit(session), session.pending
        if error is None or pending is None or session.offline or not session.capabilities.resumes_limit:
            return agents
        if self.joined():
            return agents
        if agents is not None:
            tapped = {"taps": ["now"], "failed_since": error.since}
            return agents.model_copy(update=tapped) if agents.state == "over" else agents
        if pending.resets_at is None or error.wait == "looking" or _agent_waits(error, self.clock()):
            return None
        at = self._resets(session, pending.resets_at)
        taps: list[ResumeTap] = ["at" if self.clock() < at else "now"]
        return Continues(state="offered", by="muxtower", at=at, taps=taps, failed_since=error.since)

    def _of_row(self, session: Session, row: Resume) -> Continues | None:
        if session.state != AgentState.ERROR and not session.offline:
            return None  # a dialog is up, which has a card and a push of its own
        able = not session.offline and session.capabilities.resumes_limit
        now, at = self.clock(), row.due_at if row.at_once else row.due_at - AFTER_RESET
        taps: list[ResumeTap] = ["now"] if able else []
        known = self._blocked.get(session.id)
        if row.state == "set" and known is not None and known.tapped_at == row.tapped_at and able:
            said = Continues(state="blocked", by="muxtower", at=at, why=known.why)
            taps = ["now", "cancel"] if known.why == "running" else ["cancel"]
        elif row.state == "not_known":
            said, taps = Continues(state="not_known", by="muxtower", at=at), []
        elif row.state == "unsent":
            # Also offline: that it may have gone on there would be untrue. Nothing is offered before its box is empty.
            clear = able and self._clear.get(session.id) == row.tapped_at
            said = Continues(state="over", by="muxtower", at=at, why=None if clear else "unsent")
            taps = ["now"] if clear else []
        elif row.state == "late":
            said = Continues(state="over", by="muxtower", at=at, unseen=session.offline, why="late")
        elif now >= self._since(row) + GRACE:
            said = Continues(state="over", by="muxtower", at=at, unseen=session.offline)
            if session.offline and row.state == "set":
                taps = ["cancel"]
        elif row.state == "set":
            # Not before its limit's own time: that would hit it again. One sent off at once is on its way.
            said = Continues(state="waits", by="muxtower", at=at)
            taps = [*(taps if now >= at and not row.at_once else []), "cancel"]
        else:
            said, taps = Continues(state="typing", by="muxtower", at=at), []
        return said.model_copy(update={"taps": taps, "failed_since": row.failed_since if taps else None})

    # --- the owner's tap (`resume_routes.py`) ----------------------------------------------------------------

    def ask(self, session: Session, now: bool, failed_since: datetime) -> bool:
        """Set by the card of that failure: at its limit's time, or `now`. Whether that is new. Conflict where that is
        not the card any more."""
        with self._lock:
            said, row = self._tapped(session, failed_since)
            if said is not None and said.state != "over" and row is not None and row.state == "set":
                if not now or (row.at_once and said.why != "running"):
                    return False  # it is so
            if said is None or ("now" if now else "at") not in said.taps or session.pending is None:
                raise _changed()
            at, pending = self.clock(), session.pending
            waited = pending.error.wait_until if pending.error is not None else None
            fresh = Resume(
                session_id=session.id,
                name=session.name,
                computer=session.node,
                failed_since=failed_since,
                resets_at=pending.resets_at or waited or at,
                due_at=at if now else said.at + AFTER_RESET,
                tapped_at=at,
                at_once=now,
            )
            if self._stands(session, fresh) is None:
                raise _changed()
            self._put(fresh)
            if now and said.why == "running":
                self._though_running[session.id] = at
            return True

    def though_running(self, row: Resume) -> bool:
        """Whether the owner was told that a helper may still run there, and tapped "now" for this row all the same."""
        return self._though_running.get(row.session_id) == row.tapped_at

    def cancel(self, session: Session, failed_since: datetime) -> bool:
        """Whether something was set. Also where it made way for a message on its way in: then it does not come back."""
        with self._lock:
            aside = self._aside.get(session.id) if not self.joined() else None
            if aside is not None and aside.row.state == "typing":
                raise _changed()  # its line is on its way, whatever shows
            if aside is not None and session.id not in self._rows:
                as_shown = self._stands(session, aside.row) or aside.row
                if as_shown.failed_since == failed_since and as_shown.state == "set":
                    self.store.write([], [session.id])  # again: as it made way that may have failed (`steps_aside`)
                    new, aside.went = not aside.went, True
                    return new
            said, row = self._tapped(session, failed_since)
            if row is None:
                return False
            if said is None or "cancel" not in said.taps:
                raise _changed()
            self.store.write([], [session.id])
            del self._rows[session.id]
            if aside is not None:
                aside.went = True
            return True

    def _tapped(self, session: Session, failed_since: datetime) -> tuple[Continues | None, Resume | None]:
        """Under the lock: what its card shows, and its row."""
        if self.joined():
            raise Conflict("its hub does this")
        row = self._rows.get(session.id)
        row = self._stands(session, row) if row is not None else None
        error = session.pending.error if session.pending else None
        if failed_since != (row.failed_since if row is not None else error.since if error is not None else None):
            raise _changed()
        agents = session.continues if session.continues is not None and session.continues.by == "agent" else None
        return self.continues(session, agents), row

    # --- when a row goes ------------------------------------------------------------------------------------

    def _stands(self, session: Session, row: Resume) -> Resume | None:
        """The row as its session has it now; None: it goes. A turn began, another failure took its place, its agent
        goes on by itself after all, or the session is not there to be resumed."""
        if session.archived_at is not None or session.interrupted_at is not None or session.fresh_start is not None:
            return None
        if session.state != AgentState.ERROR:
            # A dialog over it is no turn, nor is a screen not read now.
            stays = session.state in APPROVABLE_STATES or session.state == AgentState.UNKNOWN
            return row if stays else None
        error, pending = _limit(session), session.pending
        if error is None or pending is None or _agent_waits(error, self.clock()):
            return None
        if error.since == row.failed_since:
            return row
        # Told again by a second source, of its own time. Once it was typed it is the next failure, however soon.
        again = abs(error.since - row.failed_since) <= TOLD_AGAIN and pending.resets_at == row.resets_at
        return replace(row, failed_since=error.since) if again and row.state == "set" else None

    def follow(
        self,
        sessions: Sequence[Session],
        here: Mapping[str | None, bool],
        kept: Mapping[str | None, Container[str]],
        count: int,
    ) -> None:
        """Every session listed; `here` and `kept` as for `LimitsOver.look`. Rows go, or follow their session. Not one
        set since `count`: the list may be from before its failure, and would show it at work."""
        with self._lock:
            listed = {s.id: s for s in sessions}
            after: dict[str, Resume] = {}
            for sid, row in self._rows.items():
                session = listed.get(sid)
                if self._set.get(sid, 0) > count:
                    after[sid] = row
                elif row.computer not in here:
                    continue  # its computer was taken off this hub
                elif session is None:
                    if not here[row.computer] and not (row.computer in kept and sid not in kept[row.computer]):
                        after[sid] = row  # not gone for certain
                elif (stands := self._stands(session, row)) is not None:
                    after[sid] = self._timed(session, replace(stands, name=session.name))
            changed = [row for sid, row in after.items() if self._rows[sid] != row]
            gone = [sid for sid in self._rows if sid not in after]
            if changed or gone:
                self.store.write(changed, gone)  # not kept: as it was, and the next look does it again
                self._rows = after
                self._set = {sid: number for sid, number in self._set.items() if sid in after}

    def _timed(self, session: Session, row: Resume) -> Resume:
        """Its plan says later than before: it waits for that. Not one the owner sent off at once."""
        if row.state != "set" or row.at_once:
            return row
        return replace(row, due_at=max(row.due_at, self._resets(session, row.resets_at) + AFTER_RESET))

    # --- one try (`resume_rounds.py`) ------------------------------------------------------------------------

    def _same(self, row: Resume) -> Resume | None:
        """Under the lock: the row as it is kept, if it is still that one: of the same tap, in the same state."""
        known = self._rows.get(row.session_id)
        return known if known and (known.tapped_at, known.state) == (row.tapped_at, row.state) else None

    def mark(self, session: Session, row: Resume) -> Resume | None:
        """Right before its line is typed: `typing`, by the session as it is now. None: nothing may be typed."""
        with self._lock:
            known = self._same(row)
            if known is None or known.state != "set" or session.id in self._aside:
                return None  # it went, was tapped anew, or a message of the owner's is on its way in
            if session.state != AgentState.ERROR or session.offline or (now := self._stands(session, known)) is None:
                return None
            now = self._timed(session, now)
            if not now.due_at <= self.clock() < now.due_at + LATE:
                return None
            marked = replace(now, state="typing", typed_at=self.clock())
            self.store.write([marked], [])
            self._rows[session.id] = marked
            self._blocked.pop(session.id, None)
            return marked

    def becomes(self, row: Resume, state: ResumeState) -> bool:
        """What came of it: only of the row as the try left it. One that went meanwhile is never put back by an answer
        that comes late, nor is one tapped anew changed by it."""
        with self._lock:
            typed_at = None if state == "set" else row.typed_at
            aside = self._aside.get(row.session_id)
            if aside and (aside.row.tapped_at, aside.row.state) == (row.tapped_at, row.state):
                aside.row = replace(aside.row, state=state, typed_at=typed_at)
                return False
            if (known := self._same(row)) is None:
                return False
            after = replace(known, state=state, typed_at=typed_at)
            self.store.write([after], [])
            self._rows[row.session_id] = after
            return True

    def drop(self, row: Resume) -> bool:
        with self._lock:
            if self._same(row) is None:
                return False
            self.store.write([], [row.session_id])
            del self._rows[row.session_id]
            return True

    def block(self, row: Resume, why: ResumeWhy | None) -> None:
        """What keeps it out, for the owner to clear away. None: nothing of that kind."""
        with self._lock:
            if why is None or self._same(row) is None:
                self._blocked.pop(row.session_id, None)
                return
            known = self._blocked.get(row.session_id)
            since = known.since if known is not None and known.tapped_at == row.tapped_at else self.clock()
            self._blocked[row.session_id] = _Blocked(row.tapped_at, why, since)

    def clear(self, row: Resume, is_clear: bool) -> None:
        """Of a line typed and not sent: whether its session could be resumed now, its box empty again."""
        with self._lock:
            if is_clear and self._same(row) is not None:
                self._clear[row.session_id] = row.tapped_at
            else:
                self._clear.pop(row.session_id, None)

    # --- a message of the owner's goes first -----------------------------------------------------------------

    def steps_aside(self, session_id: str) -> bool:
        """Before a message of theirs is passed on, which is the going on: the row goes, so its line never follows it.
        `back` has to be called after it where this says True."""
        with self._lock:
            if (aside := self._aside.get(session_id)) is not None:
                aside.passing += 1
                return True
            if (row := self._rows.get(session_id)) is None:
                return False
            try:
                self.store.write([], [session_id])
            except Exception:  # noqa: BLE001 - their message goes in all the same
                logger.exception("a resume that makes way for a message could not be taken out")
            del self._rows[session_id]
            self._aside[session_id] = _Aside(row)
            return True

    def back(self, session_id: str, refused: bool) -> None:
        """`refused`: for certain, so the message did not go in: the row is as it was. Not where another one went, nor
        where the owner tapped anew meanwhile."""
        with self._lock:
            aside = self._aside[session_id]
            aside.passing, aside.went = aside.passing - 1, aside.went or not refused
            if aside.passing:
                return
            del self._aside[session_id]
            if not aside.went and session_id not in self._rows:
                self._put(aside.row)

    # --- what waits for it -----------------------------------------------------------------------------------

    def holds(self, session: Session) -> bool:
        """Whether nothing else may go in by itself (`teams/releases.py`): it goes first, for as long as it is given."""
        row = self._rows.get(session.id)
        if row is None or self.joined() or (row := self._stands(session, row)) is None:
            return False
        return row.state in ("set", "typing", "typed") and self.clock() < self._since(row) + GRACE

    def keeps(self, session_id: str) -> bool:
        """Whether its conversation may not be cleared by a timer: the line is for what stands in it."""
        row = self._rows.get(session_id)
        return row is not None and row.state in ("set", "typing") and not self.joined()

    # --- what is told of it (`resumes_told.py`) --------------------------------------------------------------

    def stands(self, session: Session) -> bool:
        """Whether what it failed on is asked to be resumed."""
        row = self._rows.get(session.id)
        return row is not None and not self.joined() and self._stands(session, row) is not None

    @contextmanager
    def telling(
        self,
        listed: Mapping[str, Session],
        here: Mapping[str | None, bool],
        kept: Mapping[str | None, Container[str]],
        count: int,
    ) -> Iterator[Telling]:
        """Every session listed, `here`, `kept` and `count` as for `follow`. Nothing else changes a row meanwhile."""
        with self._lock:
            rows, words = {}, {}
            for sid, row in self._rows.items():
                session = listed.get(sid)
                if self._set.get(sid, 0) > count or row.computer not in here:
                    continue
                if session is None and (here[row.computer] or (row.computer in kept and sid not in kept[row.computer])):
                    continue  # gone for certain
                stands = self._stands(session, row) if session is not None else row
                if stands is None:
                    continue
                rows[sid] = row
                if (word := self._word(session, stands)) is not None:
                    words[sid] = word
            telling = Telling(rows, words)
            yield telling
            self._rows.update(telling.changed)

    def _word(self, session: Session | None, row: Resume) -> str | None:
        """What of it needs the owner."""
        if session is None:  # offline since the hub's start: by the clock
            if row.state in ("late", "not_known", "unsent"):
                return row.state
            return "over" if self.clock() >= self._since(row) + GRACE else None
        said = self._of_row(session, row)
        if said is None or said.state not in ("blocked", "not_known", "over"):
            return None
        if said.state == "blocked":
            long = self.clock() - self._blocked[session.id].since >= BLOCKED_FOR
            return said.why if long else None
        if row.state == "unsent":
            return "unsent"  # told once, whatever its card says since
        return said.why or said.state

    def next_told(self) -> list[datetime]:
        """When the clock alone makes something of it to be told."""
        with self._lock:
            return [
                *(self._since(row) + GRACE for row in self._rows.values()),
                *(known.since + BLOCKED_FOR for known in self._blocked.values()),
            ]

    @staticmethod
    def _since(row: Resume) -> datetime:
        return row.due_at if row.state == "set" else row.typed_at or row.due_at

    def times(self, row: Resume) -> list[datetime]:
        """When the clock alone changes what is said of it."""
        return [row.due_at, self._since(row) + GRACE, row.due_at + LATE]
