"""Which question the owner may skip to send a held message in its place (`SessionDirectory.send_held`, its
`skip_question`): decided here alone, for what the app is told (`PendingAction.can_skip`) and again right before the
key."""

from typing import TYPE_CHECKING

from muxtower.runtimes.models import AgentState
from muxtower.sessions.live import Effective, LiveSession

if TYPE_CHECKING:
    from muxtower.runtimes.spec import Runtime

SKIPPED = "The question was skipped; the message still waits for you."
OTHER_PROMPT = "that question is not the one waiting now: nothing was pressed"
JUST_ANSWERED = "keys were just sent to it: nothing more was pressed, try again in a moment"
NOT_FOR_SKIPPING = "this message cannot take the place of a question: nothing was pressed"
JUST_ANSWERED_SECONDS = 2.0  # how long an answered dialog may still be drawn, where another Escape would do more


def skippable(runtime: "Runtime", live: LiveSession, now: Effective) -> bool:
    """A question of the agent's own, of one step or several, told by its hook (so it has an id) and named by the
    screen, in a plain pane. Not one to tick, which the screen knows only as some dialog."""
    pending = now.pending
    if pending is None or pending.state != AgentState.NEEDS_ANSWER or pending.request_id is None:
        return False
    if live.linked or live.shared or runtime.config.linked_thread:  # its agent's server takes its messages
        return False
    if pending.kind or pending.takes_text or pending.login:
        return False
    if not pending.questions or (len(pending.questions) == 1 and pending.questions[0].multi_select):
        return False
    return runtime.skips(now.matched_rule)
