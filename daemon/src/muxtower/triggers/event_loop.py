"""When the hub looks at what sessions do, for the triggers that go by it (`events.py`)."""

import asyncio
import contextlib
import logging
import threading
from collections.abc import Callable
from typing import Any

from muxtower.infra.bus import EventBus
from muxtower.triggers.causes import Causes
from muxtower.triggers.events import Finder

logger = logging.getLogger("muxtower.triggers")

LOOK_AGAIN = 30.0  # seconds, while something is waited for that no change may tell of
SETTLE = 1.0  # changes of sessions come by the dozen


class EventLoop:
    """Awake at each change of a session or a trigger. The event loop only times it; every read and write runs in a
    thread."""

    def __init__(self, finder: Finder, is_hub: Callable[[], bool], came: Callable[[], object]) -> None:
        self.finder, self.is_hub, self.came = finder, is_hub, came
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self.causes: Causes | None = None  # which looks along: set by the app
        self._looking = threading.Lock()
        self._at_once = False

    def wake(self) -> None:
        """From any thread: a trigger changed. Looked at without waiting: what its sessions do from now on is its."""
        self._at_once = True
        if self._loop is not None and self._wake is not None:
            with contextlib.suppress(RuntimeError):  # its loop has ended (shutting down)
                self._loop.call_soon_threadsafe(self._wake.set)

    def look(self) -> None:
        if not self.is_hub():
            return
        with self._looking:
            sessions = self.finder.directory.list() if self.causes is not None else []
            if self.causes is not None:  # first: what the owner had begun there is no trigger's
                self.causes.look(sessions)
            came = self.finder.look()
            if self.causes is not None and not self.finder.waits:
                self.causes.settle(sessions)
            if came:
                self.came()

    async def run_loop(self, bus: EventBus) -> None:
        self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        for topic in ("sessions", "attention:*"):
            bus.subscribe(topic, queue)
        wake = self._wake

        async def changes() -> None:
            while True:
                await queue.get()
                wake.set()

        listener = asyncio.create_task(changes())
        try:
            while True:
                wake.clear()
                self._at_once = False
                try:
                    await asyncio.to_thread(self.look)
                except Exception:
                    logger.exception("could not look at the sessions that triggers go by")
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(wake.wait(), LOOK_AGAIN if self.finder.waits else None)
                if not self._at_once:
                    await asyncio.sleep(SETTLE)
        finally:
            listener.cancel()
            for topic in ("sessions", "attention:*"):
                bus.unsubscribe(topic, queue)
