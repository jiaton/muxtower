"""Live (in-memory) state per session and the rule that merges hook events with screen rules.

Hooks are precise but only say what happened; the screen says what is true now. A hook's attention
state wins until a later hook, or the screen, proves it is over: the agent is visibly busy again, or its input box
has been back at the bottom, with no dialog on screen, for STALE_HOOK_SECONDS (e.g. the user answered at the
keyboard and no later hook fired). A screen whose rules see no dialog, but no input box either, proves nothing (a
dialog the rules do not know): the prompt stands, for at most the runtime's `busy_stale_hidden_seconds`. For a
runtime that names no input box, no dialog on screen for STALE_HOOK_SECONDS is enough, as before. A hook's
"busy" is believed until the screen has shown nothing at work, and the agent's input box, for the runtime's
`busy_stale_seconds`; without the box, for its longer `busy_stale_hidden_seconds`.

A live link to the agent's own server (`linked`: `sources/linked.py`) is authoritative: while it is up, its state
and its pending request are the session's, and none of the above applies (no stale "busy", no screen dialog over
it); the screen is still read for the terminal view. While it is down the rules above apply as for any pane.

A turn that failed (`failures.py`) is the session's state until a later turn: over a hook's stale "busy" or "idle",
under a dialog or a prompt the agent waits on, and under work the screen shows since."""

import json
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import TYPE_CHECKING, TypeGuard

from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import (
    APPROVABLE_STATES,
    ATTENTION_STATES,
    DIALOG,
    PANEL,
    AgentState,
    Option,
    PendingQuestion,
    Queue,
)
from muxtower.runtimes.spec import Classification
from muxtower.sessions.failures import FailedTurn, TurnMark, after_screen, on_clock, prompt_digest
from muxtower.sessions.models import PendingAction, StateSource
from muxtower.sessions.naming import AgentName

if TYPE_CHECKING:
    from muxtower.hooks.events import HookEvent
    from muxtower.sessions.request_ids import Named

STALE_HOOK_SECONDS = 10.0
REDRAW_SECONDS = 2.0  # how long an answered dialog may stay on screen after the hook that says work goes on


@dataclass
class HookState:
    state: AgentState
    at: float  # monotonic
    tool_name: str | None = None
    detail: str | None = None
    gist: str | None = None  # where `detail` is a whole input: the one field that a dialog drawn of it is known by
    detail_left_out: int | None = None  # as `PendingAction.detail_left_out`
    detail_is_notice: bool | None = None  # as `PendingAction.detail_is_notice`
    description: str | None = None  # what the agent says its tool call is for, drawn under `detail`; not stored
    last_message: str | None = None
    replied_at: float | None = None  # epoch seconds: when the turn that said `last_message` ended
    questions: list[PendingQuestion] = field(default_factory=list)  # a multiple-choice prompt's
    options: list[Option] = field(default_factory=list)  # a linked server's ways to answer its request
    request_id: str | None = None  # of the request it waits on: a linked server's own, or made of the call it told
    interrupted: bool = False  # idle because the owner stopped the turn (a linked server said so): no "finished"

    main_thread: str | None = None
    multiple_threads: bool = False
    launch: str | None = None
    pending_start: tuple[str, str] | None = None  # a verified launch's /new whose first record was not complete
    conflict: str | None = None  # `LiveSession.conflict`, kept for the same launch

    def dump(self) -> str:
        """JSON for storage; the monotonic time is stored as an age so it survives a restart."""
        age = time.monotonic() - self.at
        data: dict[str, object]
        data = {"state": self.state.value, "age": age, "tool_name": self.tool_name, "detail": self.detail,
                "gist": self.gist, "detail_left_out": self.detail_left_out, "detail_is_notice": self.detail_is_notice,
                "last_message": self.last_message, "replied_at": self.replied_at,
                "questions": [q.model_dump() for q in self.questions],
                "interrupted": self.interrupted, "options": [o.model_dump() for o in self.options],
                "request_id": self.request_id}  # fmt: skip
        if self.launch:
            data.update(launch=self.launch, main_thread=self.main_thread, multiple_threads=self.multiple_threads,
                        pending_start=list(self.pending_start) if self.pending_start else None,
                        conflict=self.conflict)  # fmt: skip
        return json.dumps(data, ensure_ascii=False)

    @classmethod
    def load(cls, raw: str) -> "HookState":
        data = json.loads(raw)
        return cls(
            state=AgentState(data["state"]),
            at=time.monotonic() - float(data.get("age", 0)),
            tool_name=data.get("tool_name"),
            detail=data.get("detail"),
            gist=data.get("gist"),
            detail_left_out=data.get("detail_left_out"),
            detail_is_notice=data.get("detail_is_notice"),
            last_message=data.get("last_message"),
            replied_at=data.get("replied_at"),
            questions=[PendingQuestion.model_validate(q) for q in data.get("questions") or []],
            interrupted=bool(data.get("interrupted")),
            options=[Option.model_validate(o) for o in data.get("options") or []],
            request_id=data.get("request_id"),
            launch=data.get("launch"),
            main_thread=data.get("main_thread"),
            multiple_threads=data.get("multiple_threads", False),
            pending_start=_pair(data.get("pending_start")),
            conflict=data["conflict"] if isinstance(data.get("conflict"), str) else None,
        )


