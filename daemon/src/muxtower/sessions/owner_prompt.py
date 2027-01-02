"""The owner-only prompt boundary at the pane. The tool's earlier look can go stale while it waits."""

import time

from muxtower.errors import Conflict, NotFound
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import ANSI, Runtime
from muxtower.sessions.live import Effective, LiveSession, ScreenState, merge
from muxtower.sessions.ports import SessionRecord
from muxtower.sessions.request_ids import with_id
from muxtower.sessions.service import SessionService

TRUST_PROMPT = "a trust prompt is the owner's to answer"
SIGN_IN = "a sign-in screen is the owner's to answer"
UNNAMED = "muxtower can't tell what this dialog is; the owner answers it"
UNREAD = "cannot verify the current prompt; nothing more was sent"


def check_prompt(record: SessionRecord, runtime: Runtime, screen: ScreenState, effective: Effective) -> None:
    """A hook can supersede a screen for display. Neither can authorize answering the other's protected prompt."""
    shown = screen.classification
    if AgentState.NEEDS_TRUST in (shown.state, effective.state):
        raise Conflict(TRUST_PROMPT)
    if record.login_terminal or shown.login or (effective.pending and effective.pending.login):
        raise Conflict(SIGN_IN)
    told = effective.state == AgentState.NEEDS_ANSWER and effective.pending and effective.pending.questions
    if shown.unsure or (not told and runtime.cannot_name(shown.rule)):
        raise Conflict(UNNAMED)


def effective_now(runtime: Runtime, screen: ScreenState, live: LiveSession) -> Effective:
    c = runtime.config
    found = merge(
        live.hook,
        screen,
        screen.since,
        c.busy_stale_seconds,
        c.busy_stale_hidden,
        failure=live.failure,
        turn_runs=live.turn_runs,
    )
    return with_id(live, found, screen)


def check_pane(sessions: SessionService, record: SessionRecord, runtime: Runtime | None) -> None:
    """Last look before a tool types, including after waiting for a box or a paste."""
    if runtime is None:
        raise Conflict(UNREAD)
    try:
        sessions.require_pane(record)
        captured = sessions.tmux.capture_sized(record.pane)
        if captured is None:
            raise Conflict(UNREAD)
        text, width, cursor = captured
        shown = runtime.classify(ANSI.sub("", text), width=width, cursor=cursor)
        screen = ScreenState(shown, text, since=time.monotonic())
        check_prompt(record, runtime, screen, effective_now(runtime, screen, sessions.live_of(record.id)))
    except NotFound as exc:  # the MCP router forwards a missing session to the hub
        raise Conflict(UNREAD) from exc
