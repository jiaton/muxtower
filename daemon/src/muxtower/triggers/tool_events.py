"""What an agent names as it makes a trigger that goes off by what sessions do (`create_trigger`'s `when_session` and
`on`): whose doing, and which. Named one by one they are those `watch_session` takes from it, by the same check, and no
wider right than that; only lasting. Any session of a project is for the owner to approve (`tools.py`)."""

from collections.abc import Callable, Iterable

from muxtower.errors import Invalid, NotFound
from muxtower.nodes.source import SEPARATOR
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.models import Session
from muxtower.sessions.watches import watchable
from muxtower.teams.service import Member
from muxtower.triggers.session_events import MAX_NAMED, SessionEvent, SessionEvents

PROJECT = "project:"
# In few words: every agent carries them.
EVENT_FIELDS = {
    "when_session": {
        "anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "string"}],
        "description": "session ids, or project:<name> for any of it (the owner approves)",
    },
    "on": {
        "type": "array",
        "items": {"enum": [e.value for e in SessionEvent]},
        "description": "default finished",
    },
}


def _named(directory: SessionDirectory, me: Session, given: str) -> Session:
    """An agent of a joined computer knows the sessions there by that computer's own ids: looked for there first."""
    computer, _, its_own = me.id.partition(SEPARATOR)
    there = f"{computer}{SEPARATOR}{given}"
    try:
        found = watchable(directory, me.id, there if its_own and directory.find(there) is not None else given)
    except NotFound as exc:
        raise NotFound(f"no session {given!r}: `when_session` takes ids, no roles (list_sessions shows them)") from exc
    if found.archived_at is not None:
        raise Invalid(f"{found.name} is archived: it does nothing more")
    return found


def _project(name: str, members: Iterable[Member]) -> str:
    """As it is written. Not a folder's name, which sessions that have nothing to do with each other can share."""
    wanted = " ".join(name.split()).lower()
    for m in members:
        if m.project_source != "folder" and m.project.lower() == wanted:
            return m.project
    raise NotFound(f"no session is in a project {name.strip()!r} (list_sessions shows each one's)")


def asked_for(
    given: list[str] | str, on: list[SessionEvent] | None, me: Session, directory: SessionDirectory,
    members: Callable[[], Iterable[Member]],
) -> SessionEvents:  # fmt: skip
    names = [n.strip() for n in ([given] if isinstance(given, str) else given)]
    if not names or not all(names):
        raise Invalid("`when_session` names no session: give their ids, or project:<name>")
    does = [SessionEvent.FINISHED] if on is None else on
    if not does:
        raise Invalid(f"`on` is empty: give any of {', '.join(SessionEvent)}, or leave it out")
    if any(n.lower().startswith(PROJECT) for n in names):
        if len(names) > 1:
            raise Invalid("`when_session` is session ids, or one project:<name>: not both, nor two projects")
        return SessionEvents(project=_project(names[0][len(PROJECT) :], members()), on=does)
    if len(names) > MAX_NAMED:
        raise Invalid(f"`when_session` names {MAX_NAMED} sessions at most")
    return SessionEvents(sessions=[_named(directory, me, n).id for n in names], on=does)
