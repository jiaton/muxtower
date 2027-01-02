"""Approve/deny. Keys are sent only after re-reading the live screen, never on cached state alone."""

import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from muxtower.approval.answers import POLL_SECONDS, STEP_SECONDS, TerminalAnswers, check_answers, check_typed
from muxtower.approval.models import ApprovalResult
from muxtower.errors import Conflict, Invalid, KeysSent, NotFound, Unavailable
from muxtower.runtimes.models import APPROVABLE_STATES, PANEL, AgentState
from muxtower.runtimes.spec import INTERACTION_RULE, Menu, Runtime, Step
from muxtower.sessions.live import Effective, HookState, ScreenState, same_dialog
from muxtower.sessions.models import StateSource
from muxtower.sessions.owner_prompt import check_pane, check_prompt, effective_now
from muxtower.sessions.pane_threads import note_of
from muxtower.sessions.ports import SessionRecord
from muxtower.sessions.request_ids import RequestChanged, check_expected
from muxtower.sessions.service import SessionService
from muxtower.sessions.skipping import JUST_ANSWERED, JUST_ANSWERED_SECONDS, OTHER_PROMPT, skippable
from muxtower.terminal.as_sent import PASTE_SECONDS, is_pasted
from muxtower.terminal.ports import PaneRef, TmuxPort

logger = logging.getLogger("muxtower.approval")

UNSURE = (
    "a dialog, or a draft that quotes one: muxtower can't tell which, so answer it on the screen (a [layout] in its "
    "runtime file tells them apart)"
)
NOT_ALL_SHOWN = "the dialog's choices are not all on the screen: answer it on the screen"
PICK_ONE = "the dialog has more choices than its screen shows: pick one of those shown, or answer it on the screen"
NOT_REACHED = "the cursor did not reach the choice you picked, so nothing was confirmed: answer it on the screen"
TYPED_INTO = "something is being typed into this session: try again"
MORE_UNREAD = "the dialog has more choices than its screen shows, and none can be picked here: answer it on the screen"

# Hooks fire before the dialog is drawn. When no screen rule recognises the dialog (custom theme, new
# agent version), a hook-reported dialog is trusted only after it has had time to render.
HOOK_ONLY_SETTLE_SECONDS = 1.0


def send_steps(tmux: TmuxPort, pane: PaneRef, steps: list[Step]) -> None:
    """A runtime's steps typed into a pane, in order: text as typed, a key by its tmux name (deny, interrupt)."""
    for step in steps:
        if step.text is not None:
            tmux.send_text(pane, step.text)
        elif step.key is not None:
            tmux.send_key(pane, step.key)


def _choices(runtime: Runtime, screen: ScreenState) -> Menu | None:
    """The choices of the dialog on screen. One read where it is, or by its interaction area, has only its own: any
    other list may be an older one, and keys picked from it would answer the dialog wrongly."""
    c = screen.classification
    if c.quoted:
        return None
    if c.menu is None and c.asks is None and c.rule != INTERACTION_RULE:
        return runtime.parse_menu(screen.text)
    return c.menu


