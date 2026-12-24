"""How long a session's input box has not been seen while something waits to be typed into it
(`BoxState.NOT_KNOWN`), and when someone is told: the app shows it at once, and whoever sent it hears of it after
NOTICE_SECONDS, once, until the box is seen again. In memory: a restart of the daemon starts the count again."""

import time
from collections.abc import Callable

NOTICE_SECONDS = 15.0


class Unseen:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._since: dict[str, float] = {}
        self._told: set[str] = set()

    def look(self, key: str, *, seen: bool) -> bool:
        """What a look at it said; whether that is news."""
        if seen:
            self._told.discard(key)
            return self._since.pop(key, None) is not None
        if key in self._since:
            return False
        self._since[key] = self.clock()
        return True

    def waits(self, key: str) -> bool:
        return key in self._since

    def due(self, key: str) -> bool:
        """Whether to tell now: true once."""
        since = self._since.get(key)
        if since is None or key in self._told or self.clock() - since < NOTICE_SECONDS:
            return False
        self._told.add(key)
        return True

    def next_due(self) -> float | None:
        """Seconds until the next one is to be told of; None: none waits to be."""
        waiting = [since for key, since in list(self._since.items()) if key not in self._told]
        return max(0.0, min(waiting) + NOTICE_SECONDS - self.clock()) if waiting else None
