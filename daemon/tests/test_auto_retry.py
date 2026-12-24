from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from muxtower.errors import BoxTaken
from muxtower.infra.audit import AuditLog
from muxtower.infra.db import Database
from muxtower.runtimes.models import AgentState
from muxtower.sessions.auto_retry import AutoRetry, backoff_seconds, inspect_rollout_tail, is_transient_error
from muxtower.teams.heads import read_head
from muxtower.terminal.models import SendInput


def _db(tmp_path: Path) -> Database:
    db = Database(tmp_path / "muxtower.db")
    db.migrate()
    return db


def _write_rollout(path: Path, events: list[dict[str, Any]]) -> None:
    path.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")


class _FakeRepo:
    def __init__(self, records: dict[str, Any]) -> None:
        self._records = records

    def list(self) -> list[Any]:
        return list(self._records.values())

    def get(self, session_id: str) -> Any:
        return self._records.get(session_id)


class _FakeSessions:
    def __init__(self, records: dict[str, Any], transcripts: dict[str, str], states: dict[str, AgentState]) -> None:
        self.repo = _FakeRepo(records)
        self._transcripts = transcripts
        self._states = states
        self.live: dict[str, Any] = {
            sid: SimpleNamespace(
                hook=None,
                screen=SimpleNamespace(plain="", classification=SimpleNamespace(box_missing=True)),
            )
            for sid in records
        }

    def transcript_of(self, session_id: str) -> str | None:
        return self._transcripts.get(session_id)

    def raw_effective(self, record: Any) -> Any:
        return SimpleNamespace(state=self._states[record.id])

    def effective(self, record: Any) -> Any:
        return self.raw_effective(record)

    def runtime_of(self, record: Any) -> Any:
        return SimpleNamespace(prompt="^›")


def test_is_transient_error() -> None:
    assert is_transient_error(
        "exceeded retry limit, last status: 429 Too Many Requests, request id: abc. Try again later.",
        {"response_too_many_failed_attempts": {"http_status_code": 429}},
    )
    assert is_transient_error("stream disconnected before completion")
    assert is_transient_error("503 Service Unavailable")
    assert not is_transient_error(
        "The 'gemini-4-neon' model is not supported when using Codex with a ChatGPT account.",
        "model_not_found",
    )
    assert not is_transient_error("401 Unauthorized: invalid_api_key")
    assert not is_transient_error("API Error: safeguards flagged this session")


def test_inspect_rollout_tail(tmp_path: Path) -> None:
    p = tmp_path / "rollout.jsonl"
    _write_rollout(
        p,
        [
            {"timestamp": "2026-12-23T09:00:00Z", "type": "event_msg", "payload": {"type": "task_started"}},
            {
                "timestamp": "2026-12-23T09:01:00Z",
                "type": "event_msg",
                "payload": {
                    "type": "task_complete",
                    "turn_id": "t1",
                    "last_agent_message": None,
                    "error": {
                        "message": "exceeded retry limit, last status: 429 Too Many Requests",
                        "codex_error_info": {"response_too_many_failed_attempts": {"http_status_code": 429}},
                    },
                },
            },
        ],
    )
    kind, failure = inspect_rollout_tail(str(p))
    assert kind == "transient" and failure is not None and failure.key == "rollout:t1"

    # User interrupt after error clears retry.
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"timestamp": "2026-12-23T09:02:00Z", "type": "event_msg", "payload": {"type": "turn_aborted"}}) + "\n")
    assert inspect_rollout_tail(str(p)) == ("none", None)

    # Clean completion resets cleanly.
    with p.open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "timestamp": "2026-12-23T09:03:00Z",
                    "type": "event_msg",
                    "payload": {"type": "task_complete", "turn_id": "t2", "last_agent_message": "Done!"},
                }
            )
            + "\n"
        )
    assert inspect_rollout_tail(str(p)) == ("clean", None)


