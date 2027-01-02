"""Whose doing each trigger goes by as things are now (`Trigger.watched`), and which others it goes round with
(`round_with`): what one does sets off the next, until it comes back. Worked out for a reading of the triggers, the
sessions read once for all of them, with the eyes of what sets them off (`events.py`); never while sessions are
decorated, since it lists them."""

from collections.abc import Callable, Collection
from dataclasses import dataclass

from muxtower.nodes.source import SEPARATOR
from muxtower.sessions.models import Session
from muxtower.teams.service import Member
from muxtower.triggers.aim import aimed, target
from muxtower.triggers.events import Finder
from muxtower.triggers.models import (
    Action,
    DeliverAction,
    StartAction,
    Started,
    Trigger,
    TriggerCheck,
    TriggerChecked,
)
from muxtower.triggers.planning import names_itself
from muxtower.triggers.session_events import SHOWN_FIRST, SessionEvents, Watched, WatchedSession, WatchedThere

NEW = ""  # the id of one that is not saved yet


@dataclass(frozen=True)
class Link:
    """One trigger in the circle: what it wakes, and what wakes it."""

    id: str
    name: str
    wakes: str | None  # the session it goes to now
    starts_in: str | None  # the project of its new sessions
    watches: frozenset[str]
    project: str | None


def _plain(project: str | None) -> str | None:
    return " ".join(project.split()).lower() if project else None


def _by_events(trigger: Trigger) -> SessionEvents | None:
    return trigger.plan.events if trigger.plan is not None else None


def _goes_off(trigger: Trigger) -> bool:
    over = trigger.plan is None or trigger.plan.ended is not None
    return trigger.enabled and not over and trigger.approval.state in ("approved", "not_needed")


def _sets_off(one: Link, other: Link) -> bool:
    if one.starts_in is not None and one.starts_in == other.project:
        return True
    return one.wakes is not None and one.wakes in other.watches


def round_with(start: Link, others: Collection[Link]) -> list[str]:
    """The names of the others on the shortest way back to it, in their order; none: there is no way back. `others` may
    have it too, as it was before a change that is not saved yet: it is told by its id, and left out."""
    ways, seen = [[start]], {start.id}
    while ways:
        following = []
        for way in ways:
            if len(way) > 1 and _sets_off(way[-1], start):
                return [link.name for link in way[1:]]
            for other in others:
                if other.id not in seen and _sets_off(way[-1], other):
                    seen.add(other.id)
                    following.append([*way, other])
        ways = following
    return []


