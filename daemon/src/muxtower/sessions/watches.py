"""Watching a session from another session (MCP `watch_session` by any session but the concierge, which has
its own): the watcher is told, as a `[muxtower event #N · time]` line like the concierge's, when the watched
session finishes a turn, starts needing the owner, or ends. Events wait while the watcher shows a prompt
(typing then would answer it), like a task, and a while (HOLD_SECONDS) for a turn of its own to end; a
watcher that ended or was archived watches nothing more.

Kept over a restart (`watch_store.py`): who watches whom, what each was last told, and its events. An event and the mark
it comes from are written in one transaction, so that a stop in between neither loses nor doubles one. A session or a
watcher that is not listed is waited for (`missing.py`) before it counts as ended."""

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, Any

from muxtower.concierge.events import Event, render, tell
from muxtower.errors import Conflict, Invalid, box_not_known
from muxtower.infra.bus import EventBus
from muxtower.runtimes.models import AgentState
from muxtower.sessions.archive_reminder import Reminder
from muxtower.sessions.directory import SessionDirectory, by_remote_control
from muxtower.sessions.faults import Faults
from muxtower.sessions.finished import Mark, Turns
from muxtower.sessions.missing import Missing
from muxtower.sessions.models import Session
from muxtower.sessions.unseen import Unseen
from muxtower.sessions.watch_store import Told, Watched, Watcher, WatchStore, dump
from muxtower.terminal.models import Sender, SendInput

if TYPE_CHECKING:
    from muxtower.teams.releases import Releases

logger = logging.getLogger("muxtower.watches")

SETTLE_SECONDS = 1.0
HOLD_SECONDS = 120.0  # how long events wait for one that works before they are typed in for its agent to queue
LOOK_AGAIN_SECONDS = 30.0  # for a reply whose turn has no evidence yet (`finished.py`), when nothing else changes
SEND_AT_MOST = 20  # events in one message,
SEND_CHARS = 15_000  # and characters: well under what one takes (`MAX_TEXT`). The rest goes with the next


def send_event(directory: SessionDirectory, releases: "Releases | None", to: Session, text: str) -> bool:
    """Blocking. Typed in, once its screen, looked at right before, shows no dialog: one can be up that no hook told
    of and no capture has seen yet. To a session whose last turn failed, only as the one message that is due to it
    (`teams/releases.py`). False: not now."""
    body = SendInput(text=text, enter=True)
    if to.state != AgentState.ERROR:
        if by_remote_control(to):
            directory.send_input(to.id, body, sender=Sender.TEAM)
            return True
        return directory.send_if_no_dialog(to.id, body)
    return releases is not None and releases.through(
        to, lambda: directory.send_if_no_dialog(to.id, body.model_copy(update={"after_error": True}))
    )


def _fitting(waiting: list[Told]) -> list[Told]:
    """The first of them, as many as go in one message: one at least."""
    size = 0
    for n, t in enumerate(waiting):
        size += len(t.line) + len(" | ")
        if n == SEND_AT_MOST or (n and size > SEND_CHARS):
            return waiting[:n]
    return waiting


def watchable(directory: SessionDirectory, watcher: str, session_id: str) -> Session:
    """The session an agent may hear of: any that is known, but not itself. Asked for a trigger of its own that goes by
    what sessions do as well (`triggers/tool_events.py`)."""
    if watcher == session_id:
        raise Invalid("a session does not watch itself")
    return directory.get(session_id)


