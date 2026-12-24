"""The hub's follow-up scheduler loop: sleeps until the next due follow-up and wakes the target session via
`team_tasks.send` once it is idle (deferring when busy, paused, offline, or waiting on the owner)."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
import logging

from muxtower.errors import Conflict, Invalid, NotFound
from muxtower.followups.models import Followup
from muxtower.followups.store import FollowupStore
from muxtower.infra.audit import AuditLog
from muxtower.runtimes.models import AgentState
from muxtower.sessions.directory import SessionDirectory
from muxtower.teams.heads import FOLLOWUP
from muxtower.teams.tasks import TaskService

logger = logging.getLogger("muxtower.followups")

MAX_SLEEP = 60.0
DEFER_SECONDS = 30


def render_prompt(item: Followup, run_number: int) -> str:
    header = f"[Follow-up #{run_number}/{item.max_runs} · id={item.id}]"
    lines = [f"{header} {item.instruction}"]
    if item.repeat and run_number < item.max_runs:
        lines.append(f"(If the task is complete and no more checks are needed, call cancel_followup with id=\"{item.id}\".)")
    return "\n".join(lines)


class FollowupWork:
    def __init__(
        self,
        store: FollowupStore,
        directory: SessionDirectory,
        team_tasks: TaskService,
        audit: AuditLog,
    ) -> None:
        self.store = store
        self.directory = directory
        self.team_tasks = team_tasks
        self.audit = audit

    def next_due(self) -> datetime | None:
        return self.store.next_due()

    def fire_due(self, now: datetime | None = None) -> int:
        """Blocking. Acts on every pending follow-up whose `next_run_at <= now`."""
        ts = now or datetime.now(UTC)
        fired = 0
        for item in self.store.pending_all():
            if item.next_run_at > ts:
                break
            if self._fire(item, ts, force=False) is not None:
                fired += 1
        return fired

    def run_now(self, followup_id: str, actor: str, now: datetime | None = None) -> Followup:
        """Blocking. Immediately fires one pending follow-up (owner's 'Run now')."""
        ts = now or datetime.now(UTC)
        item = self.store.get(followup_id)
        if item.status != "pending":
            raise Invalid(f"follow-up {followup_id} is {item.status}, not pending")
        updated = self._fire(item, ts, force=True, actor=actor)
        if updated is None:
            raise Conflict(f"follow-up {followup_id} could not run right now")
        return updated

    def _fire(
        self,
        item: Followup,
        now: datetime,
        *,
        force: bool,
        actor: str = "scheduler",
    ) -> Followup | None:
        session = self.directory.find(item.session_id)
        if session is None or session.archived_at is not None:
            if force:
                raise Invalid("session is archived or gone")
            self.store.cancel(item.id, reason="session archived or gone")
            self.audit.record(actor, "followup_cancel", item.session_id, f"{item.id} (session archived)")
            return None
        if not force:
            if (
                session.offline
                or session.paused_at is not None
                or session.state == AgentState.BUSY
                or session.needs_attention
                or session.needs_you
            ):
                self.store.defer(item.id, now + timedelta(seconds=DEFER_SECONDS), now=now)
                return None
        run_number = item.runs_done + 1
        body = render_prompt(item, run_number)
        try:
            self.team_tasks.send(None, "muxtower", item.session_id, body, from_label=FOLLOWUP, wait=False)
        except (Invalid, NotFound, Conflict) as exc:
            if force:
                raise
            self.store.mark_failed(item.id, str(exc), now=now)
            self.audit.record(actor, "followup_failed", item.session_id, f"{item.id}: {exc}")
            return None
        updated = self.store.mark_fired(item.id, now=now)
        self.audit.record(actor, "followup_fire", item.session_id, f"{item.id} #{run_number}/{item.max_runs}")
        return updated


class FollowupSchedule:
    def __init__(self, work: FollowupWork, is_hub: Callable[[], bool]) -> None:
        self.work = work
        self.is_hub = is_hub
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None

    def wake(self) -> None:
        """From any thread: re-check due follow-ups immediately."""
        if self._loop is not None and self._wake is not None:
            try:
                self._loop.call_soon_threadsafe(self._wake.set)
            except RuntimeError:
                pass

    def _round(self) -> datetime | None:
        try:
            self.work.fire_due()
        except Exception:
            logger.exception("could not fire due follow-ups")
        return self.work.next_due()

    async def run_loop(self) -> None:
        self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        while True:
            due = await asyncio.to_thread(self._round) if self.is_hub() else None
            wait = MAX_SLEEP if due is None else max(0.0, min(MAX_SLEEP, (due - datetime.now(UTC)).total_seconds()))
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=wait)
            except TimeoutError:
                pass
