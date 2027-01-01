"""The hub's timer loop: asleep until the next time comes, awake at once on any change of a trigger, and while a run
waits on changes of sessions. The event loop only times it; every read and write runs in a thread
(`engine.py`). It acts first, so what fell due while muxtower was not running goes off then. A node runs none."""

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from muxtower.infra.bus import EventBus
from muxtower.triggers.engine import TimerEngine

logger = logging.getLogger("muxtower.triggers")

MAX_SLEEP = 60.0  # a machine that slept wakes with the loop's own clock behind: looked at this soon after
WAITING_SLEEP = 30.0  # while a run waits for its session
GAP = 1.0  # between two rounds for changes of sessions, which come by the dozen


class TimerLoop:
    def __init__(self, engine: TimerEngine, is_hub: Callable[[], bool]) -> None:
        self.engine, self.is_hub = engine, is_hub
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._waits = False

    def wake(self) -> None:
        """From any thread: a trigger changed."""
        if self._loop is not None and self._wake is not None:
            try:
                self._loop.call_soon_threadsafe(self._wake.set)
            except RuntimeError:  # its loop has ended (shutting down): nothing to wake
                pass

    def _round(self) -> datetime | None:
        try:
            following = self.engine.round()
            self._waits = self.engine.waits()
            return following
        except Exception:
            logger.exception("could not look at the timers")
            return None

    def _sleep(self, following: datetime | None) -> float:
        longest = WAITING_SLEEP if self._waits else MAX_SLEEP
        if following is None:
            return longest
        return min(longest, max(0.0, (following - self.engine.service.now()).total_seconds()))

    async def run_loop(self, bus: EventBus) -> None:
        self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("sessions", queue)
        bus.subscribe("attention:*", queue)

        async def changes() -> None:  # a session a run waits for may be quiet now
            while True:
                await queue.get()
                while not queue.empty():
                    queue.get_nowait()
                if self._waits and self._wake is not None:
                    self._wake.set()
                    await asyncio.sleep(GAP)  # one that comes meanwhile is looked at after it

        watcher = asyncio.create_task(changes())
        try:
            while True:
                self._wake.clear()
                following = await asyncio.to_thread(self._round) if self.is_hub() else None
                try:
                    await asyncio.wait_for(self._wake.wait(), self._sleep(following))
                except TimeoutError:
                    pass
        finally:
            watcher.cancel()
            bus.unsubscribe("sessions", queue)
            bus.unsubscribe("attention:*", queue)
