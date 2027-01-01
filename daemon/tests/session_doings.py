"""Sessions that do things, for tests of triggers that go by it: their turns, prompts and failures are set here and read
by the real finder. Made-up data only."""

from datetime import datetime, timedelta
from typing import Any

from muxtower.errors import Conflict
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import (
    Continues,
    Conversation,
    ConversationItem,
    ConversationItemKind,
    PendingAction,
    Session,
    TurnError,
)
from muxtower.triggers.event_loop import EventLoop
from tests.timers import Hub

PROMPT, REPLY = ConversationItemKind.PROMPT, ConversationItemKind.REPLY


class Doings:
    def __init__(self, hub: Hub) -> None:
        self.hub = hub
        self.loop: EventLoop = hub.app.state.trigger_events
        self.finder = self.loop.finder
        self.logs: dict[str, list[ConversationItem]] = {}
        self.unread: set[str] = set()  # whose conversation cannot be read now
        self.reading: set[str] = set()  # whose screen of a limit just hit is still being read
        directory = hub.app.state.directory
        find, listed = directory.find, directory.list

        def reads(session: Session) -> Session:
            able = session.capabilities.model_copy(update={"conversation": True})
            return session.model_copy(update={"capabilities": able})

        directory.find = lambda sid: (found := find(sid)) and reads(found)
        directory.list = lambda *a, **k: [reads(s) for s in listed(*a, **k)]
        directory.conversation = self._conversation
        self.hooks: dict[str, tuple[str, float]] = {}  # the turn end each was last reported with
        directory.replied = self.hooks.get
        directory.limit_read = lambda s: s.id not in self.reading
        self.finder.turns.clock = lambda: hub.clock

    def _conversation(self, session_id: str, after: int, limit: int, around: int | None = None) -> Conversation:
        if session_id in self.unread:
            raise Conflict("not now")
        log = self.logs.get(session_id, [])
        newer = [i for i in log if i.seq > after]
        items = newer[-limit:] if after == 0 else newer[:limit]
        return Conversation(session_id=session_id, items=items, latest_seq=log[-1].seq if log else 0, thread=session_id)

    def item(self, session_id: str, kind: ConversationItemKind, text: str) -> None:
        log = self.logs.setdefault(session_id, [])
        log.append(ConversationItem(seq=len(log) + 1, at=self.hub.clock, kind=kind, text=text))

    # --- what they do ---------------------------------------------------------------------------------

    def works(self, session_id: str, on: str = "go on") -> None:
        self.item(session_id, PROMPT, on)
        self.hub.says(session_id, state=AgentState.BUSY)

    def replies(self, session_id: str, text: str) -> None:
        self.item(session_id, REPLY, text)
        self.hub.says(session_id, state=AgentState.IDLE, last_message=text)

    def stops(self, session_id: str, text: str) -> None:
        """Its hook says that the turn ended; its log may not have it yet."""
        self.hooks[session_id] = (text, self.hub.clock.timestamp())
        self.hub.says(session_id, state=AgentState.IDLE, last_message=text)

    def finishes(self, session_id: str, text: str, on: str = "go on") -> None:
        """A whole turn."""
        self.works(session_id, on)
        self.later()
        self.replies(session_id, text)

    def asks(self, session_id: str) -> None:
        pending = PendingAction(state=AgentState.NEEDS_PERMISSION, tool_name="Bash", detail="make all")
        self.hub.says(session_id, state=AgentState.NEEDS_PERMISSION, pending=pending, needs_attention=True)

    def fails(self, session_id: str, continues: str | None = None, kind: str = "usage_limit") -> None:
        error = TurnError.model_validate({"kind": kind, "since": self.hub.clock})
        going = (
            Continues.model_validate({"state": continues, "by": "agent", "at": self.hub.clock}) if continues else None
        )
        pending = PendingAction(state=AgentState.ERROR, error=error)
        self.hub.says(session_id, state=AgentState.ERROR, pending=pending, continues=going, needs_attention=True)

    # --- the hub's looks -------------------------------------------------------------------------------

    def later(self, seconds: float = 2) -> datetime:
        self.hub.clock += timedelta(seconds=seconds)
        return self.hub.clock

    def look(self, seconds: float = 2) -> None:
        self.later(seconds)
        self.loop.look()

    def kept(self, trigger_id: str) -> list[tuple[str, str]]:
        """What no run has taken up: the session's name, and what it did."""
        return [(e.name, e.what) for e in self.hub.store.runs.events.waiting(trigger_id)]

    def told(self, trigger_id: str) -> str:
        """A round of the timers that sends one message, which goes in and ends; its text."""
        self.later()
        self.hub.engine.round()
        held = self.hub.held()
        assert len(held) == 1, held
        text: Any = held[0].text
        self.hub.over(trigger_id)
        return str(text)
