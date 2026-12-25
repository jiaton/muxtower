"""Per-session auto-approve. Acts only on states the runtime marks safe, only when the dialog is
recognised on the live screen (strict), and never for a session the owner has not opted in.

An agent may ignore keys for a moment after it draws a dialog (Claude Code 2.1.358: about 150 ms), and its hook tells of
the dialog sooner than that. So a dialog is pressed only once it has been up for a while, and looked at again after."""

import asyncio
import logging
from typing import Any

from muxtower.approval.service import ApprovalService
from muxtower.errors import Conflict, KeysSent
from muxtower.infra.audit import AuditLog
from muxtower.infra.bus import EventBus
from muxtower.infra.tmux import TmuxError
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Classification
from muxtower.sessions.live import same_dialog

logger = logging.getLogger("muxtower.auto_approve")
RETRY_SECONDS = 0.5
RETRY_FOR_SECONDS = 6.0
SETTLE_SECONDS = 0.3  # how long a dialog is up, at least, before it is pressed
CHECK_SECONDS = 1.0  # when a pressed one is looked at again; it is never pressed twice


def _may_be(pressed: Classification, shown: Classification) -> bool:
    """`same_dialog`, or nothing on the screen says it is another: the same question, all above it cut off."""
    if same_dialog(pressed, shown):
        return True
    a, b = pressed.asks, shown.asks
    return bool((pressed.part or shown.part) and a and b and a[1] == b[1] and not (a[0] and b[0]))


class AutoApprover:
    def __init__(self, approvals: ApprovalService, audit: AuditLog) -> None:
        self.approvals = approvals
        self.audit = audit
        self._running: dict[str, asyncio.Task[None]] = {}  # by session: one at a time
        self._again: set[str] = set()  # told of once more while it runs
        # By session: the dialog a key was sent for, till it is seen gone after it. Never pressed again, however often
        # it is told of or the screen shows something else for a moment: its key may still be waiting to be read.
        self._pressed: dict[str, Classification] = {}

    def _eligible(self, session_id: str) -> bool:
        sessions = self.approvals.sessions
        record = sessions.repo.get(session_id)
        if record is None or not record.auto_approve or sessions.live_of(session_id).shared:
            return False
        runtime = sessions.runtime_of(record)
        state = sessions.effective(record).state
        return runtime is not None and state in runtime.config.auto_approve_states

    def _dialog(self, session_id: str) -> Classification | None:
        """The dialog to approve that is on the screen now, read afresh; None when there is none."""
        sessions = self.approvals.sessions
        record = sessions.repo.get(session_id)
        runtime = sessions.runtime_of(record) if record else None
        captured = sessions.tmux.capture_sized(record.pane) if record else None
        if runtime is None or captured is None:
            return None
        text, width, cursor = captured
        found = runtime.classify(text, width=width, cursor=cursor)
        return found if found.state in runtime.config.auto_approve_states else None

    def _press(self, session_id: str, dialog: Classification) -> AgentState | None:
        """The state it was approved in; None when nothing was pressed: turned off since, or not to be answered now."""
        if not self._eligible(session_id):
            return None
        before = self._pressed.get(session_id)
        self._pressed[session_id] = dialog
        try:
            with self.approvals.unwaited(session_id):
                return self.approvals.approve(session_id, None, True).state
        except KeysSent:  # it stays `_pressed`: the owner's
            self.audit.record("auto-approve", "approve-unconfirmed", session_id, f"state={dialog.state}")
            raise
        except Conflict:  # refused before any key
            if before is None:
                del self._pressed[session_id]
            else:
                self._pressed[session_id] = before
            return None
        except TmuxError:  # perhaps halfway through its keys
            self.audit.record("auto-approve", "approve-unconfirmed", session_id, f"state={dialog.state}")
            raise

    async def _try(self, session_id: str) -> tuple[Classification, AgentState] | None:
        """Presses the dialog that waits, once it has been up for SETTLE_SECONDS. What was pressed, and its state."""
        for _ in range(int(RETRY_FOR_SECONDS / RETRY_SECONDS)):
            if not await asyncio.to_thread(self._eligible, session_id):  # the database: off the loop
                return None
            seen = await asyncio.to_thread(self._dialog, session_id)
            if seen is not None:
                pressed = self._pressed.get(session_id)
                if pressed is not None and _may_be(pressed, seen):
                    return None  # the owner's
                await asyncio.sleep(SETTLE_SECONDS)
                now = await asyncio.to_thread(self._dialog, session_id)
                if now is not None and same_dialog(seen, now):
                    try:
                        state = await asyncio.to_thread(self._press, session_id, now)
                    except KeysSent as exc:
                        logger.warning("auto-approve: %s not confirmed (%s): left to the owner", session_id, exc)
                        return None
                    if state is not None:
                        return now, state
            await asyncio.sleep(RETRY_SECONDS)
        return None

    async def _approve(self, session_id: str) -> None:
        """Approves the dialog that waits, and each one after it."""
        while (pressed := await self._try(session_id)) is not None:
            if not await self._answered(session_id, *pressed):
                return

    async def _answered(self, session_id: str, dialog: Classification, state: AgentState) -> bool:
        """Whether the dialog, pressed once, was then seen gone: only that is recorded as approved. One that stays is
        never pressed again: an agent that reads no keys for a while would take each of them later, for whatever it
        shows then."""
        action = "approve-unconfirmed"  # what is recorded, unless the screen says more: also when the daemon stops now
        try:
            await asyncio.sleep(CHECK_SECONDS)
            stays = await asyncio.to_thread(self._stays, session_id, dialog)
            if stays is not None:
                action = "approve-not-taken" if stays else "approve"
        finally:
            self.audit.record("auto-approve", action, session_id, f"state={state}")
        if action == "approve":
            self._pressed.pop(session_id, None)
            return True
        self._again.discard(session_id)  # what it was told meanwhile was of this very dialog
        logger.warning("auto-approve: %s pressed once, %s: left to the owner", session_id, action)
        return False

    def _stays(self, session_id: str, dialog: Classification) -> bool | None:
        """Whether that dialog is still on the screen; None when the screen cannot be read: no pane, no session."""
        sessions = self.approvals.sessions
        record = sessions.repo.get(session_id)
        runtime = sessions.runtime_of(record) if record else None
        if record is None or runtime is None:
            return None
        try:
            sessions.require_pane(record)
            captured = sessions.tmux.capture_sized(record.pane)
        except (Conflict, TmuxError):
            return None
        if captured is None or not captured[0].strip():
            return None
        text, width, cursor = captured
        return _may_be(dialog, runtime.classify(text, width=width, cursor=cursor))

    async def _run(self, session_id: str) -> None:
        try:
            while True:
                self._again.discard(session_id)
                try:
                    await self._approve(session_id)
                except Exception:
                    logger.exception("auto-approve failed for %s", session_id)
                if session_id not in self._again:
                    return
        finally:
            self._running.pop(session_id, None)  # with no wait since that look: nothing told is missed

    def _start(self, session_id: str) -> None:
        """One task a session, however often it is told of: a dialog that stays holds up no other session's."""
        if session_id in self._running:
            self._again.add(session_id)
            return
        self._running[session_id] = asyncio.create_task(self._run(session_id))

    async def run_loop(self, bus: EventBus) -> None:
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("attention:*", queue)
        try:
            while True:
                topic, _ = await queue.get()
                self._start(topic.split(":", 1)[1])
        finally:
            running = list(self._running.values())
            for task in running:
                task.cancel()
            await asyncio.gather(*running, return_exceptions=True)  # none outlives the daemon's loop
