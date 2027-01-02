import logging
import math
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from muxtower.attachments.store import AttachmentStore, as_pasted
from muxtower.errors import (
    NOT_SEEN,
    SHOWS_DIALOG,
    AgentEnded,
    BoxInShell,
    BoxNotKnown,
    BoxTaken,
    Conflict,
    EnterWithheld,
    InputDisabled,
    NotFound,
)
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.shown import shown_is_dialog
from muxtower.runtimes.spec import ANSI, Runtime
from muxtower.sessions.monitor import Monitor
from muxtower.sessions.owner_prompt import check_pane
from muxtower.sessions.ports import SessionRecord
from muxtower.sessions.service import SessionService
from muxtower.slash.syntax import command_word
from muxtower.terminal.as_sent import PASTE_SECONDS, as_sent, is_pasted
from muxtower.terminal.images import ImageDrop
from muxtower.terminal.models import Resize, Screen, Sender, SendInput
from muxtower.terminal.submit import SubmitChecks
from muxtower.terminal.typed import Look, Typed, flat

MAX_HISTORY = 5000
# A phone's terminal view can be only a few rows tall. Width decides how text wraps and follows the
# client; height never drops below this, so an agent always has room to draw its dialogs.
MIN_ROWS = 40


LOOK_SECONDS = 0.25  # between two looks for an input box that is not seen: a redraw hides it for a moment
UNSEEN_SECONDS = 1.0  # how long it is looked for before a send is refused
STARTING_SECONDS = 5.0  # the same, for a session started in the last `STARTED_SECONDS`: its agent may still draw
STARTED_SECONDS = 60.0
DRAWN_SECONDS = 2.0  # how long a line that is sent only alone is looked for in the box, before its Enter
DRAWING_SECONDS = 0.05  # between two of those looks

SIGN_IN_ONLY = "this is a sign-in, no agent: only the owner types there"
BOX_TAKEN = "the agent's input box already holds text: send or clear it there first"
TAKEN_OR_ASKED = "its input box holds text, or a dialog shows, and muxtower can't tell which: nothing was typed"
NOT_ALONE = "typed, and its Enter was not pressed: the input box does not show it alone"
SHELL_MODE = "the agent's input box is in shell mode, where a message would run as a command: leave that there first"
logger = logging.getLogger("muxtower.terminal")


def _reads_as_dialog(runtime: Runtime, screen: str | None) -> bool:
    """By its words alone: one that only the text cursor tells to be quoted is in a draft, where nothing goes either."""
    return screen is not None and runtime.has_dialogs and shown_is_dialog(runtime.classify(ANSI.sub("", screen)))


def _works_or_asks(runtime: Runtime, screen: str, width: int | None) -> bool:
    if not runtime.has_dialogs:
        return False
    shown = runtime.classify(ANSI.sub("", screen), width=width)
    return shown.state == AgentState.BUSY or shown_is_dialog(shown)


