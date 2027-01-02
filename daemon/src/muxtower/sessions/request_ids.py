"""The id of what a session waits on (`PendingAction.request_id`): what an answer names, so that it goes to that prompt
alone. One way to make it, for what is shown and for the check on the very screen the key goes by.

A hook that tells of a tool call gives it (`agent_text.call_id`), a linked server its own. A dialog known by its screen
alone is named by its words, and keeps that id for as long as it shows, as `same_dialog` tells: resized, scrolled half
off, or hidden a moment behind another tool's report, it is the same one."""

import hashlib
import json
from dataclasses import dataclass, replace

from muxtower.agent_text import DETAIL_LIMIT
from muxtower.errors import Conflict, ConflictCode
from muxtower.runtimes.models import APPROVABLE_STATES
from muxtower.runtimes.spec import Classification
from muxtower.sessions.live import Effective, HookState, LiveSession, ScreenState, fuller, same_at_any_width
from muxtower.sessions.models import PendingAction, StateSource


@dataclass(frozen=True)
class Named:
    """The dialog on the screen and its id, with its fullest reading and the pane's columns in the last one."""

    id: str
    dialog: Classification
    width: int | None


def _digest(*said: object) -> str:
    return "s-" + hashlib.sha256(json.dumps(said).encode()).hexdigest()[:16]


def _squeezed(text: str | None) -> str:
    return "".join((text or "").split())


def told_id(pending: PendingAction) -> str:
    """An id for a prompt told without one: what it says, and its choices only when that is nothing."""
    about = _squeezed(pending.detail)
    labels = [] if about else [option.label for option in pending.options]
    return _digest(pending.state, pending.kind, pending.tool_name, pending.sender, about, labels)


def _shown_id(shown: Classification) -> str:
    about = "".join(shown.asks or ()) or _squeezed(shown.detail)
    labels = [] if about else [option.label for option in shown.options]
    return _digest(shown.state, shown.kind, shown.tool_name, shown.sender, about, labels)


def _dialog(screen: ScreenState | None) -> Classification | None:
    return screen.classification if screen and screen.classification.state in APPROVABLE_STATES else None


def _letters(text: str) -> str:
    return "".join(c for c in text if c.isalnum())


def contradicts(hook: HookState, shown: Classification) -> bool:
    """The dialog drawn is clearly not the one the hook told of (two tools asked at once, drawn in another order): both
    name the same tool, both whole, and what the hook's would run is nowhere in what is drawn. Anything less is none:
    a dialog draws a call in its own words (a path by its end, a long command shortened)."""
    if hook.questions or hook.state != shown.state or not hook.tool_name or hook.tool_name != shown.tool_name:
        return False
    if shown.part or shown.cut or not shown.asks or not shown.detail or "…" in shown.asks[0]:
        return False
    # By its one field, never by a whole input (`detail` of a tool not known): a dialog draws that its own way, the
    # fields in another order or written otherwise, and the right dialog would be taken for another.
    told = hook.gist or hook.detail
    if not told or len(told) > DETAIL_LIMIT or told[0] in "{[":  # a whole input
        return False
    one_word = len(told.split()) == 1
    asked = _letters(told.rsplit("/", 1)[-1] if one_word else told)
    return asked not in _letters(shown.asks[0])


def with_id(live: LiveSession, effective: Effective, screen: ScreenState | None) -> Effective:
    """`effective`, of `screen`, its prompt with an id. One a linked server or a hook gave stays, but where the screen
    clearly draws another: then what is drawn is told, as it is what a key would answer."""
    pending, shown = effective.pending, _dialog(screen)
    if pending is None or pending.state not in APPROVABLE_STATES or effective.source == StateSource.REMOTE:
        return effective
    if pending.request_id is not None:
        if live.hook is None or shown is None or not contradicts(live.hook, shown):
            return effective
        drawn = {"tool_name": shown.tool_name, "detail": shown.detail, "request_id": _shown_id(shown)}
        return replace(effective, pending=pending.model_copy(update=drawn))
    if shown is None or screen is None:
        found = told_id(pending)
    elif (known := live.named) and same_at_any_width(known.dialog, known.width, shown, screen.width):
        found = known.id
    else:
        found = _shown_id(shown)
    return replace(effective, pending=pending.model_copy(update={"request_id": found}))


def remember(live: LiveSession, effective: Effective) -> None:
    """Keeps the id of the dialog `live.screen` shows, which `effective` has just been given (`with_id`)."""
    screen, shown, known = live.screen, _dialog(live.screen), live.named
    if screen is None or shown is None:
        live.named = None
        return
    same = known is not None and same_at_any_width(known.dialog, known.width, shown, screen.width)
    fullest = fuller(known.dialog, shown) if known is not None and same else shown
    pending = effective.pending
    if pending is not None and pending.request_id is not None:
        live.named = Named(pending.request_id, fullest, screen.width)
    elif known is not None and same:  # hidden behind a hook's "working" for a moment
        live.named = replace(known, dialog=fullest, width=screen.width)
    else:
        live.named = None


class RequestChanged(Conflict):
    """An answer to a request that is not the one waiting: nothing was pressed. Its code crosses a node's link."""

    def __init__(self) -> None:
        super().__init__(
            "that request is not the one waiting now: nothing was pressed", code=ConflictCode.REQUEST_CHANGED
        )


def check_expected(pending: PendingAction | None, expected: str | None) -> None:
    """RequestChanged when an answer names a request (`expected`) and another waits, or none. One that names none, from
    a client older than the ids, is for whatever waits."""
    if expected is not None and (pending is None or pending.request_id != expected):
        raise RequestChanged()
