"""Which session each trigger's target means now, by the rule its delivery goes by (`TaskService.receiver`). Worked out
for a reading of the triggers, the sessions read once for all of them; never while sessions are decorated, since it
lists them."""

from collections.abc import Callable

from muxtower.errors import Conflict, Invalid, NotFound
from muxtower.nodes.source import SEPARATOR
from muxtower.teams.service import Member
from muxtower.teams.tasks import TaskService
from muxtower.triggers.models import DeliverAction, NoSession, StartAction, Started, Trigger
from muxtower.triggers.modes import StartModes


def started(
    action: StartAction, modes: StartModes, node_of: Callable[[str | None], str | None], here: str,
    folder: Callable[[], str], lacks: Callable[[str | None, str, str | None], bool],
) -> Started:  # fmt: skip
    """What its new sessions run in. `node_of`: the node a machine's name means (None: this daemon, named `here`, whose
    default `folder` is known). One for events from outside has no mode of its own: the setting's, as it is now."""
    try:
        node = node_of(action.machine)
    except Invalid:  # there is none of that name (any more)
        node = action.machine
    mode = action.permission_mode or modes.of(action.runtime).mode
    return Started(
        machine=node or here, folder=action.cwd or (folder() if node is None else None), mode=mode,
        mode_label=modes.label(action.runtime, mode), above_default=modes.above_default(action.runtime, mode),
        mode_there=modes.has(action.runtime, mode) and not lacks(action.machine, action.runtime, mode),
    )  # fmt: skip


def aimed(
    triggers: list[Trigger], tasks: TaskService, new: Callable[[StartAction], Started] | None = None,
    everyone: list[Member] | None = None,
) -> list[Trigger]:  # fmt: skip
    """Blocking. Each with the session it is aimed at, or why there is none; or with what it starts (`new`).
    `everyone`: as the caller has just read them."""
    if new is not None:
        triggers = [
            t.model_copy(update={"started": new(t.action)}) if isinstance(t.action, StartAction) else t
            for t in triggers
        ]
    if not any(isinstance(t.action, DeliverAction) for t in triggers):
        return triggers
    everyone = tasks.teams.members() if everyone is None else everyone
    return [_aimed(t, tasks, everyone) for t in triggers]


def _aimed(trigger: Trigger, tasks: TaskService, everyone: list[Member]) -> Trigger:
    if not isinstance(trigger.action, DeliverAction):
        return trigger
    session_id, why = target(trigger.action.to, tasks, everyone)
    return trigger.model_copy(update={"session_id": session_id, "no_session": why})


def target(to: str, tasks: TaskService, everyone: list[Member]) -> tuple[str | None, NoSession | None]:
    """The session it means now, or why it means none."""
    try:
        session = tasks.receiver(to, None, everyone).session
    except Conflict:
        return None, "several"
    except NotFound:
        # A session of a node's, or one muxtower has known: gone. Any other word is a role nobody holds.
        return None, "gone" if SEPARATOR in to or tasks.teams.kept(to) is not None else "nobody"
    return (None, "archived") if session.archived_at is not None else (session.id, None)