class TerminalService:
    def __init__(
        self, sessions: SessionService, monitor: Monitor, images: ImageDrop, attachments: AttachmentStore
    ) -> None:
        self.sessions = sessions
        self.monitor = monitor
        self.images = images
        self.attachments = attachments
        self.submits = SubmitChecks(sessions, monitor)  # whether what was typed was sent (`submit.py`)
        self.sleep: Callable[[float], None] = time.sleep
        self.clock: Callable[[], float] = time.monotonic
        self._unseen: set[str] = set()  # sessions whose input box was not seen, as logged: until it is again
        self._no_cursor: set[str] = set()  # those whose cursor tmux did not say, as logged

    def screen(self, session_id: str, history: int) -> Screen:
        record = self.sessions.record(session_id)
        history = max(0, min(history, MAX_HISTORY))
        text = self.sessions.tmux.capture(record.pane)
        if text is None:
            raise NotFound("pane is gone")
        ansi = self.sessions.tmux.capture(record.pane, ansi=True, history=history)
        return Screen(session_id=session_id, text=text, ansi=ansi)

    def send(
        self,
        session_id: str,
        body: SendInput,
        sender: Sender = Sender.OWNER,
        *,
        into_dialog: bool = False,
        restricted: bool = False,
        kept_once_sent: bool = False,
        begun: Callable[[], bool] | None = None,
    ) -> None:
        """`sender`: whose words they are, which decides what they may be typed at (`_check_box`). `into_dialog`: they
        answer the dialog it shows, where no input box is. `kept_once_sent`: known across a restart only from its Enter
        on, so that none is ever pressed for it by a daemon that did not type it; and that one only while the box shows
        it alone (`_enter_alone`), else EnterWithheld. Always one paste, and only for an agent whose questions take none
        of its letters (`RuntimeConfig.resume_after_limit`). `begun`: whether its agent told of more since, asked as the
        very last thing before that Enter: then none either."""
        record = self.sessions.record(session_id)
        self.sessions.require_pane(record)
        if record.login_terminal and (restricted or sender not in (Sender.OWNER, Sender.HELD)):
            raise Conflict(SIGN_IN_ONLY)  # whatever it is, a command or a key too: no agent there would take it
        checked = pasted = False
        text = ""
        files = self.attachments.paths(session_id, body.attachments)  # each one there, before anything is typed
        if body.text is not None:
            text = as_sent(self._words(record, body, bool(files)))
            pasted = is_pasted(text) or kept_once_sent
            if kept_once_sent and not self._takes_resume(record):
                raise BoxNotKnown  # the owner's file says so now, or its link went and with it the other way in
            if body.dialog_rule is None:
                self._check_box(record, body, sender, into_dialog)
            if restricted:  # after any waits or retries, even without a box reader or with a dialog rule
                check_pane(self.sessions, record, self.sessions.runtime_of(record))
            if body.enter and body.dialog_rule is None:
                # Known as muxtower's own before a key of it goes in, whatever fails on the way.
                checked = self.submits.expect(
                    session_id,
                    record.pane,
                    self.sessions.runtime_of(record),
                    text,
                    len(body.images),
                    files,
                    pasted,
                    persist=not (restricted or kept_once_sent),
                )
        answers = body.key is not None or into_dialog  # it may answer a dialog
        if answers:
            self.sessions.live_of(session_id).pressed_at = time.monotonic()
        try:
            self._type(record, body, files, text, pasted, checked, restricted, kept_once_sent, begun)
        except EnterWithheld:
            # Let go, not given up on: no later check and no later message may press it. It counts as a draft now.
            if checked:
                self.submits.withheld(session_id)
            raise
        except Exception:
            if restricted and checked:
                self.submits.withheld(session_id)
                raise
            if not checked or not self.submits.failed(session_id, self.sessions.runtime_of(record)):
                raise
            # In the box though tmux failed: raising would have it typed again, once this one went.
            logger.warning("session %s: typing failed, yet its message is in the input box", session_id)
        finally:
            if answers:  # typing takes time: counted from its end
                self.sessions.live_of(session_id).pressed_at = time.monotonic()
        if checked:
            self.submits.pressed(session_id)
        self.monitor.wake()  # what was typed shows at once, not at the next tick

    def runs(self, record: SessionRecord) -> bool:
        """Whether it takes anything typed now (`SessionService.require_pane`)."""
        try:
            self.sessions.require_pane(record)
        except AgentEnded:
            return False
        return True

    def _type(self, record: SessionRecord, body: SendInput, files: list[Path], text: str, pasted: bool,
              checked: bool, restricted: bool, only_alone: bool,
              begun: Callable[[], bool] | None) -> None:  # fmt: skip
        """The keys and pastes of one send. `text`: its words, `pasted` or typed. `checked`: it is looked after
        (`SubmitChecks`). `only_alone`: Enter only once the box shows it, and nothing else."""
        tmux = self.sessions.tmux
        for image in body.images:  # each becomes [Image #n] in the prompt, ahead of the words
            tmux.paste(record.pane, str(self.images.save(image)))
            time.sleep(PASTE_SECONDS)
        for path in files:  # then each file's path, a space after each (`as_pasted`)
            tmux.paste(record.pane, as_pasted(path))
            time.sleep(PASTE_SECONDS)
        if body.text is not None:
            runtime = self.sessions.runtime_of(record)
            if pasted:
                tmux.paste(record.pane, text)
            elif text:
                tmux.send_text(record.pane, text)
            if body.enter:
                delay = runtime.config.enter_delay if runtime else 0.0
                # `_enter_alone` waits by itself for what was pasted.
                if pause := max(delay, PASTE_SECONDS if pasted and not only_alone else 0.0):
                    time.sleep(pause)
                if pasted and checked and runtime is not None and not only_alone:
                    self.submits.pasted(record.id, runtime)
                if restricted:
                    try:
                        check_pane(self.sessions, record, runtime)
                    except Exception as exc:
                        raise Conflict("text was typed but Enter was withheld: check the screen") from exc
                try:
                    if only_alone:
                        self._enter_alone(record, runtime, text, begun)
                    else:
                        tmux.send_key(record.pane, "Enter")
                except EnterWithheld:
                    raise
                except Exception:
                    if not checked:
                        raise
                    # The words are in the box: failing here would have them typed again after themselves. The
                    # check presses it again, or says they were not sent.
                    logger.warning("session %s: Enter failed, looked at again", record.id)
        elif body.key is not None:
            tmux.send_key(record.pane, body.key)

    def _enter_alone(self, record: SessionRecord, runtime: Runtime | None, text: str,
                     begun: Callable[[], bool] | None) -> None:  # fmt: skip
        """Enter, once the input box shows `text`, just typed, and nothing else. Blocking, `DRAWN_SECONDS` at most.
        An agent may draw it late, so a box without it, or none, is looked at again. One capture must say all of it:
        what stands in the box, that it is a box that takes a message (`BoxState.TAKEN`), and that its agent neither
        works nor asks, as one that a command of its own woke just now. Then `begun`, which may know sooner than the
        screen. EnterWithheld at once with the owner's text around it, in shell mode (it would run as a command), or at
        an agent that went on; and when it was not seen in time. Nothing is taken out of the box. By a note of its own:
        `submits` learns nothing from it.
        The Enter is pressed only while the cursor and the size are as that capture had them
        (`TmuxPort.press_enter_at`); a letter drawn since has moved the cursor, and all of it is looked at again. What
        its agent has not drawn yet is not seen. Any other error: it is not known whether it was pressed, and nothing
        here presses again."""
        line = Typed(record.pane, flat(text), 0, math.inf)
        line.lines, line.chars = text.count("\n") + text.count("\r"), len(text)
        until, look, state = self.clock() + DRAWN_SECONDS, Look.NO_BOX, BoxState.NOT_KNOWN
        went_on = moved = False
        while runtime is not None:
            place: str | None = None  # that of a look at which all was well
            try:
                captured = self.sessions.tmux.capture_box_sized(record.pane)
                box = captured[:2] if captured is not None else None
                look = line.look(runtime, runtime.typed_text(*box) if box is not None else None)
                state = runtime.box_state(box)
                went_on = captured is not None and _works_or_asks(runtime, captured[0], captured[2])
                if captured is not None and look is Look.HELD and state is BoxState.TAKEN and not went_on:
                    went_on = begun is not None and begun()
                    place = captured[3] if not went_on else None
            except Exception as exc:
                raise EnterWithheld(NOT_ALONE) from exc
            if place is not None:  # outside of that `try`: an error here may come after the Enter
                if self.sessions.tmux.press_enter_at(record.pane, place):
                    return
                moved = True
            if went_on or state is BoxState.SHELL or look is Look.JOINED or self.clock() >= until:
                break
            self.sleep(DRAWING_SECONDS)
        logger.warning(
            "session %s: its line is not sent: %s, its box %s%s%s",
            record.id, look.value, state.value, ", and its agent went on" if went_on else "",
            ", changed between a look and its Enter" if moved else "",
        )  # fmt: skip
        raise EnterWithheld(NOT_ALONE)

    def _takes_resume(self, record: SessionRecord) -> bool:
        runtime = self.sessions.runtime_of(record)
        return runtime is not None and runtime.resumes_in_pane

    def _words(self, record: SessionRecord, body: SendInput, files: bool) -> str:
        """What is typed for `body.text`: a picture sent alone gets the runtime's words for it."""
        text = body.text or ""
        if not (body.enter and body.dialog_rule is None and body.images) or files or text.strip():
            return text
        runtime = self.sessions.runtime_of(record)
        return (runtime.config.image_only_text if runtime else None) or text

    def box_state(self, session_id: str, *, wait: bool = True) -> BoxState:
        """Blocking. What its agent's input box holds now; EMPTY for a runtime that says nothing of it
        (`Runtime.reads_box`). `wait`: one not seen is looked for a moment longer."""
        record = self.sessions.record(session_id)
        runtime = self.sessions.runtime_of(record)
        if runtime is None or not (runtime.reads_box or runtime.draft_unknown):
            return BoxState.EMPTY
        state, _ = self._look_at_box(record, runtime, message=False, wait=wait)
        self._note_box(session_id, state)
        return state

    def shows_dialog(self, session_id: str) -> bool:
        """Blocking. Whether its screen now reads as a dialog by its words, as `_check_box` will take it."""
        record = self.sessions.record(session_id)
        runtime = self.sessions.runtime_of(record)
        captured = self.sessions.tmux.capture_box(record.pane) if runtime is not None else None
        return runtime is not None and captured is not None and _reads_as_dialog(runtime, captured[0])

    def _check_box(self, record: SessionRecord, body: SendInput, sender: Sender, into_dialog: bool) -> None:
        """A message is typed only into an input box seen to be empty, as the runtime reads it (`SubmitConfig`), on
        one capture right before the keys. Refused otherwise (409), nothing typed:
        - it holds text (a draft, a message whose Enter was lost): that would be sent with it, as one. A message of
          muxtower's own still there, given up on, is sent first for a teammate's (`SubmitChecks.push`), so it never
          holds back what follows it; the owner sees it waiting, and decides.
        - a dialog, or a draft that quotes one, shows below it, and nothing tells which (`Runtime.draft_unknown`): as if
          it held text.
        - it is in shell mode, empty or not: a message would run as a command. No word of the owner's passes this.
        - it takes no messages (`SubmitConfig.disabled`): a teammate's would be lost. Not a command, which such a box
          can still take, nor the owner's own words: the agent answers those itself, before their eyes.
        - it is not seen (`BoxState.NOT_KNOWN`): whose words they are decides. The owner's go all the same once they say
          so (`SendInput.box_unseen_ok`); anyone else's wait, a slash command too: its Enter could answer a dialog that
          no rule knows. Not asked of a slash command the owner sends now, of words put there without an Enter, or of an
          answer to a dialog (which nobody else's slash command is). But none of these, an answer apart, goes to a
          screen that reads as a dialog by its words: one that came up since the session was last looked at."""
        runtime = self.sessions.runtime_of(record)
        if runtime is None or not (runtime.reads_box or runtime.draft_unknown):
            return
        if record.login_terminal and sender is Sender.OWNER:
            return  # no agent runs there, only its CLI's sign-in, waiting for the owner's code: it has no input box
        command = command_word(body.text or "", compat=False) is not None
        owners = sender is Sender.OWNER
        allowed = owners and body.box_unseen_ok is True
        unseen_ok = allowed or not body.enter or (owners if command else into_dialog)
        message = sender is Sender.TEAM and not command
        # One already said not to be seen is not waited for again at each round of what is held for it.
        wait = sender is Sender.OWNER or (sender is Sender.TEAM and record.id not in self._unseen)
        state, screen = self._look_at_box(record, runtime, message=message, wait=wait and not unseen_ok)
        if state is BoxState.TAKEN and sender is Sender.TEAM and self.submits.push(record, runtime):
            state, screen = self._look_at_box(record, runtime, message=message, wait=not unseen_ok)
        if state is BoxState.TAKEN:
            raise BoxTaken(TAKEN_OR_ASKED if runtime.draft_unknown else BOX_TAKEN)
        if state is BoxState.SHELL:
            raise BoxInShell(SHELL_MODE)
        if state is BoxState.DISABLED:
            raise InputDisabled
        if state is BoxState.NOT_KNOWN and unseen_ok:
            if not into_dialog and _reads_as_dialog(runtime, screen):
                raise Conflict(SHOWS_DIALOG)
            return
        self._note_box(record.id, state)
        if state is BoxState.NOT_KNOWN:
            raise BoxNotKnown

    def _look_at_box(
        self, record: SessionRecord, runtime: Runtime, *, message: bool, wait: bool
    ) -> tuple[BoxState, str | None]:
        """The state on the last capture taken, never on an earlier one; and that screen (None: no capture)."""
        started = (datetime.now(UTC) - record.created_at).total_seconds()
        seconds = STARTING_SECONDS if started < STARTED_SECONDS else UNSEEN_SECONDS
        looks = round(seconds / LOOK_SECONDS) if wait else 0
        while True:
            captured = self.sessions.tmux.capture_box(record.pane)
            self.note_cursor(record.id, runtime, captured)
            state = runtime.box_state(captured, message=message)
            if state is BoxState.NOT_KNOWN and not runtime.reads_box:
                state = BoxState.EMPTY  # its file says nothing of its box, and no draft may quote a dialog there
            if state is not BoxState.NOT_KNOWN or looks <= 0:
                return state, captured[0] if captured is not None else None
            looks -= 1
            self.sleep(LOOK_SECONDS)

    def note_cursor(
        self, session_id: str, runtime: Runtime, captured: tuple[str, tuple[int, int] | None] | None
    ) -> None:
        """Said once in the log when tmux gives no cursor for a box that is told by it: an empty one is then taken for
        one that has the keys, a menu over it or not."""
        if captured is None or captured[1] is not None or not runtime.asks_cursor or session_id in self._no_cursor:
            return
        self._no_cursor.add(session_id)
        logger.warning("session %s: tmux gave no cursor: a menu over its empty input box would not be seen", session_id)

    def _note_box(self, session_id: str, state: BoxState) -> None:
        """Said once in the log while it is not seen, without a word of its screen."""
        if state is not BoxState.NOT_KNOWN:
            self._unseen.discard(session_id)
        elif session_id not in self._unseen:
            self._unseen.add(session_id)
            logger.warning("session %s: %s: messages for it wait", session_id, NOT_SEEN)

    def resize(self, session_id: str, body: Resize) -> None:
        """Fit the pane to a viewer. Any session may be resized because release() gives the size back."""
        record = self.sessions.record(session_id)
        if not self.sessions.has_pane(record):
            raise AgentEnded("its agent has ended: its terminal was not resized")
        self.sessions.tmux.resize(record.pane, body.cols, max(body.rows, MIN_ROWS))

    def release(self, session_id: str) -> None:
        """The viewer left or stopped fitting: hand the size back to attached terminals, if its pane is still there."""
        record = self.sessions.record(session_id)
        if self.sessions.has_pane(record):
            self.sessions.tmux.release_size(record.pane)