def _pair(value: object) -> tuple[str, str] | None:
    if isinstance(value, list) and len(value) == 2 and all(isinstance(v, str) for v in value):
        return value[0], value[1]
    return None


@dataclass
class ScreenState:
    classification: Classification
    text: str
    since: float  # monotonic time the classified state was first seen
    ansi: str | None = None
    # File hooks can fire behind a blocking dialog and never report its dismissal.
    dialog_authoritative: bool = False
    # Monotonic time the input box was first seen back at the bottom, in this run of screens showing it (None: it
    # does not show, or the runtime names none). Unset where the caller did not track it: `since`.
    box_since: float | None = None
    # Monotonic time it was read, never later than that. Unset where the caller did not say: `since`.
    read_at: float | None = None
    # Its dialog was seen to outlive a hook's "working": no later one hides it, while it shows (`stays_up`).
    outlived: bool = False
    # The fullest reading of the dialog it shows, only to tell whether the next is the same (`fuller`): what is shown
    # and answered is `classification` alone.
    dialog: Classification | None = None
    width: int | None = None  # how many columns the pane had, where the caller said


@dataclass
class Effective:
    state: AgentState
    source: StateSource
    matched_rule: str | None
    pending: PendingAction | None


@dataclass
class LiveSession:
    hook: HookState | None = None
    screen: ScreenState | None = None
    # Monotonic time keys were last sent to answer a dialog of its, set under its input lock: what it shows right after
    # may be the one just answered (`sessions/skipping.py`).
    pressed_at: float | None = None
    # The dialog the owner was last told of, while the screen shows it: back after a hook hid it, it is no news.
    told: Classification | None = None
    told_at: float = 0.0  # monotonic time that dialog was last read
    told_width: int | None = None  # the pane's columns in that reading
    named: "Named | None" = None  # the dialog its screen shows, and the id it goes by (`request_ids.py`)
    told_by_hook: HookState | None = None  # the hook that told them last, while its dialog was not read on screen
    failure: FailedTurn | None = None  # the turn that failed last, while nothing came after it
    kept_failure: FailedTurn | None = None  # as last stored
    known_since: float = field(default_factory=time.monotonic)  # when this daemon first looked at it
    prompt: str | None = None  # the last prompt a hook told of (`prompt_digest`); None: not known
    # Its sign-in as it was at that failure (`SignIns.marker`): what differs later may have mended it.
    sign_in: tuple[datetime, tuple[int, ...]] | None = None
    mark: TurnMark | None = None  # its transcript's last turn mark, taken into account
    turn_runs: bool = False  # the transcript it writes now says a turn started and none ended since
    last_message: str | None = None
    replied: tuple[str, float] | None = None  # that message and when its turn ended, set as one
    effective: Effective | None = None
    remote_id: str | None = None  # the same agent's Remote Control session (see claude_processes.py)
    transcript: str | None = None  # its Claude Code transcript file, when it has one
    event_offset: int = 0
    hook_transcript: str | None = None  # the transcript its hooks last named
    works_in: str | None = None  # the folder its transcript's latest line was written in (`transcript_cwd.py`)
    title: str | None = None  # the name its Claude Code goes by, when it has one
    title_origin: AgentName | None = None  # where that name came from, and since when
    alt_screen: bool = False  # draws full screen: tmux keeps no scrollback for it
    attached: bool = False  # a terminal is attached to its tmux session
    linked: bool = False  # its link to the agent's own server is up: `hook` is what that server says
    linked_id: str | None = None  # the agent's own session its pane shows, as that server said (`remote_id`)
    # Held while `hook` is read, changed and saved (a hook's request, a link's thread): no update is lost.
    writing: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)
    terminal_closed: bool = False  # its pane is gone and its agent runs on (`left_running.py`)
    may_be_blocked: bool = False  # as `Session.may_be_blocked`
    mode_word: str | None = None  # the mode its agent is in now, as its hooks last said (`HookEvent.mode_word`)
    in_background: bool = False  # its agent moved the conversation to a background process (Claude Code)
    suggestion: str | None = None  # the prompt its agent suggests in its empty input line (Claude Code)
    suggestion_seen: str | None = None  # the input line's text it was read from (read in colour once per text)
    queue: Queue = Queue.NONE  # whether a message waits in its queue, as its screen shows it (`queued.py`)
    background_tasks: list[str] = field(default_factory=list)  # as `Session.background_tasks`: shown, no state's part
    trust_note: str | None = None  # why team trust left its trust dialog to the owner (`teamtrust/`)
    updated_at: datetime | None = None
    main_thread: str | None = None
    multiple_threads: bool = False
    adopted_guard: str | None = None  # checked against the current server, pane and pid before use
    pending_start: tuple[str, str] | None = None  # id and path awaiting a complete first record
    revision: int = 0  # changes of main, pending start or a SessionStart: a check made outside the lock names one
    evidence: int = 0  # a conflict set, seen again or resolved: a pane read names the one current before it
    conflict: str | None = None  # a novel verified root open beside the main: unknown until identity is verified
    attached_id: str | None = None  # pre-upgrade binding to discard on reconciliation

    @property
    def shared(self) -> bool:
        """The screen, its dialogs and the main's reports may belong to another thread: answer in Terminal."""
        return self.multiple_threads or self.conflict is not None

    def heard(self, event: "HookEvent") -> None:
        if event.hook_event_name == "UserPromptSubmit":
            self.prompt = prompt_digest(event.prompt_text) if event.prompt_text else None
        elif event.hook_event_name == "SessionStart":
            self.prompt = None

    def said(self, hook: HookState) -> None:
        """The latest reply, as `hook` has it, with when its turn ended."""
        self.last_message = hook.last_message
        both = hook.last_message is not None and hook.replied_at is not None
        self.replied = (hook.last_message, hook.replied_at) if both else None  # type: ignore[assignment]

    def advance(self, at: datetime) -> None:
        if self.updated_at is None or at > self.updated_at:
            self.updated_at = at


