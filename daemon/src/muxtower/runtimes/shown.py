"""Whether what a screen was read as is a dialog, for all that type at one."""

from muxtower.runtimes.models import PANEL, AgentState
from muxtower.runtimes.spec import Classification

PROMPT_STATES = frozenset(
    {AgentState.NEEDS_PERMISSION, AgentState.NEEDS_ANSWER, AgentState.NEEDS_TRUST, AgentState.PLAN_REVIEW}
)


def shown_is_dialog(shown: Classification | None) -> bool:
    """A dialog or the agent's own panel shows: what is typed would land in it (`PANEL`, e.g. a settings search)."""
    return shown is not None and (shown.state in PROMPT_STATES or shown.kind == PANEL)
