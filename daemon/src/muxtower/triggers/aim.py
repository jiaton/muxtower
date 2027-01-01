"""Which session each trigger's target means now, by the rule its delivery goes by (`TaskService.receiver`). Worked out
for a reading of the triggers, the sessions read once for all of them; never while sessions are decorated, since it
lists them."""

from muxtower.errors import Conflict, NotFound
from muxtower.nodes.source import SEPARATOR
from muxtower.teams.service import Member
from muxtower.teams.tasks import TaskService
from muxtower.triggers.models import DeliverAction, NoSession, Trigger


def aimed(triggers: list[Trigger], tasks: TaskService) -> list[Trigger]:
    """Blocking. Each with the session it is aimed at, or why there is none."""
    if not any(isinstance(t.action, DeliverAction) for t in triggers):
        return triggers
    everyone = tasks.teams.members()
    return [_aimed(t, tasks, everyone) for t in triggers]


def _aimed(trigger: Trigger, tasks: TaskService, everyone: list[Member]) -> Trigger:
    if not isinstance(trigger.action, DeliverAction):
        return trigger
    session_id, why = _target(trigger.action.to, tasks, everyone)
    return trigger.model_copy(update={"session_id": session_id, "no_session": why})


def _target(to: str, tasks: TaskService, everyone: list[Member]) -> tuple[str | None, NoSession | None]:
    try:
        session = tasks.receiver(to, None, everyone).session
    except Conflict:
        return None, "several"
    except NotFound:
        # A session of a node's, or one muxtower has known: gone. Any other word is a role nobody holds.
        return None, "gone" if SEPARATOR in to or tasks.teams.kept(to) is not None else "nobody"
    return (None, "archived") if session.archived_at is not None else (session.id, None)