def same_dialog(a: Classification, b: Classification) -> bool:
    """Whether two screens show one dialog (or, in one state, none): the rule, what it asks about, its question, its
    choices (edits of two files may differ in the question alone). Any other change of the screen (a timer, output above
    it) is none of the dialog's."""
    if a.state != b.state or a.state not in APPROVABLE_STATES:
        return a.state == b.state
    if a.asks and b.asks and "".join(a.asks) == "".join(b.asks) != "":
        return True  # all its words, however wide the pane: lines and frames in `detail` and choices follow the width
    if a.part or b.part:  # one shows less of it: resized, or taller than the pane
        return _shows_the_same(a, b)
    if a.asks and b.asks and a.asks[1] != b.asks[1]:
        return False
    return (a.rule, a.tool_name, a.detail, a.options) == (b.rule, b.tool_name, b.detail, b.options)


def same_at_any_width(a: Classification, its_width: int | None, b: Classification, width: int | None) -> bool:
    """`same_dialog` of two readings, perhaps in panes of two widths, where an agent may word the question otherwise
    (Claude Code adds "This tool: …" in a narrow one): what is asked about is enough there."""
    if same_dialog(a, b):
        return True
    other = None not in (its_width, width) and its_width != width
    x, y = a.asks, b.asks
    return other and a.state == b.state and x is not None and y is not None and x[0] == y[0] != ""


