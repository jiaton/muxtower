"""When the owner last wrote to a session's agent, kept by the machine it runs on: what a timer waits an hour of quiet
after before it starts the session fresh (`triggers/fresh_runs.py`).

Theirs is every prompt that no head of muxtower's opens (`teams/heads.py`): typed in muxtower, in its terminal, or
elsewhere. A prompt whose text is not told counts as theirs, too; and so does a Todo item they hand over themselves
(`tapped`), though it goes in under a head. Not theirs, though it has no head: what this daemon has just typed for
anyone else, a fresh start's handover or an agent's command, known by its very words (`itself`).

Nor is the prompt an agent sends itself as it goes on after its usage limit, which looks like any typed one: known by
its hook that says so, within GOES_ON_SECONDS before or after it, and only while it waited for that (`limit_waits.py`).
Without the hook it counts as the owner's, which at worst keeps a timer waiting. The owner's own prompt within those
seconds counts as the agent's only where the agent's own was not told of.

An answer they give to a prompt counts as their words (`tapped`); one by auto-approve, a rule, team trust or an agent
does not. What one of their devices sends through MCP comes under a head, as a script's may, and does not either.

Known limits. A node that is offline as they hand over a Todo item is never told. The tap's time counts, not when the
item goes in, which may be hours later. What was typed for someone else is known for five minutes, and until the agent
says it once: an agent's bare command sent from the input box later than that counts as the owner's, and their own same
words within it, where that command never went in, do not. Prompts taken while this daemon is down are not heard."""

import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from muxtower.sessions.failures import prompt_digest
from muxtower.sessions.limit_log import FIRED
from muxtower.teams.heads import read_head

if TYPE_CHECKING:
    from muxtower.hooks.events import HookEvent
    from muxtower.sessions.ports import SessionRepository

ITSELF_SECONDS = 300.0  # its agent may be a while in taking in what was typed
GOES_ON_SECONDS = timedelta(seconds=10)


class OwnerWords:
    def __init__(self, repo: "SessionRepository", clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.repo, self.clock = repo, clock
        self._lock = threading.Lock()
        self._typed: dict[str, deque[tuple[str, float]]] = {}  # by session: what was just typed, and when
        self._fired: dict[str, datetime] = {}  # by session: when it said that it goes on
        self._perhaps: dict[
            str, tuple[datetime, datetime | None]
        ] = {}  # a prompt taken for theirs, and the time before

    def itself(self, session_id: str, text: str) -> None:
        """This daemon is about to type it, of its own accord or an agent's."""
        with self._lock:
            self._typed.setdefault(session_id, deque(maxlen=4)).append((prompt_digest(text), time.monotonic()))

    def _was_itself(self, session_id: str, text: str) -> bool:
        """Once for each time it typed it: the same words again are the owner's."""
        digest, now = prompt_digest(text), time.monotonic()
        with self._lock:
            typed = self._typed.get(session_id, deque())
            for said in typed:
                if said[0] == digest and now - said[1] <= ITSELF_SECONDS:
                    typed.remove(said)
                    return True
        return False

    def wrote(self, session_id: str, text: str | None, at: datetime | None = None) -> None:
        if text is not None and (read_head(text) is not None or self._was_itself(session_id, text)):
            return
        self.repo.owner_wrote(session_id, at or self.clock())

    def tapped(self, session_id: str) -> None:
        self.repo.owner_wrote(session_id, self.clock())

    def heard(self, session_id: str, event: "HookEvent", at: datetime | None = None, waits: bool = False) -> None:
        """`waits`: until this event its agent waited to go on by itself after its usage limit."""
        at = at or self.clock()
        if event.hook_event_name == "UserPromptSubmit":
            self._prompt(session_id, event.prompt_text, at, waits)
        elif event.hook_event_name == "Notification" and event.notification_type == FIRED:
            with self._lock:
                perhaps = self._perhaps.pop(session_id, None)
                if perhaps is not None and abs(at - perhaps[0]) > GOES_ON_SECONDS:
                    perhaps = None  # the owner's, in an earlier wait
                if perhaps is None:
                    self._fired[session_id] = at
            if perhaps is not None:
                self.repo.owner_did_not_write(session_id, *perhaps)

    def _prompt(self, session_id: str, text: str | None, at: datetime, waits: bool) -> None:
        with self._lock:
            fired = self._fired.get(session_id)
        headless = text is None or read_head(text) is None
        if waits and headless and fired is not None and abs(at - fired) <= GOES_ON_SECONDS:
            return
        record = self.repo.get(session_id) if waits and headless else None
        self.wrote(session_id, text, at)
        if record is not None:
            with self._lock:
                self._perhaps[session_id] = at, record.owner_wrote_at

    def forget(self, session_id: str) -> None:
        with self._lock:
            for kept in (self._typed, self._fired, self._perhaps):
                kept.pop(session_id, None)
