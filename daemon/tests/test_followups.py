from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from muxtower.errors import Invalid, NotFound
from muxtower.followups.models import parse_delay
from muxtower.followups.schedule import FollowupWork
from muxtower.followups.store import FollowupStore
from muxtower.followups.tools import (
    CancelFollowupArgs,
    FollowupTools,
    ListFollowupsArgs,
    ScheduleFollowupArgs,
)
from muxtower.infra.audit import AuditLog
from muxtower.infra.db import Database
from muxtower.mcp.caller import CALLER, Caller
from muxtower.runtimes.models import AgentState
from muxtower.teams.heads import FOLLOWUP, read_head


def _db(tmp_path: Path) -> Database:
    db = Database(tmp_path / "muxtower.db")
    db.migrate()
    return db


def _fake_session(
    session_id: str = "s1",
    *,
    state: AgentState = AgentState.IDLE,
    archived_at: datetime | None = None,
    paused_at: datetime | None = None,
    offline: bool = False,
    needs_attention: bool = False,
    needs_you: bool = False,
) -> Any:
    return SimpleNamespace(
        id=session_id,
        state=state,
        archived_at=archived_at,
        paused_at=paused_at,
        offline=offline,
        needs_attention=needs_attention,
        needs_you=needs_you,
    )


class _FakeDirectory:
    def __init__(self, sessions: dict[str, Any]) -> None:
        self._sessions = sessions

    def find(self, session_id: str) -> Any:
        return self._sessions.get(session_id)


class _FakeTasks:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    def send(
        self,
        sender_id: str | None,
        device: str,
        to: str,
        text: str,
        from_label: str | None = None,
        wait: bool = True,
    ) -> tuple[Any, Any, str]:
        self.sent.append(
            {"sender_id": sender_id, "device": device, "to": to, "text": text, "from_label": from_label, "wait": wait}
        )
        return None, None, "queued"


def test_parse_delay() -> None:
    assert parse_delay(30) == 30
    assert parse_delay("90s") == 90
    assert parse_delay("5m") == 300
    assert parse_delay("1h30m") == 5400
    assert parse_delay("2d") == 172800
    with pytest.raises(Invalid):
        parse_delay(10)
    with pytest.raises(Invalid):
        parse_delay("8d")
    with pytest.raises(Invalid):
        parse_delay("abc")


def test_followup_head_recognized_as_event() -> None:
    head = read_head(f"[muxtower task from {FOLLOWUP}] Check pipeline")
    assert head is not None
    assert head.kind == "event"
    assert head.name == "muxtower"


def test_store_lifecycle_and_limits(tmp_path: Path) -> None:
    db = _db(tmp_path)
    store = FollowupStore(db)
    t0 = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)

    one = store.create("s1", "5m", "check review", now=t0)
    assert one.next_run_at == t0 + timedelta(minutes=5)
    assert len(store.summaries("s1")) == 1

    # One-shot completes after firing once.
    fired = store.mark_fired(one.id, now=t0 + timedelta(minutes=5))
    assert fired is not None and fired.status == "done" and fired.runs_done == 1
    assert store.summaries("s1") == []

    # Repeating follow-up reschedules until max_runs.
    rep = store.create("s1", "2m", "poll dry run", repeat=True, max_runs=2, now=t0)
    r1 = store.mark_fired(rep.id, now=t0 + timedelta(minutes=2))
    assert r1 is not None and r1.status == "pending" and r1.runs_done == 1
    assert r1.next_run_at == t0 + timedelta(minutes=4)
    r2 = store.mark_fired(rep.id, now=t0 + timedelta(minutes=4))
    assert r2 is not None and r2.status == "done" and r2.runs_done == 2

    # Cap at 5 pending per session unless replace_existing=True.
    for i in range(5):
        store.create("s2", "3m", f"task {i}", now=t0)
    with pytest.raises(Invalid):
        store.create("s2", "3m", "overflow", now=t0)
    replaced = store.create("s2", "4m", "fresh", replace_existing=True, now=t0)
    assert [s.id for s in store.summaries("s2")] == [replaced.id]

    # Reaim moves pending follow-ups to the new session id.
    moved = store.reaim("s2", "s3")
    assert len(moved) == 1 and moved[0].session_id == "s3"
    assert store.summaries("s2") == [] and len(store.summaries("s3")) == 1


