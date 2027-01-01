"""The hub's word on a session whose agent waits out a usage limit and goes on by itself: `Session.continues`, and which
pushes say that the limit is over and nothing went on. By the hub's clock alone: a computer that is offline, a screen
that cannot be read or a hook that never came leave no session quiet for longer than GRACE.

What the app sees follows from the session and the time (`continues_of`). The rows are for the pushes: each is marked
before it goes, so a restart never sends it twice. A computer that is offline has ONE push for all its sessions, and
one more once it is back, for those that have not gone on."""

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import Enum
from typing import Literal

from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.sessions.continues_store import ContinuesStore, Row
from muxtower.sessions.models import Continues, NotifyLevel, Session

GRACE = timedelta(minutes=10)  # after its time, for its turn to be seen
SETTLES = timedelta(minutes=2)  # a computer is there, or away, once it was so for this long


def continues_of(session: Session, now: datetime, holds: bool = False) -> Continues | None:
    error = session.pending.error if session.pending else None
    if session.state != AgentState.ERROR or error is None or error.kind != ErrorKind.USAGE_LIMIT:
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
    rows: tuple[Row, ...]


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


class LimitsOver:
    def __init__(
        self, store: ContinuesStore, clock: Callable[[], datetime], level: Callable[[str], NotifyLevel]
    ) -> None:
        """`level`: which pushes a session sends, by its id: known also of one that is not listed."""
        self.store, self.clock, self.level = store, clock, level
        self._lock = threading.Lock()
        self._rows = {row.session_id: row for row in store.all()}
        self._computers: dict[str | None, _Computer] = {}

    def rows(self) -> list[Row]:
        with self._lock:
            return list(self._rows.values())

    def continues(self, session: Session, holds: bool = False) -> Continues | None:
        """`Session.continues`. Null while a dialog that needs the owner is up: that is what it shows then."""
        with self._lock:
            return self._continues(session, self._rows.get(session.id), self.clock(), holds)

    @staticmethod
    def _continues(session: Session, row: Row | None, now: datetime, holds: bool = False) -> Continues | None:
        said = continues_of(session, now, holds)
        if said is not None or row is None or not session.offline or session.archived_at is not None:
            return said
        # Its computer is offline, and a dialog was the last it showed: by the clock all the same.
        over = now >= row.until + GRACE
        return Continues(state="over" if over else "waits", by="agent", at=row.until, unseen=over, holds=holds)

    def look(self, sessions: Sequence[Session], here: Mapping[str | None, bool]) -> list[Tell]:
        """Every session listed, and each computer of this hub (None: its own machine), with whether its link and its
        list of sessions are there. What is to be told now, marked as told."""
        with self._lock:
            now = self.clock()
            came = self._settle(here, now)
            listed = {s.id: s for s in sessions}
            before = dict(self._rows)
            self._follow(listed, here)
            tells = self._tells(listed, came, now)
            changed = [row for sid, row in self._rows.items() if before.get(sid) != row]
            gone = [sid for sid in before if sid not in self._rows]
            if changed or gone:
                try:
                    self.store.write(changed, gone)
                except Exception:
                    self._rows = before  # not kept: nothing is told, and the next look does it again
                    for computer in came:
                        self._computers[computer].settled = _Is.NOT_KNOWN
                    raise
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

    def _follow(self, listed: Mapping[str, Session], here: Mapping[str | None, bool]) -> None:
        for sid, row in list(self._rows.items()):
            session = listed.get(sid)
            if row.computer not in here:
                del self._rows[sid]  # its computer was taken off this hub
            elif session is None:
                if here[row.computer]:
                    del self._rows[sid]  # gone for certain
            elif session.archived_at is not None or (not session.offline and self._ended(session, row)):
                del self._rows[sid]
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

    def _tells(self, listed: Mapping[str, Session], came: set[str | None], now: datetime) -> list[Tell]:
        def over(row: Row) -> bool:
            session = listed.get(row.session_id)
            if session is None:
                return now >= row.until + GRACE
            said = self._continues(session, row, now)
            return said is not None and said.state == "over"

        tells = []
        for name, computer in self._computers.items():
            rows = [row for row in self._rows.values() if row.computer == name]
            new = [row for row in rows if row.pushed_at is None and over(row)]
            loud = tuple(row for row in new if self.level(row.session_id) != NotifyLevel.OFF)
            if computer.settled is _Is.AWAY:
                self._mark([row for row in new if row not in loud], pushed_at=now)  # not told late either
                # Not while it is back for less than SETTLES: that it is offline would be untrue.
                if loud and not computer.here and not any(row.away_at for row in rows):
                    self._mark(loud, away_at=now)
                    tells.append(Tell("away", name, loud))
            elif computer.settled is _Is.HERE and computer.here:
                self._mark([row for row in rows if row.away_at], away_at=None)
                self._mark(new, pushed_at=now)
                if name is not None and name in came and loud:
                    tells.append(Tell("back", name, loud))
                else:
                    tells += [Tell("one", name, (row,)) for row in loud]
        return tells

    def _mark(self, rows: Sequence[Row], **marks: datetime | None) -> None:
        for row in rows:
            self._rows[row.session_id] = replace(self._rows[row.session_id], **marks)  # type: ignore[arg-type]
