"""Whether a session that is not listed is gone, for both that tell a watcher so (`watches.py`, `concierge/service.py`).
Not at once: after a start a source may still be reading, and a computer may not be back. Counted in this process only,
so a restart begins anew."""

import time
from collections.abc import Callable

from muxtower.sessions.models import Session
from muxtower.teams.tasks import MISSING_SECONDS


class Missing:
    def __init__(self) -> None:
        self.clock: Callable[[], float] = time.monotonic
        # Whether its computer is not there to ask, so that its absence says nothing: set by the app.
        self.away: Callable[[str], bool] = lambda _: False
        self._since: dict[str, float] = {}

    def gone(self, session_id: str, session: Session | None) -> bool:
        """`session`: as it was just looked up, None: not listed."""
        if session is not None or self.away(session_id):
            self._since.pop(session_id, None)
            return False
        return self.clock() - self._since.setdefault(session_id, self.clock()) >= MISSING_SECONDS

    def drop(self, session_id: str) -> None:
        """Nobody asks for it any more."""
        self._since.pop(session_id, None)

    @property
    def waits(self) -> bool:
        """Whether one is waited for: no change may tell when its time is over."""
        return bool(self._since)