def _shows_the_same(a: Classification, b: Classification) -> bool:
    """`same_dialog` where the top of one is not known: the same question and choices, and what it still shows of what
    is asked is how the other ends. With nothing of that left it proves nothing, unless both show just the same."""
    if a.asks is None or b.asks is None or a.asks[1] != b.asks[1]:
        return False
    if a.options != b.options and not (a.cut or b.cut):
        return False
    (x, _), (y, _) = a.asks, b.asks
    return (x == y and a.part and b.part) or bool(x and y and (x.endswith(y) or y.endswith(x)))


def fuller(a: Classification, b: Classification) -> Classification:
    """Of two readings of one dialog, the one that says more of it: what the next is compared with. Compared with the
    last alone, a dialog could turn into another through a reading that shows only what both end with."""
    if a.part != b.part:
        return b if a.part else a
    return a if a.part and a.asks and b.asks and len(a.asks[0]) > len(b.asks[0]) else b


def _asked_since(hook: HookState | None, at: float, *shown: Classification) -> bool:
    """A hook asked for something after a dialog was read, and one of the readings does not show all of it: another,
    even if both end alike."""
    asks = hook is not None and hook.state in APPROVABLE_STATES and hook.at > at
    return asks and any(c.part for c in shown)


def still_up(previous: ScreenState, c: Classification, hook: HookState | None) -> bool:
    """Whether `c`, just read, is the dialog `previous` showed."""
    was = previous.dialog or previous.classification
    return same_dialog(was, c) and not _asked_since(hook, _read_at(previous), was, c)


def is_live(c: Classification) -> bool:
    """A dialog known to be up: its own live choices, and no input box. Words quoted on the screen lack one or both."""
    return c.live_choices and c.box_shown is False


def stays_up(previous: ScreenState | None, screen: ScreenState, hook: HookState | None) -> bool:
    """Whether the dialog of `screen`, just read, has outlived a hook's "working": now, or before and still the same."""
    c = screen.classification
    if previous is not None and previous.outlived and is_live(c) and still_up(previous, c, hook):
        return True
    return hook is not None and hook.state == AgentState.BUSY and _outlives(hook, screen)


def news(live: LiveSession, effective: Effective, entered: bool) -> bool:
    """Whether a session that just came to need the owner (`entered`) is news to them; keeps what they were told of.
    What a hook asks always is. A dialog on screen is, unless the owner was told of that very one: by the screen, before
    a hook's "working" hid it, or by the hook that asked for it. In doubt it is news: told twice, never not at all.
    So is another one in its place, with nothing seen between: only one known to be up, not words quoted in output or a
    dialog half drawn. What they were told of is kept till then."""
    screen, hook, rang = live.screen, live.hook, live.told_by_hook
    shown = screen.classification if screen and screen.classification.state in APPROVABLE_STATES else None
    told, another = live.told, False
    if told is not None:
        if shown is None:
            live.told = None
        elif screen is not None and _told_of(live, told, screen, shown):
            if _asked_since(hook, live.told_at, told, shown):
                live.told = None
            else:
                _tell(live, fuller(told, shown), screen)
        elif entered or is_live(shown):
            live.told, another = None, True
    if rang is not None:
        asked_since = hook is not None and hook is not rang and hook.state in APPROVABLE_STATES
        if asked_since or (screen is not None and shown is None and _read_at(screen) > rang.at):
            rang = None
    if entered and effective.source == StateSource.HOOK:
        rang = hook
    if screen is not None and shown is not None:
        if rang is not None and _asked_for(rang, shown):
            _tell(live, shown, screen)
            rang = None
        by_screen = entered and effective.source == StateSource.SCREEN
        if by_screen and live.told is not None:
            entered = False
        elif by_screen or (another and live.told is None and rang is None and effective.state in APPROVABLE_STATES):
            entered = True
            _tell(live, shown, screen)
    live.told_by_hook = rang
    return entered


