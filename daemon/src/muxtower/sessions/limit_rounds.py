"""The loop of `limits_over.py`: a look at every change of a list and at each time it waits for; it sends what comes."""

import asyncio
import contextlib
import logging
import threading
from collections.abc import Callable, Container, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Protocol

from muxtower.infra.bus import EventBus
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.limit_waits import LOOKED_AT
from muxtower.sessions.limits_over import LimitsOver, Tell
from muxtower.sessions.models import LimitWait, Session, TurnError

logger = logging.getLogger("muxtower.sessions")

LONGEST = 60.0  # between two looks: the clock may have been set
PAUSE = 5.0  # after a look: lists change many times a second
PAUSE_READING = 1.0  # while a limit just hit holds its push back, for LOOKING at most
# A computer reads the screen for 10 seconds at most, and ends that only when it can read one: bounded here as well.
LOOKING = timedelta(seconds=15)


class Looking:
    """Limits just hit whose screen is being read: since when, by the hub's clock."""

    def __init__(self, clock: Callable[[], datetime]) -> None:
        self.clock = clock
        self._lock = threading.Lock()
        self._seen: dict[str, tuple[datetime | None, datetime]] = {}  # its failure, and when it was first seen
        self._looked_at: datetime | None = None

    def still(self, session: Session) -> bool:
        error = _limit(session)
        if error is None or error.wait != "looking":
            return False
        with self._lock:
            known, now = self._seen.get(session.id), self.clock()
            if known is None or known[0] != error.since:
                known = self._seen[session.id] = (error.since, now)
            return now - known[1] < LOOKING

    def look(self, sessions: Sequence[Session]) -> None:
        reading = {s.id for s in sessions if (error := _limit(s)) is not None and error.wait == "looking"}
        for session in sessions:
            self.still(session)
        with self._lock:
            self._looked_at = self.clock()
            self._seen = {sid: known for sid, known in self._seen.items() if sid in reading}

    def next_look(self) -> datetime | None:
        """After the last look, as `LimitsOver.next_look`."""
        with self._lock:
            looked_at = self._looked_at or self.clock()
            return min((at for _, seen in self._seen.values() if (at := seen + LOOKING) > looked_at), default=None)


def _limit(session: Session) -> TurnError | None:
    error = session.pending.error if session.pending else None
    limited = session.state == AgentState.ERROR and error is not None and error.kind == ErrorKind.USAGE_LIMIT
    return error if limited else None


def says_wait(session: Session) -> bool:
    """Whether its computer says something of it that is looked at here. Of a session as it came."""
    return (error := _limit(session)) is not None and error.wait in LOOKED_AT


class Pushes(Protocol):
    still_over: Callable[[str], bool]
    limit_word: Callable[[Session], LimitWait | None]

    def left_out(self, session_id: str) -> None: ...
    def notify_left_out(self, standing: Container[str]) -> None: ...

    def resumes(self, session_id: str, failed_since: datetime) -> None: ...

    def notify_over(self, session_id: str, word: str = "over") -> int: ...
    def notify_limits_over(
        self,
        computer: str,
        label: str,
        sessions: Sequence[tuple[str, str]],
        offline: bool,
        at: datetime,
        late: Container[str] = (),
    ) -> int: ...