class SessionWatches:
    def __init__(self, directory: SessionDirectory, store: WatchStore) -> None:
        self.directory = directory
        self.store = store
        self.turns = Turns(directory)
        self.missing = Missing()
        self.releases: Releases | None = None  # when one whose last turn failed is told (set by the app)
        self.faults = Faults(logger)
        self.unseen = Unseen()  # watchers whose events wait for an input box that is not seen
        self.box_unseen: Callable[[str], None] = lambda _: None  # the owner told of one: set by the app (a push)
        # Whether a watcher is reminded that it started this session (`archive_reminder.py`): set by the app.
        self.reminder: Callable[[str, Session], Reminder] = lambda _watcher, _session: Reminder.NEVER
        self._lock = threading.Lock()  # taken inside a transaction of the store, never around one
        self._watchers: dict[str, Watcher] = store.load()

    def watch(self, watcher: str, session_id: str) -> Session:
        session = watchable(self.directory, watcher, session_id)
        mark = self.turns.baseline(session)
        watched = Watched(session.name, mark, kept=dump(mark))
        with self.store.transaction(), self._lock:
            self.store.keep(watcher, session.id, watched.name, dump(mark), watched.may_remind)
            self._watchers.setdefault(watcher, Watcher()).watched[session.id] = watched
        return session

    def unwatch(self, watcher: str, session_id: str) -> bool:
        """Whether it was watched here."""
        with self.store.transaction(), self._lock:
            self.store.drop(watcher, session_id)
            w = self._watchers.get(watcher)
            return bool(w and w.watched.pop(session_id, None))

    def forget(self, watcher: str) -> None:
        with self.store.transaction(), self._lock:
            self.store.forget(watcher)
            self._watchers.pop(watcher, None)

    def recorded(self, watcher: str, after: int, limit: int = 50) -> list[Told]:
        with self._lock:
            w = self._watchers.get(watcher)
            return [t for t in (w.events if w else []) if t.number > after][:limit]

    def _event(self, session_id: str, watched: Watched, kind: str, session: Session | None = None) -> Event:
        """Its number comes as it is written down."""
        name = session.name if session else watched.name
        return Event(
            number=0, at=datetime.now().astimezone(), session_id=session_id, name=name,
            watched_as=watched.name if watched.name != name else None, kind=kind,
        )  # fmt: skip

    def updates(self) -> None:
        """Blocking. An event for each watched session that finished a turn, started needing the owner, or
        ended. One that raises stays as it was and the others go on: no restart would end it, as it is kept."""
        with self._lock:
            watchers = [(k, w, list(w.watched.items())) for k, w in self._watchers.items()]
        for watcher_id, w, all_watched in watchers:
            for session_id, watched in all_watched:
                try:
                    self._look(watcher_id, w, session_id, watched)
                except Exception as exc:  # noqa: BLE001 - logged, once
                    self.faults.say(f"{watcher_id}'s watch of {session_id}", exc)

    def _look(self, watcher_id: str, w: Watcher, session_id: str, watched: Watched) -> None:
        session = self.directory.find(session_id)
        if self.missing.gone(session_id, session) or (session is not None and session.archived_at):
            self._keep(watcher_id, w, session_id, watched, None, self._event(session_id, watched, "ended"))
            return
        if session is None:
            if watched.mark is not None:
                watched.mark.held = True  # looked at again: no change may tell when its time is over
            return
        if watched.mark is None:
            self._keep(watcher_id, w, session_id, watched, self.turns.baseline(session), None)
            return
        mark = replace(watched.mark, told=replace(watched.mark.told))  # as it is, until the new one is written down
        news = self.turns.news(session, mark)
        if news is None:
            self._keep(watcher_id, w, session_id, watched, mark, None)
            return
        event, may_remind = tell(self._event(session_id, watched, news.kind, session), session, news), True
        if news.kind == "finished" and watched.may_remind:
            reminder = self.reminder(watcher_id, session)
            event.archive_hint = reminder is Reminder.SAY
            may_remind = reminder is Reminder.LATER
        self._keep(watcher_id, w, session_id, watched, mark, event, watched.may_remind and may_remind)

    def _keep(
        self, watcher_id: str, w: Watcher, session_id: str, watched: Watched, mark: Mark | None, event: Event | None,
        may_remind: bool | None = None,
    ) -> None:  # fmt: skip
        """What was seen of it, with the event that came of it, written down together and only then taken as so. `mark`
        None: it ended. Not one that is watched no more, or anew, by now."""
        may_remind = watched.may_remind if may_remind is None else may_remind
        as_text, told = dump(mark) if mark is not None else None, None
        if event is not None or as_text != watched.kept:  # most looks find nothing
            with self.store.transaction():
                with self._lock:
                    if self._watchers.get(watcher_id) is not w or w.watched.get(session_id) is not watched:
                        return
                if as_text is None:
                    self.store.drop(watcher_id, session_id)
                else:
                    self.store.keep(watcher_id, session_id, watched.name, as_text, may_remind)
                if event is not None:
                    event.number = self.store.next_number()
                    told = Told(event.number, render(event))
                    self.store.add(watcher_id, told.number, event.at, told.line)
        with self._lock:
            watched.mark, watched.kept, watched.may_remind = mark, as_text, may_remind
            if told is not None:
                w.events.append(told)
            if mark is None and w.watched.get(session_id) is watched:
                del w.watched[session_id]

    @property
    def _holding(self) -> bool:
        with self._lock:
            return any(
                any(watched.mark is None or watched.mark.held for watched in w.watched.values())
                or any(not t.delivered for t in w.events)
                for w in self._watchers.values()
            )

    def waits_for(self, watcher: str) -> bool:
        """Whether events wait to be told to it."""
        with self._lock:
            w = self._watchers.get(watcher)
            return w is not None and any(not t.delivered for t in w.events)

    def deliver(self) -> None:
        """Blocking. Each watcher's untold events as one message (the oldest that fit in one, the rest next time), once
        it shows no prompt and is not in the middle of its turn (that at most HOLD_SECONDS: one that works on and on is
        told too); a watcher that ended or was archived is forgotten. One that raises does not stop the others."""
        with self._lock:
            watchers = dict(self._watchers)
        for watcher_id, w in watchers.items():
            try:
                self._deliver_to(watcher_id, w)
            except Exception as exc:  # noqa: BLE001 - logged, once
                self.faults.say(f"telling {watcher_id}", exc)

    def _deliver_to(self, watcher_id: str, w: Watcher) -> None:
        waiting = _fitting([t for t in w.events if not t.delivered])
        watcher = self.directory.find(watcher_id)
        if self.missing.gone(watcher_id, watcher) or (watcher is not None and watcher.archived_at):
            self.forget(watcher_id)
            return
        if watcher is None:
            return
        if not waiting:
            w.held_since = None
            return
        if w.held_since is None:
            w.held_since = time.monotonic()
        if watcher.on_prompt or watcher.offline:
            return
        if watcher.state == AgentState.BUSY and time.monotonic() - w.held_since < HOLD_SECONDS:
            return
        # Never so (its lines quote a session's words on one line), but each is checked as any relay's text
        # is: one refused is dropped with those before it, logged; the ones after it go next time.
        refused = None
        for i, t in enumerate(waiting):
            try:
                self.directory.refuse_unowned_text(watcher, t.line)
            except Conflict as exc:
                refused = i
                logger.warning("events not typed into %s: %s", watcher_id, exc)
                break
        if refused is not None:
            self._delivered(waiting[: refused + 1])
            return
        text = ("\n" if watcher.remote_id else " | ").join(t.line for t in waiting)[:SEND_CHARS]
        try:
            if not send_event(self.directory, self.releases, watcher, text):
                return
        except Exception as exc:  # noqa: BLE001 - tried again on the next change
            self.unseen.look(watcher_id, seen=not box_not_known(exc))
            if self.unseen.due(watcher_id):
                self.box_unseen(watcher_id)
            if box_not_known(exc):
                return  # logged where it was looked at, once
            logger.warning("could not tell %s about the sessions it watches: %s", watcher_id, exc)
            return
        self.unseen.look(watcher_id, seen=True)
        w.held_since = None
        self._delivered(waiting)

    def _delivered(self, events: list[Told]) -> None:
        for t in events:  # first: should it not be written down, they are not typed again before a restart
            t.delivered = True
        self.store.delivered(t.number for t in events)

    async def run_loop(self, bus: EventBus) -> None:
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("sessions", queue)
        bus.subscribe("attention:*", queue)
        while True:
            try:
                await asyncio.wait_for(queue.get(), LOOK_AGAIN_SECONDS if self._holding else None)
            except TimeoutError:
                pass
            await asyncio.sleep(SETTLE_SECONDS)
            while not queue.empty():
                queue.get_nowait()
            try:
                await asyncio.to_thread(self.updates)
                await asyncio.to_thread(self.deliver)
            except Exception:
                logger.exception("could not tell watchers")
