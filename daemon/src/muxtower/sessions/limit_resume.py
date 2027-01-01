"""One session resumed after its usage limit, on the computer it runs on: muxtower types one line, which is no one's
words, once the owner asked for that. The hub decides when, and keeps what came of it; here is only looked and typed,
and nothing is kept.

It looks and types under one hold of the session's input lock, and looks at all of it again each time: what the hub last
heard may be old. Once typed, its Enter is pressed only while the box shows the line alone (`terminal/service.py`).
`check_only` looks and types nothing. The answer says for certain that nothing was typed (`not_now`), that it went
(`sent`), or that it was typed and not sent (`unsent`). Where none of these is known, an error is raised that is none of
`errors.nothing_typed`."""

import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, cast, get_args

from pydantic import BaseModel

from muxtower.errors import AgentEnded, EnterWithheld, NotFound, Unavailable, box_in_shell, box_taken, nothing_typed
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.goes_on import Lines
from muxtower.runtimes.models import PANEL, AgentState
from muxtower.runtimes.shown import PROMPT_STATES, shown_is_dialog
from muxtower.runtimes.spec import ANSI, Runtime
from muxtower.sessions import limit_waits
from muxtower.sessions.limits_over import GRACE
from muxtower.sessions.models import HeldInputDelivery, Session
from muxtower.sessions.ports import SessionRecord
from muxtower.teams.heads import RESUME
from muxtower.terminal.models import SendInput

if TYPE_CHECKING:
    from muxtower.sessions.directory import SessionDirectory

logger = logging.getLogger("muxtower.sessions")

# No y, no n and no digit in it, whatever its case: a question that opens under it may take one for its answer. And 150
# characters at most, as OpenCode folds a longer paste.
LINE = (
    f"{RESUME} The usage limit is over. Pick up the task where it stopped; if a later message gave other work, do "
    "that. Look at the files first."
)
JUST_WROTE = timedelta(seconds=30)  # the owner wrote there: their turn may not show yet, a command begins none
RESUME_SECONDS = 60.0  # how long the hub waits for the answer: longer than any verdict takes (`longest_verdict`)
NO_VERDICT = "it is not known whether the line went in"

Result = Literal["ready", "sent", "unsent", "not_now"]
Why = Literal["draft", "shell", "menu", "unseen", "held", "busy", "agent_waits", "just_wrote", "running", "gone"]


class Resumed(BaseModel):
    result: Result  # ready: of `check_only` alone
    why: Why | None = None  # of `not_now` alone

    @classmethod
    def read(cls, said: Any, check_only: bool) -> "Resumed":
        """What a computer answered. A reason not known here is `unseen`; a result not known here is, after a real
        call, no answer: it may have been typed."""
        result = said.get("result") if isinstance(said, dict) else None
        if result == "not_now" or (check_only and result != "ready"):
            why = said.get("why") if result == "not_now" else None
            return not_now(cast(Why, why) if why in get_args(Why) else "unseen")
        if result == "ready" and check_only:
            return cls(result="ready")
        if result == "sent" or result == "unsent":
            return cls(result=result)
        raise Unavailable(NO_VERDICT)


def not_now(why: Why) -> Resumed:
    return Resumed(result="not_now", why=why)


class LimitResuming:
    """Part of `SessionDirectory`; for a node's session its node is asked (`nodes/directory.py`)."""

    def find(self, session_id: str) -> Session | None:
        raise NotImplementedError

    def typed_mark(self) -> int:
        raise NotImplementedError

    def sent_after(self, session_id: str, mark: int) -> bool | None:
        raise NotImplementedError

    def _input_lock(self, session_id: str) -> threading.Lock:
        raise NotImplementedError

    def resume_after_limit(
        self, session_id: str, since: datetime, *, check_only: bool, though_running: bool = False
    ) -> Resumed:
        """Blocking, some seconds after typing. `since`: the failure it was asked for (`TurnError.since`).
        `though_running`: the owner was told that a helper of its agent's may still run, and wants it all the same."""
        if self.find(session_id) is None:
            return not_now("gone")
        directory: SessionDirectory = self  # type: ignore[assignment]
        with self._input_lock(session_id):
            begun: Callable[[], bool] | None = None
            try:
                if directory.source_of(session_id) is None:
                    begun = _begun(directory, session_id)  # before the look: what is told during it counts as new
                why = in_the_way(directory, session_id, since, though_running)
            except Exception as exc:  # noqa: BLE001 - whatever it was, nothing was typed yet
                logger.info("session %s cannot be looked at to be resumed: %s", session_id, exc)
                why = _refused(exc)
            if why is not None:
                return not_now(why)
            if check_only:
                return Resumed(result="ready")
            mark = self.typed_mark()
            try:
                directory.type_line(session_id, SendInput(text=LINE, enter=True), begun)
            except EnterWithheld:  # said here: `sent_after` knows nothing of an agent without a `[submit]`
                return Resumed(result="unsent")
            except Exception as exc:
                if nothing_typed(exc):
                    return not_now(_refused(exc))
                raise
            in_pane = directory.source_of(session_id) is None
            if in_pane:  # their tap stands for their words, from when it was typed
                directory.local.owner_words.tapped(session_id)
        # Without the lock: the check that proves it takes that.
        went = self.sent_after(session_id, mark) if in_pane else True
        if went is None:
            raise Unavailable(NO_VERDICT)
        return Resumed(result="sent" if went else "unsent")