def test_work_fire_defer_archive_and_run_now(tmp_path: Path) -> None:
    db = _db(tmp_path)
    store = FollowupStore(db)
    audit = AuditLog(db)
    tasks = _FakeTasks()
    t0 = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)

    sessions = {
        "idle": _fake_session("idle", state=AgentState.IDLE),
        "busy": _fake_session("busy", state=AgentState.BUSY),
        "paused": _fake_session("paused", state=AgentState.IDLE, paused_at=t0),
        "archived": _fake_session("archived", state=AgentState.IDLE, archived_at=t0),
    }
    work = FollowupWork(store, _FakeDirectory(sessions), tasks, audit)  # type: ignore[arg-type]

    f_idle = store.create("idle", "1m", "check review", repeat=True, max_runs=3, now=t0)
    f_busy = store.create("busy", "1m", "wait for busy", now=t0)
    f_paused = store.create("paused", "1m", "wait for unpause", now=t0)
    f_arch = store.create("archived", "1m", "gone", now=t0)
    f_later = store.create("idle", "30m", "future check", now=t0)

    due_time = t0 + timedelta(minutes=1)
    assert work.fire_due(now=due_time) == 1

    assert len(tasks.sent) == 1
    assert tasks.sent[0]["to"] == "idle"
    assert tasks.sent[0]["from_label"] == FOLLOWUP
    assert f"id={f_idle.id}" in tasks.sent[0]["text"]
    assert "cancel_followup" in tasks.sent[0]["text"]

    assert store.get(f_idle.id).runs_done == 1
    assert store.get(f_idle.id).status == "pending"
    assert store.get(f_busy.id).runs_done == 0 and store.get(f_busy.id).next_run_at > due_time
    assert store.get(f_paused.id).runs_done == 0 and store.get(f_paused.id).next_run_at > due_time
    assert store.get(f_arch.id).status == "cancelled"

    # Owner's Run now fires a future follow-up immediately.
    ran = work.run_now(f_later.id, actor="owner-phone", now=due_time)
    assert ran.status == "done" and ran.runs_done == 1
    assert len(tasks.sent) == 2


def test_mcp_tools_local_and_forwarded(tmp_path: Path) -> None:
    db = _db(tmp_path)
    store = FollowupStore(db)
    audit = AuditLog(db)
    directory = _FakeDirectory({"s1": _fake_session("s1")})
    tools = FollowupTools(store, directory, audit)  # type: ignore[arg-type]

    token = CALLER.set(Caller(actor="session s1", session_id="s1"))
    try:
        out = tools.schedule_followup(ScheduleFollowupArgs(delay="5m", instruction="check deploy", repeat=True))
        assert "Scheduled follow-up fu_" in out
        listed = tools.list_followups(ListFollowupsArgs())
        assert "check deploy" in listed and "0/6" in listed
        fid = store.list_for_session("s1")[0].id
        cancelled = tools.cancel_followup(CancelFollowupArgs(followup_id=fid))
        assert f"Cancelled follow-up {fid}" in cancelled
        assert "No scheduled follow-ups" in tools.list_followups(ListFollowupsArgs())
        with pytest.raises(NotFound):
            tools.cancel_followup(CancelFollowupArgs(followup_id="fu_missing"))
    finally:
        CALLER.reset(token)

    # Node forwarding delegates to the hub callback.
    forwarded: list[tuple[str, dict[str, Any], str | None]] = []

    def fake_forward(tool: str, arguments: dict[str, Any], session_id: str | None) -> str:
        forwarded.append((tool, arguments, session_id))
        return "hub-answered"

    node_tools = FollowupTools(store, directory, audit, forward=fake_forward)  # type: ignore[arg-type]
    token = CALLER.set(Caller(actor="session node1~s1", session_id="node1~s1"))
    try:
        assert (
            node_tools.schedule_followup(ScheduleFollowupArgs(delay="3m", instruction="check")) == "hub-answered"
        )
        assert forwarded[0][0] == "schedule_followup"
        assert forwarded[0][2] == "node1~s1"
    finally:
        CALLER.reset(token)
