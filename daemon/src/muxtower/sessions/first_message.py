"""A new session's first message, when it carries pictures: those cannot go on the launch's command line, so the message
is held as the session is created (`HeldInput.first`) and typed in once its agent takes one. When that is, looked at
after every tick (`SessionDirectory.deliver_held`): its input box shows for certain and is empty, on two looks in a row,
with no dialog up and nothing at work. Unlike what is held for a dialog, it stays to go in by itself through a trust
dialog and a login; only a machine restart, or someone else setting the agent to work first, leaves it to the owner."""

import time
from collections.abc import Callable
from dataclasses import dataclass

LOOKS = 2  # in a row: a box drawn for a moment, before a dialog comes over it, is no ready one
LATE_SECONDS = 120.0  # with no dialog up and no ready box: said so (`HeldInputView.late`), and still waited for


@dataclass
class _Wait:
    since: float
    ready: int = 0
    drawn: bool = False  # its box has shown ready before


class FirstMessages:
    """How each session's first message has waited, in memory: a restart of the daemon starts the count again."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._waits: dict[str, _Wait] = {}

    def _wait(self, session_id: str) -> _Wait:
        return self._waits.setdefault(session_id, _Wait(self.clock()))

    def dialog(self, session_id: str) -> None:
        """A dialog or a login shows: the time it takes is the owner's, not the agent's."""
        wait = self._wait(session_id)
        wait.since, wait.ready = self.clock(), 0

    def look(self, session_id: str, ready: bool) -> bool:
        """Whether it goes in now."""
        wait = self._wait(session_id)
        wait.ready = wait.ready + 1 if ready else 0
        wait.drawn = wait.drawn or ready
        return wait.ready >= LOOKS

    def drawn(self, session_id: str) -> bool:
        return session_id in self._waits and self._waits[session_id].drawn

    def late(self, session_id: str) -> bool:
        wait = self._waits.get(session_id)
        return wait is not None and not wait.ready and self.clock() - wait.since >= LATE_SECONDS

    def forget(self, session_id: str) -> None:
        self._waits.pop(session_id, None)
