"""Whether a session is reminded that it started another, to archive once it no longer needs it: as it stops watching
that one, and once with the event that it finished a turn (`watches.py`, `mcp/watch_tools.py`). The reminder informs;
nothing is archived by it.

Not for one that still works or waits for something, is pinned or archived, or that the owner took over: typed into,
started afresh, brought back from Archived or handed a Todo item. Two records tell of the owner: the audit log (what
they did from a device) and the conversation (a prompt without muxtower's head: the terminal's and the agent's own apps'
too). Each counts only when it goes back to the session's start: what is kept of a conversation is cut, and moves to a
new log on a /clear. In doubt, no reminder."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Protocol

from muxtower.runtimes.models import AgentState
from muxtower.sessions.marks import SessionMarks
from muxtower.sessions.models import Conversation, ConversationItem, ConversationItemKind, ItemStatus, Session

logger = logging.getLogger("muxtower.watches")

ITEMS = 2000  # as many as any source keeps, in one read
# From a session's start to its first prompt: long enough for an agent to load, too short for much to come before it.
FIRST_PROMPT = timedelta(minutes=5)
CLOCKS = timedelta(seconds=10)  # a prompt can be written this much before its session is recorded


class Reminder(Enum):
    SAY = "say"
    LATER = "later"  # not now: it works, waits, or could not be read
    NEVER = "never"  # not its starter's to archive, or not known to be: it stays so


class OwnerLog(Protocol):
    def reaches_start(self, session_id: str) -> bool: ...
    def owner_used(self, session_id: str) -> bool: ...


class ArchiveReminder:
    def __init__(
        self, marks: SessionMarks, log: OwnerLog, read: Callable[[str, int, int], Conversation],
        tasks_wait: Callable[[str], bool],
    ) -> None:  # fmt: skip
        self.marks, self.log, self.read, self.tasks_wait = marks, log, read, tasks_wait

    def __call__(self, starter: str, session: Session) -> Reminder:
        """Blocking: the conversation, read last and once, can be on another machine. Never raises: what is told with it
        goes out all the same."""
        try:
            return self._look(starter, session)
        except Exception as exc:  # noqa: BLE001 - said without the reminder
            logger.info("no archive reminder for %s: it could not be looked at (%s)", session.id, exc)
            return Reminder.LATER

    def _look(self, starter: str, session: Session) -> Reminder:
        marks = self.marks.get(session.id)
        if marks.started_by != starter:
            return Reminder.NEVER
        if marks.pinned or not _done(session) or self.tasks_wait(session.id):
            return Reminder.LATER
        if not self.log.reaches_start(session.id) or self.log.owner_used(session.id):
            return Reminder.NEVER
        items = self.read(session.id, 0, ITEMS).items
        if not items:
            return Reminder.LATER  # its log lags behind
        if not _only_agents(items, starter, session.created_at):
            return Reminder.NEVER
        return Reminder.LATER if _asks(items) else Reminder.SAY


def _done(s: Session) -> bool:
    """Idle, with nothing it waits for, and an agent may archive it."""
    waits = s.needs_you or s.pending or s.held_inputs or s.unsent or s.fresh_start or s.background_tasks
    ended = s.archived_at or s.interrupted_at or s.offline or s.terminal_closed
    asks = s.summary is not None and s.summary.needs
    return s.state is AgentState.IDLE and s.capabilities.archive and not (waits or ended or asks)


def _only_agents(items: list[ConversationItem], starter: str, created: datetime) -> bool:
    """It opens with its first prompt (its starter's, as it started: one cut opens with any item), and no prompt is the
    owner's."""
    if any(i.kind == ConversationItemKind.PROMPT and i.team is None for i in items):
        return False
    first = items[0]
    if first.team is None or first.team.session_id != starter or first.at is None:
        return False
    return -CLOCKS <= _utc(first.at) - _utc(created) <= FIRST_PROMPT


def _utc(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _asks(items: list[ConversationItem]) -> bool:
    step = next((i for i in reversed(items) if i.kind == ConversationItemKind.NEXT_STEP), None)
    return step is not None and step.status == ItemStatus.PENDING