def _begun(directory: "SessionDirectory", session_id: str) -> Callable[[], bool]:
    """Asked later: whether a hook told since now of more than that its agent is idle, or its screen may show another
    conversation by now. By the hook's own word: the state made of it and the screen may still be the failure's. It
    waits for nothing."""
    local = directory.local
    before = local.live_of(session_id).hook

    def begun() -> bool:
        live = local.live_of(session_id)
        told = live.hook if live.hook is not before else None
        return live.shared or (told is not None and told.state != AgentState.IDLE)

    return begun


def _refused(exc: Exception) -> Why:
    if isinstance(exc, AgentEnded | NotFound):
        return "gone"
    if box_in_shell(exc):
        return "shell"
    return "draft" if box_taken(exc) else "unseen"


def in_the_way(
    directory: "SessionDirectory", session_id: str, since: datetime, though_running: bool = False
) -> Why | None:
    """Blocking, under its input lock. Why nothing may be typed there now; None: it may."""
    session, local = directory.get(session_id), directory.local
    record = local.repo.get(session_id) if directory.source_of(session_id) is None else None
    if session.archived_at or session.terminal_closed or session.offline or (record and record.interrupted_at):
        return "gone"
    if (starts := local.fresh_starts) is not None and starts.phase(session_id):
        return "busy"
    if session.login_terminal or (record is None and not session.capabilities.headless):
        return "unseen"  # a sign-in; or known by Remote Control alone, where nobody can see its input box
    if session.state in PROMPT_STATES or (session.pending is not None and session.pending.kind == PANEL):
        return "menu"
    if session.state == AgentState.BUSY:
        return "busy"
    pending = session.pending
    error = pending.error if pending is not None and session.state == AgentState.ERROR else None
    if pending is None or error is None or error.kind != ErrorKind.USAGE_LIMIT or error.since != since:
        return "gone"
    if error.wait == "looking" or (error.wait == "waits" and _still(error.wait_until)):
        return "agent_waits"
    waiting = {held.delivery for held in directory.held_views(session_id)}
    linked = local.linker is not None and local.linker.linked(session_id)
    if HeldInputDelivery.OWNER in waiting or (waiting and linked):
        return "held"  # a linked session takes none of them by itself after a turn that failed
    # One that goes in by itself does so once nothing else is in the way: what is, is said first.
    until = error.wait_until or pending.resets_at
    return _at_hand(directory, session.id, record, since, until, though_running) or ("busy" if waiting else None)


def _at_hand(
    directory: "SessionDirectory",
    session_id: str,
    record: SessionRecord | None,
    since: datetime,
    until: datetime | None,
    though_running: bool,
) -> Why | None:
    # Of one that went to its agent's server and was not answered, or has no terminal, only muxtower knows the time.
    now = directory.local.owner_words.clock()
    times = (record.owner_wrote_at if record is not None else None, directory.sent_to_server.get(session_id))
    if any(at is not None and timedelta(0) <= now - at < JUST_WROTE for at in times):
        return "just_wrote"
    if record is None:
        return None  # its server takes the line whole
    return _on_screen(directory, record, since, until, though_running)


def _still(until: datetime | None) -> bool:
    """Its agent may yet go on by itself: as long after its time as the hub gives it."""
    return until is None or limit_waits.utc_now() < until + GRACE


def _on_screen(
    directory: "SessionDirectory",
    record: SessionRecord,
    since: datetime,
    until: datetime | None,
    though_running: bool,
) -> Why | None:
    local = directory.local
    local.require_pane(record)
    runtime = local.runtime_of(record)
    if runtime is None:
        return "unseen"
    captured = local.tmux.capture_sized(record.pane)
    if captured is None:
        return "unseen"
    text, width, _ = captured
    shown = runtime.classify(text, width=width, cursor=None) if runtime.has_dialogs else None
    if shown_is_dialog(shown):
        return "menu"
    if shown is not None and shown.state == AgentState.BUSY:
        return "busy"
    if _goes_on(runtime, text, since, width, until):
        return "agent_waits"
    linker = local.linker if local.linker is not None and local.linker.linked(record.id) else None
    if linker is not None and linker.has_conversation(record.id) and not linker.via_terminal(record.id):
        return None if linker.takes_message(record.id) else "busy"  # its server takes it whole
    why, rows = _box(directory, record, runtime)
    if why is not None:
        return why
    # Both asked of the rows that showed the box. Above, tmux has joined those that wrapped, and there the rule and the
    # box under it may come as one line: then no box is found, and neither question is answered.
    if _goes_on(runtime, rows, since, width, until):
        return "agent_waits"
    # Last: what the owner has to clear away is said first.
    return "running" if not though_running and runtime.helpers_may_run(rows) else None


def _goes_on(runtime: Runtime, text: str, since: datetime, width: int | None, until: datetime | None) -> bool:
    if not runtime.reads_goes_on:
        return False
    said = runtime.goes_on(text, since, width)
    return said.lines is Lines.THERE and _still(said.at or until)


def _box(directory: "SessionDirectory", record: SessionRecord, runtime: Runtime) -> tuple[Why | None, str]:
    """What is in the way there, and the screen that showed it: its rows as they stand, without colours."""
    if not runtime.resumes_in_pane or directory.local.tmux.scrolled(record.pane):
        return "unseen", ""  # its keys would go to the scrolling
    captured = directory.local.tmux.capture_box(record.pane)
    directory.terminal.note_cursor(record.id, runtime, captured)
    if captured is not None and runtime.composer_empty(*captured):
        return None, ANSI.sub("", captured[0])
    state = runtime.box_state(captured)
    return "shell" if state is BoxState.SHELL else "draft" if state is BoxState.TAKEN else "unseen", ""