class Around:
    def __init__(self, finder: Finder, here: str) -> None:
        self.finder, self.tasks, self.here = finder, finder.tasks, here
        self.new: Callable[[StartAction], Started] | None = None  # what new sessions run in; set by the app

    def told(self, triggers: list[Trigger], whole: bool = False) -> list[Trigger]:
        """Blocking. Each with the session it is aimed at, whose doing sets it off and whom it goes round with. `whole`:
        these are all there are, so that no other is read."""
        if not any(_by_events(t) for t in triggers):
            return aimed(triggers, self.tasks, self.new)
        sessions = self.finder.directory.list()
        everyone = self.tasks.teams.members(sessions)
        found = aimed(triggers, self.tasks, self.new, everyone)
        links = self._links(found, everyone)
        known = {t.id for t in found}
        rest = [] if whole else self.finder.store.all()
        more = [t for t in rest if t.id not in known and _by_events(t)]
        circle = [k for k in (*links, *self._links(aimed(more, self.tasks, None, everyone), everyone)) if k is not None]
        listed = {s.id: s for s in sessions}
        return [
            t if link is None and _by_events(t) is None else t.model_copy(update={
                "watched": self._watched(t, listed, everyone),
                "round_with": [] if link is None else round_with(link, circle),
            })
            for t, link in zip(found, links, strict=True)
        ]  # fmt: skip

    def check(self, asked: TriggerCheck) -> TriggerChecked:
        """Blocking. What one that is not saved yet would come to."""
        kept = [t for t in self.finder.store.all() if _by_events(t)]
        everyone = self.tasks.teams.members()
        to = asked.action.to if isinstance(asked.action, DeliverAction) else None
        goes_to = target(to, self.tasks, everyone)[0] if to is not None else None
        own = self._own(asked.id, asked.action, goes_to)
        link = self._link(asked.id or NEW, NEW, asked.action, goes_to, asked.events, own, everyone)
        circle = [k for k in self._links(aimed(kept, self.tasks, None, everyone), everyone) if k is not None]
        return TriggerChecked(round_with=round_with(link, circle), itself=names_itself(asked.action, asked.events))

    def watched(self, trigger: Trigger) -> list[WatchedThere]:
        """Blocking. Every session it goes by: all that `Watched.count` counts, in the same order."""
        if (events := _by_events(trigger)) is None:
            return []
        sessions = self.finder.directory.list()
        listed, everyone = {s.id: s for s in sessions}, self.tasks.teams.members(sessions)
        found = aimed([trigger], self.tasks, None, everyone)[0]
        return [
            WatchedThere(session_id=w.session_id, name=w.name, gone=w.gone, machine=self._machine(w.session_id, listed))
            for w in self._those(found, events, listed, everyone)
        ]

    # --- one trigger -----------------------------------------------------------------------------------

    def _own(self, trigger_id: str | None, action: Action, goes_to: str | None) -> frozenset[str]:
        """The sessions whose doing is its own, as `Finder.own`: whom it is aimed at is known here."""
        if isinstance(action, StartAction) and trigger_id:
            return frozenset(r.session_id for r in self.finder.runs.made(trigger_id) if r.session_id)
        if isinstance(action, DeliverAction):
            return frozenset(s for s in (action.to, goes_to) if s)
        return frozenset()

    def _means(self, events: SessionEvents, everyone: list[Member]) -> frozenset[str]:
        return frozenset(events.sessions or self.finder.of_project(events.project or "", everyone))

    def _link(
        self, trigger_id: str, name: str, action: Action, goes_to: str | None, events: SessionEvents,
        own: frozenset[str], everyone: list[Member],
    ) -> Link:  # fmt: skip
        starts = _plain(action.project) if isinstance(action, StartAction) else None
        watches = self._means(events, everyone) - own
        return Link(trigger_id, name, goes_to, starts, watches, _plain(events.project))

    def _links(self, triggers: list[Trigger], everyone: list[Member]) -> list[Link | None]:
        """None: one that goes off by something else, or does not now."""
        found: list[Link | None] = []
        for t in triggers:
            events = _by_events(t)
            if events is None or not _goes_off(t):
                found.append(None)
                continue
            own = self._own(t.id, t.action, t.session_id)
            found.append(self._link(t.id, t.name, t.action, t.session_id, events, own, everyone))
        return found

    def _watched(self, trigger: Trigger, listed: dict[str, Session], everyone: list[Member]) -> Watched | None:
        if (events := _by_events(trigger)) is None:
            return None
        found = self._those(trigger, events, listed, everyone)
        return Watched(count=len(found), first=found[:SHOWN_FIRST])

    def _those(
        self, trigger: Trigger, events: SessionEvents, listed: dict[str, Session], everyone: list[Member]
    ) -> list[WatchedSession]:
        """Named one by one: all of them as they were named, also those gone. Of a project: by name."""
        own = self._own(trigger.id, trigger.action, trigger.session_id)
        if not events.sessions:
            there = [listed[sid] for sid in self._means(events, everyone) - own]
            there.sort(key=lambda s: (s.name.lower(), s.id))
            return [WatchedSession(session_id=s.id, name=s.name, gone=False) for s in there]
        known, here, found = self.finder.events.names(trigger.id), self.finder.here(), []
        for sid in events.sessions:
            if sid in own:
                continue
            session = listed.get(sid)
            name = session.name if session is not None else known.get(sid, sid)
            found.append(WatchedSession(session_id=sid, name=name, gone=self.finder.gone(sid, session, here)))
        return found

    def _machine(self, session_id: str, listed: dict[str, Session]) -> str:
        session = listed.get(session_id)
        if session is not None:
            return session.machine or session.node or self.here
        node, _, its_own = session_id.partition(SEPARATOR)
        return node if its_own else self.here