class LimitRounds:
    def __init__(
        self,
        over: LimitsOver,
        sessions: Callable[[], Sequence[Session]],
        here: Callable[[], Mapping[str | None, bool]],
        kept: Callable[[], Mapping[str | None, Container[str]]],
        joined: Callable[[], bool],
        changed: Callable[[], None],
        waiting: Callable[[], bool],
    ) -> None:
        """`here`, `kept`: see `LimitsOver.look`. `joined`: this daemon is a node of a hub, which does this for it.
        `changed`: the apps read the list again. `waiting`: whether any session says one of LOOKED_AT, asked of what
        is there without making the list."""
        self.over, self.sessions, self.here, self.kept = over, sessions, here, kept
        self.joined, self.changed = joined, changed
        self.waiting = waiting
        self._pushes: Pushes | None = None
        self._label: Callable[[str], str] = lambda name: name
        self.looking = Looking(lambda: over.clock())
        self._said: frozenset[str] = frozenset()  # those over, as the apps know it

    def attach(self, pushes: Pushes, label: Callable[[str], str]) -> None:
        """`label`: what the owner calls a computer."""
        self._pushes, self._label = pushes, label
        pushes.still_over, pushes.limit_word = self.over.is_over, self.word
        for row in self.over.rows():  # from before a restart
            if row.pushed_at is None:
                pushes.left_out(row.session_id)

    def word(self, session: Session) -> LimitWait | None:
        """What its failure's push goes by. None: it goes as any other's does."""
        error = _limit(session)
        if error is None or self.joined() or (error.wait == "looking" and not self.looking.still(session)):
            return None
        if self.over.resumes is not None and self.over.resumes.stands(session):
            return "cancelled"  # the owner did something about it: nothing is asked of them
        return "waits" if self.over.keeps_stopped(session) else error.wait

    def goes_on(self, session: Session) -> bool:
        """Whether nothing else may go in (`teams/releases.py`)."""
        said = self.over.continues(session)
        return self.looking.still(session) or (said is not None and said.state == "waits")

    def settled(self, computer: str, shown_at: float) -> bool:
        return self.over.settled(computer, shown_at)

    def round(self) -> None:
        """Blocking."""
        if self.joined():
            return
        # Most of the time no limit stands anywhere: the list is not made then. Still a look, for how long each
        # computer has been there.
        resumes = self.over.resumes
        count = resumes.count() if resumes is not None else 0
        sessions = [] if self.over.rests() and not self.waiting() else self.sessions()
        self.looking.look(sessions)
        if resumes is not None and self._pushes is not None:
            for row in resumes.rows():
                self._pushes.resumes(row.session_id, row.failed_since)
        tells = self.over.look(sessions, self.here(), self.kept(), count)
        now_over = self.over.now_over
        if now_over != self._said:
            self._said = now_over
            self.changed()
        for tell in tells:
            try:
                self._tell(tell)
            except Exception:
                logger.exception("could not tell of a limit that is over")
        if self._pushes is not None:
            self._pushes.notify_left_out({row.session_id for row in self.over.rows()})

    def _tell(self, tell: Tell) -> None:
        if self._pushes is None:
            return
        alone = tell.kind == "back" and len(tell.rows) == 1
        if tell.computer is None or tell.kind == "one" or alone:
            for row in tell.rows:
                self._pushes.notify_over(row.session_id, tell.words.get(row.session_id, "over"))
            return
        sessions = [(row.session_id, row.name) for row in tell.rows]
        self._pushes.notify_limits_over(
            tell.computer,
            self._label(tell.computer),
            sessions,
            tell.kind == "away",
            tell.at,
            {sid for sid, word in tell.words.items() if word == "late"},
        )

    async def run_loop(self, bus: EventBus) -> None:
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("sessions", queue)
        while True:
            try:
                await asyncio.to_thread(self.round)
            except Exception:
                logger.exception("limits that are over")
            await asyncio.sleep(self.pause())
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(queue.get(), self._rest())
            while not queue.empty():
                queue.get_nowait()

    def next_look(self) -> datetime | None:
        """When the clock alone changes something."""
        return min((at for at in (self.over.next_look(), self.looking.next_look()) if at is not None), default=None)

    def pause(self) -> float:
        return PAUSE if self.looking.next_look() is None else min(PAUSE, PAUSE_READING)

    def _rest(self) -> float:
        next_look = self.next_look()
        if next_look is None:
            return LONGEST
        return min(LONGEST, max(0.0, (next_look - self.over.clock()).total_seconds()))