def _tell(live: LiveSession, dialog: Classification, screen: ScreenState) -> None:
    live.told, live.told_at = dialog, _read_at(screen)
    if dialog is screen.classification:  # else the fuller reading before it, at its own width
        live.told_width = screen.width


def _told_of(live: LiveSession, told: Classification, screen: ScreenState, shown: Classification) -> bool:
    """Whether `shown` is the dialog the owner was told of."""
    return same_at_any_width(told, live.told_width, shown, screen.width)


def _asked_for(hook: HookState, shown: Classification) -> bool:
    """Whether the dialog on screen is the one `hook` asked for: the same tool, and all it asks about the same (spaces
    aside: the screen wraps). What either does not say, or says cut short, is no agreement."""
    told = hook.gist or hook.detail
    if shown.part and shown.asks and hook.state == shown.state and told:
        # Its top is not known: what still shows of it is how the hook's words end, or holds them all.
        body, first, then = shown.asks[0], "".join(told.split()), "".join((hook.description or "").split())
        return bool(body) and any(w.endswith(body) or body.endswith(w) for w in (first + then, then + first))
    if hook.state != shown.state or not (hook.tool_name and told and shown.detail):
        return False
    asked = "".join(f"{told} {hook.description or ''}".split())
    return hook.tool_name == shown.tool_name and asked == "".join(shown.detail.split())


def _read_at(screen: ScreenState) -> float:
    return screen.since if screen.read_at is None else screen.read_at


def _outlives(hook: HookState, screen: ScreenState) -> bool:
    """The dialog is still up after a hook said "working" (a parallel tool's, a subagent's): the screen was read again
    REDRAW_SECONDS after it, shows the dialog's own live choices, and is known not to show the input box. The time alone
    proves nothing: words a dialog uses can stay on screen for a whole turn."""
    return is_live(screen.classification) and _read_at(screen) - hook.at >= REDRAW_SECONDS


def _hook_knows_better(hook: HookState | None, screen: ScreenState) -> bool:
    """A dialog the screen rules see, when the agent's hooks say otherwise: words a dialog
    uses, quoted on the screen (a reply, a diff), are no dialog. Hooks report the agent's own prompts
    (permission, question, plan), so a hook that said "working" or "done" since that screen showed wins, "working" only
    until the dialog is seen to outlive it (`_outlives`);
    trust dialogs show only at startup, before any hook, so once one came the screen's trust is not
    believed. A dialog
    the rules know only as one (`DIALOG`: a tip, /config, "Resume this conversation?") is no tool call: the
    agent shows it while idle, hooks never report it, and only one saying it went to work since ends it."""
    if hook is None or hook.state in ATTENTION_STATES:
        return False
    state = screen.classification.state
    if screen.dialog_authoritative:
        # File hooks own ordinary turn state. Blocking dialogs are visible only on screen.
        return state in (AgentState.IDLE, AgentState.BUSY)
    if (
        hook.state == AgentState.BUSY
        and state != AgentState.NEEDS_TRUST
        and (screen.outlived or _outlives(hook, screen))
    ):
        return False
    if screen.classification.kind == DIALOG:
        return hook.state == AgentState.BUSY and hook.at >= screen.since
    return state == AgentState.NEEDS_TRUST or (state in APPROVABLE_STATES and hook.at >= screen.since)


# How long a hook's prompt stands with neither the input box nor a known dialog on screen, for a runtime whose
# busy_stale_hidden is 0 ("always" for a hook's busy, never for a prompt).
HOOK_PROMPT_HIDDEN_SECONDS = 600.0


def _box_back_since(hook: HookState, screen: ScreenState, now: float) -> bool:
    """The hook's prompt is over by the screen: its input box back at the bottom (a runtime that names one) for
    STALE_HOOK_SECONDS, since the hook and since the screen last changed state."""
    shown = screen.classification.box_shown
    if shown is False:
        return False
    since = max(hook.at, screen.since)
    if shown:
        since = max(since, screen.box_since if screen.box_since is not None else screen.since)
    return now - since > STALE_HOOK_SECONDS


