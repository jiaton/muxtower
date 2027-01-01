"""The loop of `resumes.py`: what the owner asked to resume is typed once its limit is over. It has a loop of its own,
as a call to a computer can take a minute and no push may wait for that. One after another.

One try: looked at on its computer, typing nothing; let through as the one message of its failure (`teams/releases.py`);
marked `typing` before the call; then the call, which looks at all of it again and types (`limit_resume.py`). What is
not known to have been typed or not is never typed again, nor what was typed and not sent: of that the computer is asked
whether its box is empty again, and only then the owner is offered another try. A message of the owner's that goes in is
the going on, so the line never follows it (`way_for`)."""

import asyncio
import contextlib
import logging
from collections.abc import Callable, Container, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal, Protocol

from muxtower.errors import NotFound, nothing_typed
from muxtower.infra.bus import EventBus
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.limit_resume import Resumed, Why
from muxtower.sessions.models import Continues, ResumeWhy, Session
from muxtower.sessions.resumes import LATE, Resumes
from muxtower.sessions.resumes_store import Resume

logger = logging.getLogger("muxtower.sessions")

LONGEST = 60.0  # between two looks: the clock may have been set
PAUSE = 5.0  # after a look: lists change many times a second
AGAIN = timedelta(seconds=15)  # one that could not go now is looked at again, at each change of it too
AGAIN_LATER = timedelta(seconds=60)
SOON = timedelta(minutes=10)  # how long it is the first
UNANSWERED = timedelta(seconds=60)  # for a turn to show, of one that may have been typed
SENDING = timedelta(seconds=60)  # from when a held message was taken to go in, for its time to be told

_BLOCKS: dict[Why, ResumeWhy] = {
    "draft": "draft", "shell": "draft", "menu": "menu", "unseen": "unseen", "held": "held",
    "running": "running",
}  # fmt: skip


class Gate(Protocol):
    def through(self, session: Session, send: Callable[[], bool], *, resumes: bool = False) -> bool: ...


@dataclass
class _Tried:
    of: tuple[datetime, str]  # which tap, and where its row stood
    first: datetime
    at: datetime
    session: Session  # as it was then


@dataclass
class _Held:
    """What of the owner's waited to go in there at the last look."""

    ids: frozenset[str]
    wrote_at: datetime | None  # when they last wrote, before any of it went
    gone_at: datetime | None = None  # when one was first missing


@dataclass
class _Memory:
    """Of the sessions with a row, by id. Lost with a restart: found anew."""

    tried: dict[str, _Tried] = field(default_factory=dict)
    asked: dict[str, datetime] = field(default_factory=dict)  # not known whether typed: since when it is looked at
    held: dict[str, _Held] = field(default_factory=dict)
    dropped: dict[str, set[str]] = field(default_factory=dict)  # held messages the owner dropped through this hub

    def only(self, ids: Container[str]) -> None:
        known: dict[str, Any]
        for known in (self.tried, self.asked, self.held, self.dropped):
            for sid in [sid for sid in list(known) if sid not in ids]:
                known.pop(sid, None)


def says_limit(session: Session) -> bool:
    """Whether a resume may be offered of it, by the session as it came."""
    error = session.pending.error if session.pending and session.state == AgentState.ERROR else None
    return error is not None and error.kind == ErrorKind.USAGE_LIMIT and session.capabilities.resumes_limit


