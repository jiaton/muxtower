"""The hub's word on a session whose agent waits out a usage limit and goes on by itself: `Session.continues`, and which
pushes say that the limit is over and nothing went on. By the hub's clock alone: a computer that is offline, a screen
that cannot be read or a hook that never came leave no session quiet for longer than GRACE.

What the app sees follows from the session and the time (`continues_of`). The rows are for the pushes: each is marked
before it goes, so a restart never sends it twice. Those the owner asked to resume (`resumes.py`) are told here too. A
computer that is offline has ONE push for all its sessions, and one more once it is back, for those that have not gone
on."""

import threading
from collections.abc import Callable, Container, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Literal

from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.sessions.continues_store import ContinuesStore, Row
from muxtower.sessions.models import Continues, NotifyLevel, Session
from muxtower.sessions.resumes_store import Resume
from muxtower.sessions.resumes_told import WAITS_FOR_ITS_COMPUTER, Telling, Theirs, is_news

GRACE = timedelta(minutes=10)  # after its time, for its turn to be seen
SETTLES = timedelta(minutes=2)  # a computer is there, or away, once it was so for this long


def continues_of(session: Session, now: datetime, holds: bool = False) -> Continues | None:
    error = session.pending.error if session.pending else None
    if session.archived_at is not None or session.state != AgentState.ERROR or error is None:
        return None
    if error.kind != ErrorKind.USAGE_LIMIT:
        return None
    if error.wait not in ("waits", "stale") or error.wait_until is None:
        return None
    over = error.wait == "stale" or now >= error.wait_until + GRACE
    return Continues(
        state="over" if over else "waits",
        by="agent",
        at=error.wait_until,
        unseen=over and session.offline,
        holds=holds,
    )


@dataclass(frozen=True)
class Tell:
    """One push. one: of a session by itself. away: of a computer that is offline. back: of one that is there again."""

    kind: Literal["one", "away", "back"]
    computer: str | None
    rows: tuple[Row | Resume, ...]
    at: datetime  # when its rows were marked: the time it counts as shown, however long it takes to go
    words: Mapping[str, str] = field(default_factory=dict)  # of those the owner asked to resume (`Telling.words`)


class _Is(Enum):
    NOT_KNOWN = "not known"  # since the hub's start
    HERE = "here"
    AWAY = "away"


@dataclass
class _Computer:
    here: bool = False  # as last seen: its link, and its list of sessions
    left: datetime | None = None  # when the break it is in began
    returned: datetime | None = None  # when it came back: a break shorter than SETTLES does not count anew
    settled: _Is = _Is.NOT_KNOWN


def _stopped(session: Session, row: Row) -> bool:
    error = session.pending.error if session.pending and session.state == AgentState.ERROR else None
    return error is not None and error.wait == "stopped" and error.since == row.failed_since