def test_auto_retry_backoff_unlimited_and_resets(tmp_path: Path) -> None:
    db = _db(tmp_path)
    audit = AuditLog(db)
    rollout = tmp_path / "r1.jsonl"
    t_wall = datetime(2026, 12, 23, 9, 10, 0, tzinfo=UTC)
    now = [1000.0]
    sent: list[tuple[str, SendInput]] = []
    box_busy = [False]

    def fake_send(sid: str, body: SendInput) -> None:
        if box_busy[0]:
            raise BoxTaken("draft in box")
        sent.append((sid, body))

    rec = SimpleNamespace(id="s1", name="demo", interrupted_at=None)
    sessions = _FakeSessions({"s1": rec}, {"s1": str(rollout)}, {"s1": AgentState.IDLE})
    retry = AutoRetry(
        sessions,  # type: ignore[arg-type]
        fake_send,
        audit,
        clock=lambda: now[0],
        wall_clock=lambda: t_wall,
    )

    # First 429 failure schedules retry #1 in 15s.
    _write_rollout(
        rollout,
        [
            {
                "timestamp": (t_wall + timedelta(seconds=1)).isoformat(),
                "type": "event_msg",
                "payload": {
                    "type": "task_complete",
                    "turn_id": "turn-1",
                    "last_agent_message": None,
                    "error": {
                        "message": "exceeded retry limit, last status: 429 Too Many Requests",
                        "codex_error_info": {"response_too_many_failed_attempts": {"http_status_code": 429}},
                    },
                },
            }
        ],
    )
    retry.tick()
    assert sent == []
    assert retry.keep_busy(rec, AgentState.IDLE) is True
    now[0] += 14.0
    retry.tick()
    assert sent == []

    # Draft in box defers without losing the retry.
    box_busy[0] = True
    now[0] += 2.0
    retry.tick()
    assert sent == []
    box_busy[0] = False
    now[0] += 6.0
    retry.tick()
    assert len(sent) == 1
    assert "auto-retry #1" in sent[0][1].text
    head = read_head(sent[0][1].text)
    assert head is not None and head.kind == "event"

    # Same failed turn does not fire a second time.
    now[0] += 120.0
    retry.tick()
    assert len(sent) == 1

    # Second consecutive 429 failure backs off to 30s, then fires retry #2.
    _write_rollout(
        rollout,
        [
            {
                "timestamp": (t_wall + timedelta(seconds=60)).isoformat(),
                "type": "event_msg",
                "payload": {
                    "type": "task_complete",
                    "turn_id": "turn-2",
                    "last_agent_message": None,
                    "error": {"message": "exceeded retry limit, last status: 429 Too Many Requests"},
                },
            }
        ],
    )
    retry.tick()
    now[0] += 29.0
    retry.tick()
    assert len(sent) == 1
    now[0] += 2.0
    retry.tick()
    assert len(sent) == 2 and "auto-retry #2" in sent[1][1].text
    assert backoff_seconds(4) == 60.0 and backoff_seconds(10) == 60.0

    # Clean completion resets backoff back to #1.
    _write_rollout(
        rollout,
        [
            {
                "timestamp": (t_wall + timedelta(seconds=120)).isoformat(),
                "type": "event_msg",
                "payload": {"type": "task_complete", "turn_id": "turn-3", "last_agent_message": "All done"},
            }
        ],
    )
    retry.tick()
    _write_rollout(
        rollout,
        [
            {
                "timestamp": (t_wall + timedelta(seconds=180)).isoformat(),
                "type": "event_msg",
                "payload": {
                    "type": "task_complete",
                    "turn_id": "turn-4",
                    "last_agent_message": None,
                    "error": {"message": "429 Too Many Requests"},
                },
            }
        ],
    )
    retry.tick()
    now[0] += 16.0
    retry.tick()
    assert len(sent) == 3 and "auto-retry #1" in sent[2][1].text

    # Manual Stop (cancel) clears a pending retry and drops keep_busy back to False.
    _write_rollout(
        rollout,
        [
            {
                "timestamp": (t_wall + timedelta(seconds=240)).isoformat(),
                "type": "event_msg",
                "payload": {
                    "type": "task_complete",
                    "turn_id": "turn-5",
                    "last_agent_message": None,
                    "error": {"message": "429 Too Many Requests"},
                },
            }
        ],
    )
    assert retry.keep_busy(rec, AgentState.ERROR) is True
    assert retry.cancel("s1") is True
    assert retry.keep_busy(rec, AgentState.ERROR) is False
    now[0] += 60.0
    retry.tick()
    assert len(sent) == 3