class ApprovalService:
    def __init__(self, sessions: SessionService, guarded: Callable[[SessionRecord], bool]) -> None:
        self.guarded = guarded
        self.sessions = sessions
        self.input_lock: Callable[[str], threading.Lock] | None = None  # `SessionDirectory.input_lock`, once wired
        self.clock: Callable[[], float] = time.monotonic
        self.sleep: Callable[[float], None] = time.sleep

    @contextmanager
    def unwaited(self, session_id: str) -> Iterator[None]:
        """The session's input lock, for who presses for the owner: a plain Conflict while another holds it (the
        owner's own pick can take seconds), as before any key."""
        lock = self.input_lock(session_id) if self.input_lock else None
        if lock is not None and not lock.acquire(blocking=False):
            raise Conflict(TYPED_INTO)
        try:
            yield
        finally:
            if lock is not None:
                lock.release()

    def _capture(self, record: SessionRecord) -> tuple[str, int | None, bool | None]:
        """Its pane as it is now; a Conflict when it is not one to type into."""
        if (live := self.sessions.live_of(record.id)).shared:
            raise Conflict(note_of(live))
        self.sessions.require_pane(record)
        captured = self.sessions.tmux.capture_sized(record.pane)
        if captured is None:
            raise Conflict("pane is gone")
        return captured

    def _judged(
        self,
        record: SessionRecord,
        runtime: Runtime,
        captured: tuple[str, int | None, bool | None],
        restricted: bool = False,
        expected: str | None = None,
    ) -> tuple[AgentState, ScreenState, StateSource]:
        """`expected`: the request the answer is for, compared with the one on this very capture (`RequestChanged`)."""
        effective, screen = self._effective(record, runtime, captured)
        check_expected(effective.pending, expected)
        if restricted:
            check_prompt(record, runtime, screen, effective)
        return effective.state, screen, effective.source

    def _effective(
        self, record: SessionRecord, runtime: Runtime, captured: tuple[str, int | None, bool | None]
    ) -> tuple[Effective, ScreenState]:
        """What the session waits on, by the screen just captured and what its hooks say now."""
        text, width, cursor = captured
        now = time.monotonic()
        screen = ScreenState(runtime.classify(text, width=width, cursor=cursor), text, since=now, width=width)
        if screen.classification.unsure:
            raise Conflict(UNSURE)
        return effective_now(runtime, screen, self.sessions.live_of(record.id)), screen

    def _runtime(self, record: SessionRecord) -> Runtime:
        runtime = self.sessions.runtime_of(record)
        if runtime is None:
            raise Invalid(f"no runtime definition for {record.runtime!r}")
        return runtime

    def _check(
        self,
        record: SessionRecord,
        runtime: Runtime,
        captured: tuple[str, int | None, bool | None],
        strict: bool,
        restricted: bool = False,
        expected: str | None = None,
    ) -> tuple[AgentState, ScreenState]:
        """The dialog on the screen just captured, one to pick a choice on."""
        fresh = self._judged(record, runtime, captured, restricted, expected)
        state, screen = self._checked(record, runtime, fresh, strict)
        if screen.classification.cut:  # no choice is picked on a dialog of which it is not known what it offers
            raise Conflict(NOT_ALL_SHOWN)
        return state, screen

    def _checked(
        self, record: SessionRecord, runtime: Runtime, fresh: tuple[AgentState, ScreenState, StateSource], strict: bool
    ) -> tuple[AgentState, ScreenState]:
        """A prompt to answer is on the screen just read (`fresh`), or a hook's has had time to show; else 409."""
        state, screen, source = fresh
        on_screen = screen.classification.state in APPROVABLE_STATES
        if state not in APPROVABLE_STATES:
            raise Conflict(f"nothing to approve (state={state})")
        if not on_screen:
            hook = self.sessions.live[record.id].hook
            settled = hook is not None and time.monotonic() - hook.at >= HOOK_ONLY_SETTLE_SECONDS
            unrecognised = screen.classification.rule is None
            readable = _choices(runtime, screen) is not None
            if strict or source != StateSource.HOOK or not (settled and unrecognised and readable):
                raise Conflict("the dialog is not on screen yet")
        return state, screen

    def _send(self, record: SessionRecord, steps: list[Step]) -> None:
        if self.guarded(record):
            raise Conflict(note_of(self.sessions.live_of(record.id)))
        self.sessions.require_pane(record)  # again: reading the dialog, and each answer of several, takes time
        with self.pressing(record.id):
            send_steps(self.sessions.tmux, record.pane, steps)

    @contextmanager
    def pressing(self, session_id: str) -> Iterator[None]:
        """Around keys that answer its dialog, under its input lock: noted also when they went only in part."""
        try:
            yield
        finally:
            self.sessions.live_of(session_id).pressed_at = self.clock()

    def _pick(
        self, record: SessionRecord, runtime: Runtime, screen: ScreenState, menu: Menu, key: str, restricted: bool
    ) -> None:
        """The keys of a choice. In a list read by its labels (a rule's `choice_label`) Enter goes only once the cursor
        is seen on it: an arrow stops at a choice the rule does not name too."""
        *arrows, enter = runtime.select_steps(menu, key)
        if not arrows:
            self._send(record, [enter])
            return
        labelled = screen.classification.rule in runtime.choice_labels
        if not restricted and not labelled:
            self._send(record, [*arrows, enter])
            return
        self._send(record, arrows[:1] if restricted else arrows)
        try:
            if restricted:
                for arrow in arrows[1:]:
                    check_pane(self.sessions, record, runtime)
                    self._send(record, [arrow])
            if labelled:
                self._reached(record, runtime, screen, menu, key, restricted)
            elif restricted:
                check_pane(self.sessions, record, runtime)
            self._send(record, [enter])
        except (Conflict, NotFound, Unavailable) as exc:
            if not restricted:
                if isinstance(exc, Conflict):
                    raise KeysSent(str(exc)) from exc
                raise
            raise KeysSent(f"navigation keys sent before confirmation stopped: {exc}") from exc

    def _reached(
        self, record: SessionRecord, runtime: Runtime, screen: ScreenState, menu: Menu, key: str, restricted: bool
    ) -> None:
        """Waits until this very dialog shows the cursor on that choice, each look as the first (`_check`). A Conflict
        when it does not in time, or at once when nothing may be typed there any more."""
        labels = [option.label for option in menu.options]
        until = self.clock() + STEP_SECONDS
        while True:
            if self.guarded(record):
                raise Conflict(note_of(self.sessions.live_of(record.id)))
            captured = self._capture(record)
            try:
                _, now = self._check(record, runtime, captured, strict=True, restricted=restricted)
            except Conflict:  # perhaps not all drawn yet
                pass
            else:
                shown = _choices(runtime, now)
                if (
                    shown is not None
                    and same_dialog(screen.classification, now.classification)
                    and [option.label for option in shown.options] == labels  # which `same_dialog` need not compare
                    and shown.options[shown.cursor].key == key
                ):
                    return
            if self.clock() >= until:
                raise Conflict(NOT_REACHED)
            self.sleep(POLL_SECONDS)

    def pane_folder(self, record: SessionRecord) -> str | None:
        """Where tmux says the session's pane is now (its process's folder), or None."""
        for pane in self.sessions.tmux.list_panes(record.pane.socket):
            if pane.pane_id == record.pane.pane_id:
                return pane.cwd or None
        return None

    def _team_folder(
        self, record: SessionRecord, runtime: Runtime, screen: ScreenState, folder: str, wide: bool
    ) -> str:
        """Team trust answers only the workspace dialog naming exactly `folder` (a real path), on this capture, with
        the pane in it, trusting no more than was compared (`wide`: the whole repository): the key of its rule's
        `trust_option` there, picked explicitly (nothing recommends trusting). Unavailable otherwise: nothing is
        typed, and the owner answers."""
        rule = next((r for r in runtime.config.rules if r.name == screen.classification.rule), None)
        if rule is None or not rule.team_trust:
            raise Unavailable("the dialog on screen is not the workspace trust dialog")
        if screen.classification.part or screen.classification.more_choices:
            raise Unavailable("the dialog is not all on the screen")
        detail = (screen.classification.detail or "").strip()
        if not detail or "…" in detail or "\n" in detail or not detail.startswith(("/", "~")):
            raise Unavailable("the dialog does not name the whole folder")
        if os.path.realpath(os.path.expanduser(detail)) != folder:
            raise Unavailable("the dialog names another folder")
        pane = self.pane_folder(record)
        if pane is None or os.path.realpath(pane) != folder:
            raise Unavailable("the pane is in another folder")
        if not wide and runtime.trusts_repository(rule.name, screen.text):
            raise Unavailable("the dialog trusts the whole repository, and only the folder's worktree was compared")
        menu = _choices(runtime, screen)
        trusting = runtime.trust_options.get(rule.name)
        options = menu.options if menu is not None and trusting is not None else []
        found = [o.key for o in options if trusting is not None and trusting.search(o.label)]  # a timeout is no match
        if len(found) != 1:
            raise Unavailable("the dialog shows no one choice that trusts the folder")
        return found[0]

    def approve(
        self,
        session_id: str,
        option: str | None,
        strict: bool = False,
        answers: list[list[str]] | None = None,
        team_folder: str | None = None,
        team_wide: bool = True,
        typed: list[str | None] | None = None,
        expected: str | None = None,
        restricted: bool = False,
    ) -> ApprovalResult:
        """`expected`: the request the owner saw (`PendingAction.request_id`): `RequestChanged`, and no key, when the
        screen just read asks another, or nothing. `team_folder`: team trust answers (`teamtrust/`), only the workspace
        dialog naming that folder; `team_wide`: what it compared covers the whole repository (else only a dialog about
        the folder alone)."""
        record = self.sessions.record(session_id)
        runtime = self._runtime(record)
        state, screen = self._check(record, runtime, self._capture(record), strict, restricted, expected)
        if team_folder is not None:
            option = self._team_folder(record, runtime, screen, team_folder, team_wide)
        if screen.classification.takes_text:
            raise Conflict("the dialog takes a typed answer")
        if answers is not None or typed is not None:
            hook = self.sessions.live_of(record.id).hook
            questions = hook.questions if hook else []
            if typed is not None:
                if expected is None:
                    raise Invalid("a typed answer needs the request it is for (`expected`)")
                if hook is None or hook.request_id != expected:  # the one whose questions these are
                    raise RequestChanged()
                typed = check_typed(questions, typed)
            picked = check_answers(questions, answers or [[] for _ in questions], typed)

            def read() -> str:
                return self.sessions.tmux.capture(record.pane) or ""

            started = False

            def press(steps: list[Step]) -> None:
                nonlocal started
                if not restricted:
                    self._send(record, steps)
                    return
                for step in steps:
                    check_pane(self.sessions, record, runtime)
                    self._send(record, [step])
                    started = True

            def write(text: str) -> None:
                nonlocal started
                if restricted:
                    check_pane(self.sessions, record, runtime)
                if self.guarded(record):
                    raise Conflict(note_of(self.sessions.live_of(record.id)))
                self.sessions.require_pane(record)
                with self.pressing(record.id):
                    if is_pasted(text):
                        self.sessions.tmux.paste(record.pane, text)
                        time.sleep(PASTE_SECONDS)
                    else:
                        self.sessions.tmux.send_text(record.pane, text)
                started = True

            answering = TerminalAnswers(runtime, read, press, write)
            try:
                answering.run(questions, picked, typed)
            except (Conflict, NotFound, Unavailable) as exc:
                if restricted and started:
                    raise KeysSent(f"some answer keys were sent: {exc}") from exc
                raise
            return ApprovalResult(session_id=session_id, state=state, option="answers")
        menu = _choices(runtime, screen)
        if menu is None or not menu.options:
            if screen.classification.more_choices:
                raise Conflict(MORE_UNREAD)
            raise Conflict("cannot read the choices on screen; answer from the terminal view")
        if option is not None and option not in {o.key for o in menu.options}:
            raise Invalid(f"no option {option!r} on screen")
        if option is None and (menu.goes_on or screen.classification.more_choices):
            raise Conflict(PICK_ONE)  # nobody picks for the owner from a part of the list
        chosen = option or runtime.choose_option(state, menu.options, self.sessions.plan_pick())
        if chosen is None:
            raise Conflict("no approving choice on screen; pick an option")
        self._pick(record, runtime, screen, menu, chosen, restricted)
        return ApprovalResult(session_id=session_id, state=state, option=chosen)

    def deny(self, session_id: str, expected: str | None = None) -> ApprovalResult:
        """Deny the prompt on screen (`expected`: as `approve`'s); or close the agent's own panel the owner opened
        (`PANEL`), read live too."""
        record = self.sessions.record(session_id)
        runtime = self._runtime(record)
        fresh = self._judged(record, runtime, self._capture(record), expected=expected)  # one capture, for both
        if fresh[1].classification.kind == PANEL:
            self._send(record, runtime.panel_close)
            return ApprovalResult(session_id=session_id, state=fresh[0], option=None)
        state, _ = self._checked(record, runtime, fresh, strict=False)
        keys = runtime.deny_keys(fresh[1].classification.rule)
        if not keys:
            raise Conflict("no key declines this prompt: choose an option or answer in the terminal")
        self._send(record, keys)
        return ApprovalResult(session_id=session_id, state=state, option=None)

    def skip_question(self, session_id: str, asked: str) -> HookState:
        """Under its input lock: leaves the question whose id is `asked` (`PendingAction.request_id`) by the deny keys,
        once. A Conflict, and no key, unless its hook, read after the screen, has that very question and the screen
        names one. Gives what its hook said of it (`SessionService.clear_question_hook`)."""
        record = self.sessions.record(session_id)
        runtime = self._runtime(record)
        if self.guarded(record):
            raise Conflict(note_of(self.sessions.live_of(record.id)))
        live = self.sessions.live_of(record.id)
        if live.pressed_at is not None and self.clock() - live.pressed_at < JUST_ANSWERED_SECONDS:
            raise Conflict(JUST_ANSWERED)
        effective, screen = self._effective(record, runtime, self._capture(record))
        hook, pending = live.hook, effective.pending  # after the screen: another may have come up in between
        if hook is None or pending is None or not hook.request_id == pending.request_id == asked:
            raise Conflict(OTHER_PROMPT)
        if not skippable(runtime, live, effective):
            raise Conflict(OTHER_PROMPT)
        with self.pressing(record.id):
            send_steps(self.sessions.tmux, record.pane, runtime.deny_keys(screen.classification.rule))
        return hook