def _hidden_too_long(hook: HookState, screen: ScreenState, now: float, hidden: float) -> bool:
    """No input box (a runtime that names one) and no known dialog for the runtime's hidden wait since the hook:
    its `busy_stale_hidden`, or HOOK_PROMPT_HIDDEN_SECONDS where that is 0 or unset, so no prompt stands forever."""
    if screen.classification.box_shown is not False:
        return False
    return now - max(hook.at, screen.since) > (hidden or HOOK_PROMPT_HIDDEN_SECONDS)


def merge(
    hook: HookState | None,
    screen: ScreenState | None,
    now: float,
    busy_stale: float = 0.0,
    busy_stale_hidden: float = 0.0,
    linked: bool = False,
    failure: FailedTurn | None = None,
    turn_runs: bool = False,
) -> Effective:
    """`turn_runs`: its transcript's last mark is the start of a turn (`TurnMark`), so a hook's "working" is not stale
    while the input box shows, whatever a narrow screen shows of its work. Without the box the agent may be gone, killed
    in that turn: the long wait ends it."""
    if failure is None and hook is not None and hook.state == AgentState.ERROR:
        since = on_clock(hook.at).replace(microsecond=0)  # nearly the same at every reading
        failure = FailedTurn(ErrorKind.UNKNOWN, hook.at, hook.detail, since=since)  # stored before failures were
    if linked:
        return _failed(failure, None, StateSource.REMOTE) if _stands(failure, hook) else _linked(hook)
    if screen is not None and screen.classification.kind == PANEL:
        return _with_panel(hook, screen, now, busy_stale, busy_stale_hidden, failure, turn_runs)
    failure = after_screen(failure, hook, screen, None, now)
    screen_state = screen.classification.state if screen else AgentState.UNKNOWN
    options: list[Option] = screen.classification.options if screen else []
    more = (screen.classification.more_choices or None) if screen else None
    rule = screen.classification.rule if screen else None

    if screen is not None and (screen.classification.takes_text or screen.classification.login):
        c = screen.classification
        return Effective(
            screen_state,
            StateSource.SCREEN,
            rule,
            PendingAction(
                state=screen_state,
                kind=c.kind,
                options=options,
                takes_text=c.takes_text,
                login=c.login,
                more_choices=more,
            ),
        )

    if hook is not None and hook.state in APPROVABLE_STATES:
        no_dialog = screen is not None and screen_state not in APPROVABLE_STATES
        if no_dialog and screen is not None and _hidden_too_long(hook, screen, now, busy_stale_hidden):
            # No box for that long, and no dialog the rules know: the prompt is no longer believed. As a stale
            # "working": no finished turn (`turns.py`).
            return Effective(screen_state, StateSource.STALE_HOOK, None, None)
        cleared = screen is not None and (
            (screen_state == AgentState.BUSY and screen.since > hook.at)
            or (no_dialog and _box_back_since(hook, screen, now))
        )
        if not cleared:
            shown = screen if screen is not None and screen_state in APPROVABLE_STATES else None
            # The hook's own prompt, read by the generic dialog rules (AskUserQuestion): it is what the hook says.
            kind = shown.classification.kind if shown and shown.classification.kind != DIALOG else None
            # A dialog of its own kind says more than the hook's notice ("A message … needs your approval").
            own = shown.classification.detail if shown and kind else None
            pending = PendingAction(
                state=hook.state,
                tool_name=hook.tool_name,
                detail=own or hook.detail,
                detail_left_out=None if own else hook.detail_left_out,
                detail_is_notice=None if own else hook.detail_is_notice,
                options=options if shown else [],
                questions=hook.questions,
                request_id=hook.request_id,
                kind=kind,
                sender=shown.classification.sender if shown else None,
                resets_at=shown.classification.resets_at if shown else None,
                more_choices=more if shown else None,
            )
            return Effective(hook.state, StateSource.HOOK, rule if shown else None, pending)

    overruled = screen is not None and _hook_knows_better(hook, screen)
    if screen is not None and screen_state in APPROVABLE_STATES and not overruled:
        assert screen is not None
        c = screen.classification
        pending = PendingAction(
            state=screen_state,
            tool_name=c.tool_name,
            detail=c.detail,
            options=options,
            kind=c.kind,
            sender=c.sender,
            resets_at=c.resets_at,
            more_choices=more,
        )
        return Effective(screen_state, StateSource.SCREEN, rule, pending)

    if failure is not None:
        on_screen = failure.source == "screen"
        return _failed(failure, rule, StateSource.SCREEN if on_screen else StateSource.HOOK)
    if screen_state == AgentState.ERROR:  # drawn before what a hook just told of
        screen_state, rule = AgentState.IDLE, None

    if screen is not None and rule is not None and not overruled:
        return Effective(screen_state, StateSource.SCREEN, rule, None)
    if hook and screen and screen.dialog_authoritative and screen_state == hook.state:
        return Effective(hook.state, StateSource.HOOK, None, None)
    if hook is not None and hook.state == AgentState.BUSY and busy_stale and screen is not None:
        # Without the box the screen may hide work (a view of the agent's own): only a far longer wait ends it.
        box_missing = screen.classification.box_missing
        wait = busy_stale_hidden if box_missing else busy_stale
        if (box_missing or not turn_runs) and wait and now - max(hook.at, screen.since) > wait:
            # No Stop ever came (the turn failed or was interrupted), and the screen has long shown nothing at work.
            return Effective(screen_state, StateSource.STALE_HOOK, None, None)
    if hook is not None and hook.state not in ATTENTION_STATES:
        return Effective(hook.state, StateSource.HOOK, None, None)
    return Effective(screen_state, StateSource.DEFAULT, None, None)


