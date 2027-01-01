"""Sessions the owner asked to resume after a usage limit: what stands of that, by the hub's clock, and what the app is
told of it (`Session.continues`, by muxtower). One row a session, for one failure. The computer types the line
(`limit_resume.py`); the hub keeps what came of it, as a computer that stops in the middle cannot say.

Where a row stands it decides what is shown; else the agent's own word does (`limits_over.py`); else a resume is
offered, where the limit has a time and the session's computer can do it."""

import threading
from collections.abc import Callable, Container, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta

from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.sessions.limits_over import GRACE
from muxtower.sessions.models import Continues, ResumeTap, Session, TurnError
from muxtower.sessions.resumes_store import Resume, ResumesStore
from muxtower.teams.releases import AFTER_RESET

TOLD_AGAIN = timedelta(seconds=60)  # the same failure, told by a second source with a time of its own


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

    def rows(self) -> list[Resume]:
        with self._lock:
            return list(self._rows.values())

    def put(self, row: Resume) -> None:
        with self._lock:
            self.store.write([row], [])
            self._rows[row.session_id] = row

    def _resets(self, session: Session, resets_at: datetime) -> datetime:
        """When its limit is over: what its agent said, or its plan, whichever is later."""
        return max(resets_at, self.limited(session) or resets_at)

    # --- what the app is told --------------------------------------------------------------------------------

    def continues(self, session: Session, agents: Continues | None) -> Continues | None:
        """`Session.continues`, from what its agent's own wait makes of it. Without the lock, as
        `LimitsOver.continues`."""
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
        if row.state == "not_known":
            said, taps = Continues(state="not_known", by="muxtower", at=at), []
        elif row.state == "late":
            said = Continues(state="over", by="muxtower", at=at, unseen=session.offline, why="late")
        elif now >= (row.due_at if row.state == "set" else row.typed_at or row.due_at) + GRACE:
            said = Continues(state="over", by="muxtower", at=at, unseen=session.offline)
            if session.offline and row.state == "set":
                taps = ["cancel"]
        elif row.state == "set":
            said, taps = Continues(state="waits", by="muxtower", at=at), [*taps, "cancel"]
        else:
            said, taps = Continues(state="typing", by="muxtower", at=at), []
        return said.model_copy(update={"taps": taps, "failed_since": row.failed_since if taps else None})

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
    ) -> None:
        """Every session listed; `here` and `kept` as for `LimitsOver.look`. Rows go, or follow their session."""
        with self._lock:
            listed = {s.id: s for s in sessions}
            after: dict[str, Resume] = {}
            for sid, row in self._rows.items():
                session = listed.get(sid)
                if row.computer not in here:
                    continue  # its computer was taken off this hub
                if session is None:
                    if not here[row.computer] and not (row.computer in kept and sid not in kept[row.computer]):
                        after[sid] = row  # not gone for certain
                elif (stands := self._stands(session, row)) is not None:
                    after[sid] = self._timed(session, replace(stands, name=session.name))
            changed = [row for sid, row in after.items() if self._rows[sid] != row]
            gone = [sid for sid in self._rows if sid not in after]
            if changed or gone:
                self.store.write(changed, gone)  # not kept: as it was, and the next look does it again
                self._rows = after

    def _timed(self, session: Session, row: Resume) -> Resume:
        """Its plan says later than before: it waits for that. Not one the owner sent off at once."""
        if row.state != "set" or row.at_once:
            return row
        return replace(row, due_at=max(row.due_at, self._resets(session, row.resets_at) + AFTER_RESET))
