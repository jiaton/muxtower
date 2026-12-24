"""MCP tools letting any agent schedule, inspect, and cancel delayed/repeating follow-up check-ins for its own
session (kept on the hub; a node forwards to its hub via `hub.team_tool`)."""

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from muxtower.errors import Invalid, Unavailable
from muxtower.followups.models import MAX_INSTRUCTION, MAX_RUNS, format_delay
from muxtower.followups.store import FollowupStore
from muxtower.infra.audit import AuditLog
from muxtower.mcp.caller import CALLER
from muxtower.mcp.team_tools import Forward
from muxtower.mcp.tool import Tool
from muxtower.sessions.directory import SessionDirectory


class ScheduleFollowupArgs(BaseModel):
    delay: str | int = Field(
        description="Wait duration before waking this session, e.g. '3m', '5m', '90s', '1h', or integer seconds (30s..7d)."
    )
    instruction: str = Field(
        min_length=1,
        max_length=MAX_INSTRUCTION,
        description="Concrete check or follow-up action to run when woken up (e.g. check pipeline/review status and proceed).",
    )
    repeat: bool = Field(
        default=False,
        description="If true, keep checking at the same delay interval until max_runs is reached or cancel_followup is called.",
    )
    max_runs: int | None = Field(
        default=None,
        ge=1,
        le=MAX_RUNS,
        description="Maximum number of follow-up wakeups (default 1 when repeat=false, 6 when repeat=true; max 20).",
    )
    replace_existing: bool = Field(
        default=False,
        description="Cancel this session's previous pending follow-ups before scheduling this one.",
    )


class ListFollowupsArgs(BaseModel):
    include_finished: bool = Field(default=False, description="Also include recently completed/cancelled follow-ups.")


class CancelFollowupArgs(BaseModel):
    followup_id: str | None = Field(
        default=None,
        description="Follow-up ID (e.g. 'fu_…') to cancel, or omit / pass 'all' to cancel all pending follow-ups for this session.",
    )


def _relative(when: datetime, now: datetime) -> str:
    sec = max(0, int((when - now).total_seconds()))
    if sec < 60:
        return f"in {sec}s"
    if sec < 3600:
        return f"in {sec // 60}m"
    return f"in {sec // 3600}h {(sec % 3600) // 60}m"


class FollowupTools:
    def __init__(
        self,
        store: FollowupStore,
        directory: SessionDirectory,
        audit: AuditLog,
        forward: Forward | None = None,
    ) -> None:
        self.store = store
        self.directory = directory
        self.audit = audit
        self.forward = forward

    def tools(self) -> list[Tool]:
        return [
            Tool(
                "schedule_followup",
                "Schedule muxtower's built-in scheduler to wake this session later (or repeatedly) to check an async "
                "result—such as a CI/PPE deploy, code review, training job, or Dry Run—and continue automatically "
                "without keeping the turn open. Defers automatically if the session is busy or waiting on the owner.",
                ScheduleFollowupArgs,
                self.schedule_followup,
            ),
            Tool(
                "list_followups",
                "List scheduled follow-ups for this session.",
                ListFollowupsArgs,
                self.list_followups,
            ),
            Tool(
                "cancel_followup",
                "Cancel one scheduled follow-up by ID (or omit / pass 'all' to cancel all pending follow-ups for this session).",
                CancelFollowupArgs,
                self.cancel_followup,
            ),
        ]

    def _caller_session(self) -> str:
        caller = CALLER.get()
        if caller.session_id is None:
            raise Invalid("only a session can schedule follow-ups for itself")
        return caller.session_id

    def _forward(self, name: str, args: BaseModel) -> str | None:
        if self.forward is None:
            return None
        caller = CALLER.get()
        if caller.session_id is None:
            raise Invalid("only a session can schedule follow-ups for itself")
        try:
            return self.forward(name, args.model_dump(mode="json"), caller.session_id)
        except Unavailable as exc:
            raise Unavailable(f"{exc} (follow-ups are kept on the hub)") from exc

    def schedule_followup(self, args: ScheduleFollowupArgs) -> str:
        if (answered := self._forward("schedule_followup", args)) is not None:
            return answered
        session_id = self._caller_session()
        session = self.directory.find(session_id)
        if session is not None and session.archived_at is not None:
            raise Invalid("cannot schedule follow-up on an archived session")
        item = self.store.create(
            session_id,
            args.delay,
            args.instruction,
            repeat=args.repeat,
            max_runs=args.max_runs,
            replace_existing=args.replace_existing,
        )
        self.audit.record(
            f"session {session_id}",
            "followup_create",
            session_id,
            f"{item.id} delay={format_delay(item.delay_seconds)} max_runs={item.max_runs}",
        )
        now = datetime.now(UTC)
        cadence = (
            f"repeating every {format_delay(item.delay_seconds)}, up to {item.max_runs} runs"
            if item.repeat
            else f"once after {format_delay(item.delay_seconds)}"
        )
        return (
            f"Scheduled follow-up {item.id} ({cadence}; next wakeup {_relative(item.next_run_at, now)} at "
            f"{item.next_run_at.astimezone():%H:%M %Z}). You can finish this turn now; muxtower will wake this "
            "session automatically when it is due."
        )

    def list_followups(self, args: ListFollowupsArgs) -> str:
        if (answered := self._forward("list_followups", args)) is not None:
            return answered
        session_id = self._caller_session()
        items = self.store.list_for_session(session_id, include_finished=args.include_finished)
        if not items:
            return "No scheduled follow-ups for this session."
        now = datetime.now(UTC)
        lines: list[str] = []
        for item in items:
            timing = (
                f"next {_relative(item.next_run_at, now)} ({item.next_run_at.astimezone():%H:%M %Z})"
                if item.status == "pending"
                else item.status
            )
            preview = " ".join(item.instruction.split())
            if len(preview) > 120:
                preview = preview[:119] + "…"
            lines.append(
                f"{item.id} · {item.status} · {item.runs_done}/{item.max_runs} · "
                f"every {format_delay(item.delay_seconds)} · {timing} · {preview}"
            )
        return "\n".join(lines)

    def cancel_followup(self, args: CancelFollowupArgs) -> str:
        if (answered := self._forward("cancel_followup", args)) is not None:
            return answered
        session_id = self._caller_session()
        fid = (args.followup_id or "").strip()
        if not fid or fid.lower() == "all":
            cancelled = self.store.cancel_session(session_id, reason="cancelled by session")
            if not cancelled:
                return "No pending follow-ups to cancel."
            for item in cancelled:
                self.audit.record(f"session {session_id}", "followup_cancel", session_id, item.id)
            return f"Cancelled {len(cancelled)} pending follow-up(s): {', '.join(i.id for i in cancelled)}."
        item = self.store.cancel(fid, session_id=session_id, reason="cancelled by session")
        self.audit.record(f"session {session_id}", "followup_cancel", session_id, item.id)
        return f"Cancelled follow-up {item.id}."
