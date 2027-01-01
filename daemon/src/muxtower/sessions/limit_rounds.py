"""The loop of `limits_over.py`: a look at every change of a list and at each time it waits for; it sends what comes."""

import asyncio
import contextlib
import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, Protocol

from muxtower.infra.bus import EventBus
from muxtower.sessions.limits_over import LimitsOver, Tell
from muxtower.sessions.models import Session

logger = logging.getLogger("muxtower.sessions")

LONGEST = 60.0  # between two looks: the clock may have been set
PAUSE = 1.0  # after a look: lists change many times a second


class Pushes(Protocol):
    still_over: Callable[[str], bool]

    def notify_over(self, session_id: str) -> int: ...
    def notify_limits_over(
        self, computer: str, label: str, sessions: Sequence[tuple[str, str]], offline: bool
    ) -> int: ...


class LimitRounds:
    def __init__(
        self,
        over: LimitsOver,
        sessions: Callable[[], Sequence[Session]],
        here: Callable[[], Mapping[str | None, bool]],
        joined: Callable[[], bool],
        changed: Callable[[], None],
    ) -> None:
        """`joined`: this daemon is a node of a hub, which does this for it. `changed`: the apps read the list again."""
        self.over, self.sessions, self.here, self.joined, self.changed = over, sessions, here, joined, changed
        self._pushes: Pushes | None = None
        self._label: Callable[[str], str] = lambda name: name
        self._said: frozenset[str] = frozenset()  # those over, as the apps know it

    def attach(self, pushes: Pushes, label: Callable[[str], str]) -> None:
        """`label`: what the owner calls a computer."""
        self._pushes, self._label = pushes, label
        pushes.still_over = self.over.is_over

    def settled(self, computer: str, shown_at: float) -> bool:
        return self.over.settled(computer, shown_at)

    def round(self) -> None:
        """Blocking."""
        if self.joined():
            return
        tells = self.over.look(self.sessions(), self.here())
        now_over = self.over.now_over
        if now_over != self._said:
            self._said = now_over
            self.changed()
        for tell in tells:
            try:
                self._tell(tell)
            except Exception:
                logger.exception("could not tell of a limit that is over")

    def _tell(self, tell: Tell) -> None:
        if self._pushes is None:
            return
        alone = tell.kind == "back" and len(tell.rows) == 1
        if tell.computer is None or tell.kind == "one" or alone:
            for row in tell.rows:
                self._pushes.notify_over(row.session_id)
            return
        sessions = [(row.session_id, row.name) for row in tell.rows]
        self._pushes.notify_limits_over(tell.computer, self._label(tell.computer), sessions, tell.kind == "away")

    async def run_loop(self, bus: EventBus) -> None:
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("sessions", queue)
        while True:
            try:
                await asyncio.to_thread(self.round)
            except Exception:
                logger.exception("limits that are over")
            await asyncio.sleep(PAUSE)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(queue.get(), self._rest())
            while not queue.empty():
                queue.get_nowait()

    def _rest(self) -> float:
        next_look: datetime | None = self.over.next_look()
        if next_look is None:
            return LONGEST
        return min(LONGEST, max(0.0, (next_look - self.over.clock()).total_seconds()))
