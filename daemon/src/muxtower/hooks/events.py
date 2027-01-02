"""What an agent's hooks say, in one vocabulary, and the state it means (pure).

Every harness with hooks muxtower knows names its events the way Claude Code does (Codex copied them),
so that is the vocabulary: a harness (`ports.HookHarness`) reads its own payload into a `HookEvent`,
and `apply_event` turns it into the session's hook state. Fields a harness does not send stay empty."""

import time
from dataclasses import dataclass
from enum import Enum, auto
from typing import Any

from pydantic import BaseModel, ConfigDict

from muxtower.agent_text import call_id, describe_request, describe_tool_input, questions_id, questions_of, truncate
from muxtower.runtimes.models import AgentState
from muxtower.sessions.live import HookState

SESSION_HEADER = "X-Muxtower-Session"


class HookResult(Enum):
    GUARD_CHANGED = auto()
    APPLIED = auto()
    ATTENTION = auto()


class HookEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    hook_event_name: str
    tool_name: str | None = None
    tool_input: Any = None
    notification_type: str | None = None
    message: str | None = None
    last_assistant_message: str | None = None
    transcript_path: str | None = None  # where the agent writes its transcript now (Claude Code)
    session_id: str | None = None  # the agent's own id of its conversation (Claude Code, Codex)
    source: str | None = None  # SessionStart: why it started ("startup", "resume", "clear", "compact")

    @property
    def prompt_text(self) -> str | None:
        """UserPromptSubmit: the prompt that went in, when the agent says it (Claude Code, Codex)."""
        said = (self.model_extra or {}).get("prompt")
        return said if isinstance(said, str) else None

    @property
    def mode_word(self) -> str | None:
        """The permission mode the agent says it is in now, in its own word (`HookHarness.still_in` says what it
        means). None: not said, or said of a subagent (`agent_id`), which has a mode of its own."""
        extra = self.model_extra or {}
        said = extra.get("permission_mode")
        return said if isinstance(said, str) and said and not extra.get("agent_id") else None


@dataclass(frozen=True)
class AskingTools:
    """Tools whose call is the agent asking the owner, not working."""

    questions: frozenset[str] = frozenset()
    plans: frozenset[str] = frozenset()


NOTHING_ASKS = AskingTools()


def apply_event(previous: HookState | None, event: HookEvent, asking: AskingTools = NOTHING_ASKS) -> HookState | None:
    """Next hook state for a session after `event`; None means "no hook opinion" (session ended)."""
    now = time.monotonic()
    last_message = previous.last_message if previous else None
    replied_at = previous.replied_at if previous else None
    name = event.hook_event_name

    def state(s: AgentState, tool: str | None = None, detail: str | None = None) -> HookState:
        return HookState(state=s, at=now, tool_name=tool, detail=detail, last_message=last_message,
                         replied_at=replied_at)  # fmt: skip

    def asks(s: AgentState) -> HookState:
        own = event.tool_name in asking.questions or event.tool_name in asking.plans
        detail, left_out = describe_request(event.tool_name, event.tool_input, own)
        asked = state(s, event.tool_name, detail)
        asked.request_id = call_id(event.tool_name, event.tool_input)
        asked.detail_left_out = left_out
        short = describe_tool_input(event.tool_input)
        asked.gist = short if short != detail else None
        return asked

    def notice(s: AgentState) -> HookState:
        told = state(s, detail=event.message)
        told.detail_is_notice = True if event.message else None
        return told

    if name == "SessionEnd":
        return None
    # Asking the owner is a tool call too: in a permission mode that asks first, its PermissionRequest
    # follows the PreToolUse, and is still the question (or the plan), not a permission.
    if name in ("PreToolUse", "PermissionRequest") and event.tool_name in asking.questions:
        asked = asks(AgentState.NEEDS_ANSWER)
        asked.questions = questions_of(event.tool_input)
        asked.request_id = questions_id(asked.questions) or asked.request_id
        return asked
    if name == "PermissionRequest" and event.tool_name in asking.plans:
        return asks(AgentState.PLAN_REVIEW)
    if name == "PermissionRequest":
        asked = asks(AgentState.NEEDS_PERMISSION)
        said = event.tool_input.get("description") if isinstance(event.tool_input, dict) else None
        asked.description = said if isinstance(said, str) else None
        return asked
    if name == "PreToolUse" and event.tool_name in asking.plans:
        return asks(AgentState.PLAN_REVIEW)
    if name == "Notification":
        kind = event.notification_type
        asking_already = (AgentState.NEEDS_PERMISSION, AgentState.NEEDS_ANSWER, AgentState.PLAN_REVIEW)
        if kind == "permission_prompt":
            if previous is not None and previous.state in asking_already:
                return previous  # keep what the tool call said (a question's questions, too)
            return notice(AgentState.NEEDS_PERMISSION)
        if kind in ("elicitation_dialog", "agent_needs_input"):
            if previous is not None and previous.state == AgentState.NEEDS_ANSWER:
                return previous
            return notice(AgentState.NEEDS_ANSWER)
        if kind == "idle_prompt":
            # Waiting for input for a while: news only after a prompt that went unreported. Already idle, it
            # keeps when it became so, or it would read as newer than a dialog shown since (`live.py`). A prompt
            # the agent asked stays asked: it waits for that answer too (the screen tells when it is over).
            if previous is not None and previous.state in (AgentState.IDLE, *asking_already):
                return previous
            return state(AgentState.IDLE)
        return previous
    if name == "Stop":
        if event.last_assistant_message:
            last_message, replied_at = truncate(event.last_assistant_message), time.time()
        return state(AgentState.IDLE)
    if name == "StopFailure" and (event.model_extra or {}).get("agent_id"):
        return previous  # a subagent's: the main turn goes on
    if name == "StopFailure":
        return state(AgentState.ERROR, detail=event.message)
    if name in ("SessionStart", "Interrupt"):  # Interrupt: the owner stopped the turn (Codex)
        return state(AgentState.IDLE)
    # UserPromptSubmit, PreToolUse, PostToolUse(Failure), PermissionDenied: the agent is working.
    return state(AgentState.BUSY)