class ResumeRounds:
    def __init__(
        self,
        resumes: Resumes,
        sessions: Callable[[], Sequence[Session]],
        find: Callable[[str], Session | None],
        here: Callable[[], Mapping[str | None, bool]],
        kept: Callable[[], Mapping[str | None, Container[str]]],
        call: Callable[[str, datetime, bool, bool], Resumed],
        gate: Gate,
        changed: Callable[[], None],
        limited: Callable[[], bool],
    ) -> None:
        """`here`, `kept`: see `LimitsOver.look`. `call`: the session's computer looks (True) or types (False).
        `changed`: the apps read the list again. `limited`: whether any session stands at a limit, asked without making
        the list."""
        self.resumes, self.sessions, self.find, self.here, self.kept = resumes, sessions, find, here, kept
        self.call, self.gate, self.changed, self.limited = call, gate, changed, limited
        self._known = _Memory()
        self._said: dict[str, Continues] = {}  # of each session, as the apps know it
        self._next: datetime | None = None
        self._wake: Callable[[], None] = lambda: None

    # --- the owner's tap -------------------------------------------------------------------------------------

    def ask(self, session_id: str, when: Literal["reset", "now"], failed_since: datetime) -> None:
        """`Resumes.ask`, by the session as it is now; and it is looked at at once."""
        if self.resumes.ask(self._session(session_id), when == "now", failed_since):
            self._changes()

    def cancel(self, session_id: str, failed_since: datetime) -> None:
        if self.resumes.cancel(self._session(session_id), failed_since):
            self._changes()

    def _session(self, session_id: str) -> Session:
        session = self.find(session_id)
        if session is None:
            raise NotFound(f"unknown session {session_id}")
        return session

    def _changes(self) -> None:
        self.changed()
        self.wake()

    # --- a look ----------------------------------------------------------------------------------------------

    def round(self) -> None:
        """Blocking."""
        resumes = self.resumes
        if resumes.joined() or not (resumes.rows() or self.limited()):
            # Nothing set, and no limit anywhere to offer one of: no list is made.
            self._said, self._next, self._known = {}, None, _Memory()
            return
        count, began = resumes.count(), self._now()
        sessions, here = self.sessions(), self.here()
        resumes.follow(sessions, here, self.kept(), count)
        listed = {s.id: s for s in sessions}
        for row in sorted(resumes.rows(), key=lambda row: row.due_at):
            session = listed.get(row.session_id)
            if session is None or session.offline or not here.get(row.computer):
                self._known.asked.pop(row.session_id, None)  # its wait begins once it is back
                continue
            try:
                self._look(row, session)
            except Exception:
                logger.exception("session %s could not be resumed", row.session_id)
        rows = resumes.rows()
        self._known.only({row.session_id for row in rows})
        self._tell(sessions, rows, began)

    def _look(self, row: Resume, session: Session) -> None:
        if self._sent_elsewhere(row, session):
            self.resumes.drop(row)
        elif row.state == "typing":
            # Asked of its computer, and it is not known what came of that.
            since = self._known.asked.setdefault(row.session_id, self._now())
            if self._now() - since >= UNANSWERED:
                self.resumes.becomes(row, "not_known")
        elif row.state == "set" and row.due_at <= self._now() and session.state == AgentState.ERROR:
            if self._now() >= row.due_at + LATE:
                self.resumes.becomes(row, "late")
            elif session.capabilities.resumes_limit and self._is_time(row, session):
                self._try(row, session)
        elif row.state == "unsent" and session.state == AgentState.ERROR:
            if session.capabilities.resumes_limit and self._is_time(row, session):
                said = self._looked_at(row, session)
                self.resumes.clear(row, said is not None and said.result == "ready")

    def _now(self) -> datetime:
        return self.resumes.clock()

    def _is_time(self, row: Resume, session: Session) -> bool:
        known = self._known.tried.get(row.session_id)
        if known is None or known.of != (row.tapped_at, row.state):
            return True
        return self._now() >= known.at or _without(known.session) != _without(session)

    # --- one try ---------------------------------------------------------------------------------------------

    def _looked_at(self, row: Resume, session: Session) -> Resumed | None:
        """What its computer says of it, which types nothing. None: no answer."""
        now, known = self._now(), self._known.tried.get(row.session_id)
        first = known.first if known is not None and known.of == (row.tapped_at, row.state) else now
        self._known.tried[row.session_id] = _Tried(
            (row.tapped_at, row.state), first, now + (AGAIN if now - first < SOON else AGAIN_LATER), session
        )
        try:
            # Of one not sent only its box is asked: nothing is typed by this answer, and its card says what runs.
            running = row.state == "unsent" or self.resumes.though_running(row)
            return self.call(row.session_id, row.failed_since, True, running)
        except Exception as exc:  # noqa: BLE001 - it only looked: nothing was typed
            logger.info("session %s could not be looked at to be resumed: %s", row.session_id, type(exc).__name__)
            return None

    def _try(self, row: Resume, session: Session) -> None:
        said = self._looked_at(row, session)
        if said is None:
            return
        if said.result != "ready":
            self._not_now(row, said)
            return
        self.resumes.block(row, None)
        fresh = self.find(row.session_id)  # the look may have taken a while
        if fresh is not None:
            self.gate.through(fresh, lambda: self._type(row), resumes=True)

    def _not_now(self, row: Resume, said: Resumed) -> None:
        self.resumes.block(row, _BLOCKS.get(said.why) if said.why is not None else None)

    def _type(self, row: Resume) -> bool:
        """Whether it went in, or may have."""
        session = self.find(row.session_id)
        if session is None:
            return False
        if self._sent_elsewhere(row, session):
            self.resumes.drop(row)
            return False
        if (marked := self.resumes.mark(session, row)) is None:
            return False
        self.changed()
        try:
            said = self.call(row.session_id, marked.failed_since, False, self.resumes.though_running(marked))
        except Exception as exc:  # noqa: BLE001 - what it says decides
            if not nothing_typed(exc):
                logger.warning("session %s: not known whether it was resumed: %s", row.session_id, type(exc).__name__)
                return True  # it stays `typing`, until a turn shows or nothing does
            said = None
        if said is not None and said.result in ("sent", "unsent"):
            self._becomes(marked, "typed" if said.result == "sent" else "unsent")
            return True
        if self.resumes.becomes(marked, "set") and said is not None:
            self._not_now(row, said)
        return False

    def _becomes(self, marked: Resume, state: Any) -> None:
        try:
            self.resumes.becomes(marked, state)
        except Exception:  # not kept: it stays `typing`, as one whose answer never came
            logger.exception("session %s: what came of its resume could not be kept", marked.session_id)

    # --- a message of the owner's goes first -----------------------------------------------------------------

    def _sent_elsewhere(self, row: Resume, session: Session) -> bool:
        """Whether a held message went in that this hub did not pass on: sent in the computer's own app, or gone in by
        itself. It is not held any more, and the owner wrote since (or that is not told); else it was dropped."""
        ids = frozenset(view.id for view in session.held_inputs)
        wrote, known = session.owner_wrote_at, self._known.held.get(row.session_id)
        if known is None:
            self._known.held[row.session_id] = _Held(ids, wrote)
            return False
        gone = known.ids - ids - self._known.dropped.get(row.session_id, set())
        newer = wrote is None or known.wrote_at is None or wrote > known.wrote_at
        if gone and newer:
            return True
        if gone and (known.gone_at is None or self._now() - known.gone_at < SENDING):
            known.gone_at = known.gone_at or self._now()  # it may be going in just now, its time told after
            known.ids |= ids
            return False
        self._known.held[row.session_id] = _Held(ids, wrote)
        return False

    @contextlib.contextmanager
    def way_for(self, session_id: str) -> Iterator[Callable[[], None]]:
        """Around a message of the owner's on its way in through this hub. What it gives is called where the message was
        held instead: then it did not go in."""
        refused = False

        def held() -> None:
            nonlocal refused
            refused = True

        made_way = self.resumes.steps_aside(session_id)
        try:
            yield held
        except Exception as exc:
            refused = nothing_typed(exc)
            raise
        finally:
            if made_way:
                self.resumes.back(session_id, refused)
                self.wake()

    @contextlib.contextmanager
    def dropping(self, session_id: str, input_id: str) -> Iterator[None]:
        """Around the owner's drop of a held message: what they set goes on, and is looked at again at once."""
        dropped = self._known.dropped.setdefault(session_id, set())
        dropped.add(input_id)
        try:
            yield
        except Exception:
            dropped.discard(input_id)
            raise
        self._known.tried.pop(session_id, None)
        self.wake()

    # --- telling the apps ------------------------------------------------------------------------------------

    def _tell(self, sessions: Sequence[Session], rows: Sequence[Resume], began: datetime) -> None:
        """An app reads the list at each change of it. What the clock alone changes, or this loop, it is told of here:
        once. Of an offer too, which has no row: before its time it is another tap than after."""
        said: dict[str, Continues] = {}
        times = [known.at for known in self._known.tried.values()]
        times += [since + UNANSWERED for since in self._known.asked.values()]
        for row in rows:
            times += self.resumes.times(row)
        for session in sessions:
            tells = self.resumes.continues(session, None)
            if tells is not None:
                said[session.id] = tells
                times.append(tells.at)
        changed = any(sid in said and said[sid] != before for sid, before in self._said.items())
        # By when this look began: a time that came during it may have been looked at too early.
        self._said, self._next = said, min((at for at in times if at > began), default=None)
        if changed:
            self.changed()

    # --- the loop --------------------------------------------------------------------------------------------

    def wake(self) -> None:
        """Any thread: looks at once, without the pause."""
        self._wake()

    async def run_loop(self, bus: EventBus) -> None:
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("sessions", queue)
        loop, woken = asyncio.get_running_loop(), asyncio.Event()

        def wake() -> None:
            with contextlib.suppress(RuntimeError):  # the loop is closed: the daemon stops
                loop.call_soon_threadsafe(woken.set)

        self._wake = wake
        while True:
            woken.clear()
            try:
                await asyncio.to_thread(self.round)
            except Exception:
                logger.exception("sessions to resume after a limit")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(woken.wait(), PAUSE)
            await self._rest(queue, woken)

    async def _rest(self, queue: "asyncio.Queue[tuple[str, Any]]", woken: asyncio.Event) -> None:
        """Until a list changes, it is woken, or the clock says so."""
        waits = {asyncio.ensure_future(queue.get()), asyncio.ensure_future(woken.wait())}
        try:
            await asyncio.wait(waits, timeout=self._seconds(), return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()
        while not queue.empty():
            queue.get_nowait()

    def _seconds(self) -> float:
        if self._next is None:
            return LONGEST
        return min(LONGEST, max(0.0, (self._next - self._now()).total_seconds()))


def _without(session: Session) -> Session:
    """Without what this hub itself says of it."""
    return session.model_copy(update={"continues": None})