class LimitsOver:
    def __init__(
        self, store: ContinuesStore, clock: Callable[[], datetime], level: Callable[[str], NotifyLevel]
    ) -> None:
        """`level`: which pushes a session sends, by its id: known also of one that is not listed."""
        self.store, self.clock, self.level = store, clock, level
        self._lock = threading.Lock()
        self._rows = {row.session_id: row for row in store.all()}
        self._computers: dict[str | None, _Computer] = {}
        self._looked_at: datetime | None = None
        self.now_over: frozenset[str] = frozenset()  # at the last look
        self.resumes: Theirs | None = None  # set by the app: told here as well, and the word of theirs goes first
        self._told_at: dict[str, datetime] = {}  # of theirs, since the hub's start

    def rows(self) -> list[Row]:
        with self._lock:
            return list(self._rows.values())

    def continues(self, session: Session, holds: bool = False) -> Continues | None:
        """`Session.continues`. Null while a dialog that needs the owner is up: that is what it shows then. Without the
        lock: asked for every session listed, also on the event loop, while a look may be writing."""
        return self._continues(session, self._rows.get(session.id), self.clock(), holds)

    def keeps_stopped(self, session: Session) -> bool:
        """Whether one that stopped is told with its computer's return, not by itself."""
        row = self._rows.get(session.id)
        return row is not None and _stopped(session, row)

    def is_over(self, session_id: str) -> bool:
        """Also of one that is not listed. Before the first look after a start: of each that waits, as it may be."""
        if session_id in self.now_over:
            return True
        known = self._rows.keys() | {row.session_id for row in self._theirs()}
        return self._looked_at is None and session_id in known

    def _theirs(self) -> list[Resume]:
        return self.resumes.rows() if self.resumes is not None else []

    def rests(self) -> bool:
        """Whether there is no row, so nothing to look at a list for."""
        return not self._rows and not self._theirs()

    def settled(self, computer: str, shown_at: float) -> bool:
        """Whether the one push of a computer, shown then (epoch seconds), can go. Two have its key: that of its
        absence goes once it is back, that after its return once none it told of is over any more. The second was shown
        as its rows were marked; the first at least SETTLES after any row told before."""
        with self._lock:
            if self._looked_at is None:
                return False
            known = self._computers.get(computer)
            if known is None:
                return True  # taken off this hub
            if known.settled is not _Is.HERE:
                return False
            told = [(row.session_id, row.pushed_at) for row in self._rows.values() if row.computer == computer]
            # When theirs were told is not known after a restart: then any may be what it told of.
            shown = datetime.fromtimestamp(shown_at, UTC)
            told += [
                (row.session_id, self._told_at.get(row.session_id, shown))
                for row in self._theirs()
                if row.computer == computer and row.told & set(WAITS_FOR_ITS_COMPUTER)
            ]
            return not any(
                at is not None
                and 0 <= shown_at - at.timestamp() < SETTLES.total_seconds() / 2
                and session_id in self.now_over
                and self.level(session_id) != NotifyLevel.OFF
                for session_id, at in told
            )

    def next_look(self) -> datetime | None:
        """When the clock alone changes something; None: only a list does. After the last look, not after now: what came
        due since is due at once, and what that look left alone (a dialog over it) is not asked for again."""
        with self._lock:
            looked_at = self._looked_at or self.clock()
            times = [row.until + GRACE for row in self._rows.values()]
            times += self.resumes.next_told() if self.resumes is not None else []
            for known in self._computers.values():
                since = known.returned if known.here else known.left
                settled = _Is.HERE if known.here else _Is.AWAY
                if since is not None and known.settled is not settled and not self.rests():
                    times.append(since + SETTLES)
            return min((at for at in times if at > looked_at), default=None)

    @staticmethod
    def _continues(session: Session, row: Row | None, now: datetime, holds: bool = False) -> Continues | None:
        said = continues_of(session, now, holds)
        if said is not None or row is None or not session.offline or session.archived_at is not None:
            return said
        if session.state == AgentState.ERROR:
            return None  # it stopped, and says so
        # Its computer is offline, and a dialog was the last it showed: by the clock all the same.
        over = now >= row.until + GRACE
        return Continues(state="over" if over else "waits", by="agent", at=row.until, unseen=over, holds=holds)

    def look(
        self,
        sessions: Sequence[Session],
        here: Mapping[str | None, bool],
        kept: Mapping[str | None, Container[str]],
        count: int | None = None,
    ) -> list[Tell]:
        """Every session listed, and each computer of this hub (None: its own machine), with whether its link and its
        list of sessions are there. `kept`: the ids in the last list of a computer that is offline, only where that
        list was read whole. `count`: of the rows of `resumes` before the list was made. What is to be told now, marked
        as told."""
        listed, resumes = {s.id: s for s in sessions}, self.resumes
        asked: AbstractContextManager[Telling] = nullcontext(Telling())
        if resumes is not None:
            asked = resumes.telling(listed, here, kept, resumes.count() if count is None else count)
        # Before `asked` goes by the clock: what comes due in between is looked at again (`next_look`).
        now = self.clock()
        with self._lock, asked as theirs:
            came = self._settle(here, now)
            before = dict(self._rows)
            self._follow(listed, here, kept, came, now)
            is_over = frozenset(sid for sid, row in self._rows.items() if self._over(row, listed, now))
            tells = self._tells(is_over, came, now, theirs)
            changed = [row for sid, row in self._rows.items() if before.get(sid) != row]
            gone = [sid for sid in before if sid not in self._rows]
            if changed or gone or theirs.changed:
                try:
                    with self.store.db.transaction():
                        self.store.write(changed, gone)
                        if resumes is not None:
                            theirs.write(resumes.store)
                except Exception:
                    self._rows = before  # not kept: nothing is told, and the next look does it again
                    for computer in came:
                        self._computers[computer].settled = _Is.NOT_KNOWN
                    raise
            self.now_over, self._looked_at = is_over | theirs.words.keys(), now
            self._told_at = {sid: at for sid, at in self._told_at.items() if sid in theirs.rows}
            self._told_at |= {sid: now for sid, row in theirs.changed.items() if row.told != theirs.rows[sid].told}
            return tells

    def _settle(self, here: Mapping[str | None, bool], now: datetime) -> set[str | None]:
        """Which computers are there again, for SETTLES now."""
        came = set()
        self._computers = {name: known for name, known in self._computers.items() if name in here}
        for name, is_here in here.items():
            known = self._computers.setdefault(name, _Computer())
            known.here = is_here
            if not is_here:
                known.left = known.left or now
                if now - known.left >= SETTLES:
                    known.settled, known.returned = _Is.AWAY, None
                continue
            known.left = None
            known.returned = known.returned or now
            if known.settled is not _Is.HERE and now - known.returned >= SETTLES:
                known.settled = _Is.HERE
                came.add(name)
        return came

    def _follow(
        self,
        listed: Mapping[str, Session],
        here: Mapping[str | None, bool],
        kept: Mapping[str | None, Container[str]],
        came: set[str | None],
        now: datetime,
    ) -> None:
        for sid, row in list(self._rows.items()):
            session = listed.get(sid)
            if row.computer not in here:
                del self._rows[sid]  # its computer was taken off this hub
            elif session is None:
                if here[row.computer] or (row.computer in kept and sid not in kept[row.computer]):
                    del self._rows[sid]  # gone for certain
            elif session.archived_at is not None or self._ended(session, row):
                settled = self._computers[row.computer].settled is _Is.HERE and row.computer not in came
                told = row.away_at is not None or row.pushed_at is not None
                if not (_stopped(session, row) and (told or (not settled and now >= row.until))):
                    del self._rows[sid]  # else it goes with its computer's return, in the one push of that
        for session in listed.values():
            error = session.pending.error if session.pending else None
            if session.archived_at is not None or error is None or error.wait_until is None:
                continue
            if continues_of(session, error.wait_until) is None:
                continue
            known = self._rows.get(session.id)
            if known is None or known.failed_since != error.since:
                known = Row(session.id, session.name, session.node, error.since, error.wait_until)
            self._rows[session.id] = replace(known, name=session.name, until=error.wait_until)

    @staticmethod
    def _ended(session: Session, row: Row) -> bool:
        """A turn began, another failure took its place, or it waits no more. Not for a dialog over it; through the
        agent's own panel a failure that stands shows as what it is."""
        if session.state == AgentState.ERROR:
            error = session.pending.error if session.pending else None
            return error is None or error.since != row.failed_since or error.wait not in ("waits", "stale")
        return session.state not in APPROVABLE_STATES and session.state != AgentState.UNKNOWN

    def _over(self, row: Row, listed: Mapping[str, Session], now: datetime) -> bool:
        session = listed.get(row.session_id)
        if session is None:
            return now >= row.until + GRACE
        if _stopped(session, row):
            return True
        said = self._continues(session, row, now)
        return said is not None and said.state == "over"

    def _tells(self, is_over: frozenset[str], came: set[str | None], now: datetime, theirs: Telling) -> list[Tell]:
        tells = []
        for name, computer in self._computers.items():
            rows = [row for row in self._rows.values() if row.computer == name]
            new = [row for row in rows if row.pushed_at is None and row.session_id in is_over]
            hidden = [row for row in new if row.session_id in theirs.rows]
            self._mark(hidden, pushed_at=now)  # the owner knew, and asked for more
            new = [row for row in new if row not in hidden]
            loud = [row for row in new if self._is_loud(row)]
            asked, there = theirs.new(name), [row for row in theirs.rows.values() if row.computer == name]
            if computer.here:  # what was seen there just now waits for nothing
                seen = [row for row in asked if theirs.words[row.session_id] not in WAITS_FOR_ITS_COMPUTER]
                theirs.told(seen)
                tells += [Tell("one", name, (row,), now, theirs.words) for row in seen if self._is_loud(row)]
                asked = [row for row in asked if row not in seen]
            if computer.settled is _Is.AWAY:
                self._mark([row for row in new if row not in loud], pushed_at=now)  # not told late either
                asked = [row for row in asked if theirs.words[row.session_id] != "late"]  # how it ended: once back
                theirs.told([row for row in asked if not self._is_loud(row)])
                heard: tuple[Row | Resume, ...] = (*loud, *(row for row in asked if self._is_loud(row)))
                before = any(row.away_at for row in rows) or any(row.away_at for row in there)
                # Not while it is back for less than SETTLES: that it is offline would be untrue.
                if heard and not computer.here and not before:
                    self._mark(loud, away_at=now)
                    theirs.away([row for row in asked if self._is_loud(row)], now)
                    tells.append(Tell("away", name, heard, now, theirs.words))
            elif computer.settled is _Is.HERE and computer.here:
                self._mark([row for row in rows if row.away_at], away_at=None)
                theirs.away([row for row in there if row.away_at], None)
                self._mark(new, pushed_at=now)
                theirs.told(asked)
                news: list[Row | Resume] = [*loud]
                news += [row for row in asked if self._is_loud(row) and is_news(row, theirs.words[row.session_id])]
                if name is not None and name in came and news:
                    tells.append(Tell("back", name, tuple(news), now, theirs.words))
                else:
                    tells += [Tell("one", name, (row,), now, theirs.words) for row in news]
        return tells

    def _is_loud(self, row: Row | Resume) -> bool:
        return self.level(row.session_id) != NotifyLevel.OFF

    def _mark(self, rows: Sequence[Row], **marks: datetime | None) -> None:
        for row in rows:
            self._rows[row.session_id] = replace(self._rows[row.session_id], **marks)  # type: ignore[arg-type]