def _stands(failure: FailedTurn | None, hook: HookState | None) -> TypeGuard[FailedTurn]:
    """Over a linked server's word: not over a request it waits on, nor work."""
    return failure is not None and (hook is None or hook.state in (AgentState.ERROR, AgentState.IDLE))


def _failed(failure: FailedTurn, rule: str | None, source: StateSource) -> Effective:
    return Effective(AgentState.ERROR, source, rule, failure.pending())


def _linked(hook: HookState | None) -> Effective:
    """A live link's word: its state, its pending request; an idle the owner made by stopping a turn is said as
    `STALE_HOOK`, which no turn counts as finished (`turns.py`)."""
    if hook is None:
        return Effective(AgentState.UNKNOWN, StateSource.REMOTE, None, None)
    if hook.state in ATTENTION_STATES:
        pending = PendingAction(
            state=hook.state,
            tool_name=hook.tool_name,
            detail=hook.detail,
            detail_left_out=hook.detail_left_out,
            detail_is_notice=hook.detail_is_notice,
            questions=hook.questions,
            options=hook.options,
            request_id=hook.request_id,
        )
        return Effective(hook.state, StateSource.REMOTE, None, pending)
    source = StateSource.STALE_HOOK if hook.interrupted and hook.state == AgentState.IDLE else StateSource.REMOTE
    return Effective(hook.state, source, None, None)


def _with_panel(
    hook: HookState | None,
    screen: ScreenState,
    now: float,
    busy_stale: float,
    busy_stale_hidden: float,
    failure: FailedTurn | None,
    turn_runs: bool,
) -> Effective:
    """The agent's own panel the owner opened (`PANEL`: Claude Code's /config, /status…) asks nothing: the state
    is what it would be with no rule matching the screen (its hooks', else the screen's), and the panel is said
    as `pending.kind`, which no "needs you" counts. A prompt of the agent's that a hook still reports wins."""
    c = screen.classification
    plain = replace(screen, classification=replace(c, rule=None, kind=None, menu=None, detail=None))
    under = merge(hook, plain, now, busy_stale, busy_stale_hidden, failure=failure, turn_runs=turn_runs)
    if under.state in ATTENTION_STATES:
        return under
    source = StateSource.SCREEN if under.source == StateSource.DEFAULT else under.source
    return Effective(under.state, source, c.rule, PendingAction(state=under.state, kind=PANEL, detail=c.detail))
