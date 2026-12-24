"""Automatic retry for sessions whose turn was cut off by a transient provider/network error (such as Codex's
'exceeded retry limit, last status: 429 Too Many Requests' or a dropped stream).

Runs locally on each daemon inside `monitor.after_tick`, reading the tail of the session's rollout JSONL (cached
by mtime+size so unchanged files cost zero I/O) with a screen/hook fallback when in ERROR state. Retries with
gentle backoff (15s -> 30s -> 45s -> 60s...) until the turn succeeds or the owner pauses/interrupts/archives."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
import logging
import os
import re
import threading
import time
from typing import Any

from muxtower.errors import BoxTaken
from muxtower.infra.audit import AuditLog
from muxtower.runtimes.models import AgentState
from muxtower.sessions.service import SessionService
from muxtower.teams.heads import events_head
from muxtower.terminal.models import SendInput

logger = logging.getLogger("muxtower.auto_retry")

TAIL_BYTES = 65536
STALE_FAILURE_SECONDS = 300.0  # ignore historical failures older than 5m on first sighting after restart
RETRY_STEP_SECONDS = 15.0
MAX_BACKOFF_SECONDS = 60.0
BROWSER_COMPLETE_RETRY_SECONDS = 3.0
MAX_BROWSER_COMPLETE_RETRIES = 3
BOX_TAKEN_DEFER_SECONDS = 5.0
_BROWSER_COMPLETE_RE = re.compile(r'(?:^|\n)\s*::browser-complete\{title="[^"\n]+"\}\s*$')

TRANSIENT_HTTP_CODES = frozenset({408, 429, 500, 502, 503, 504, 529})

_PERMANENT_RE = re.compile(
    r"model_not_found|not supported when using|invalid[_ ]api[_ ]key|unauthorized|401\b|403\b|"
    r"forbidden|context_length_exceeded|maximum context length|insufficient_quota|billing|safeguards",
    re.IGNORECASE,
)
_TRANSIENT_RE = re.compile(
    r"exceeded retry limit|\b429\b|too many requests|rate[_ ]?limit|try again later|"
    r"overloaded|stream disconnected|connection reset|connection closed|broken pipe|"
    r"bad gateway|service unavailable|gateway timeout|\b50[0234]\b|\b529\b|"
    r"timed out|timeout|econnreset|internal server error|response_too_many_failed_attempts",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TransientFailure:
    key: str
    reason: str
    at: datetime | None = None
    kind: str = "provider"


@dataclass
class _PendingRetry:
    key: str
    reason: str
    attempt: int
    retry_at: float
    kind: str = "provider"


def _extract_http_status(info: Any) -> int | None:
    if isinstance(info, dict):
        code = info.get("http_status_code")
        if isinstance(code, int):
            return code
        for val in info.values():
            found = _extract_http_status(val)
            if found is not None:
                return found
    return None


def is_transient_error(message: str | None, info: Any = None) -> bool:
    """True for transient rate-limit/5xx/network errors; False for permanent auth/model/context errors."""
    text = (message or "").strip()
    info_text = json.dumps(info, sort_keys=True) if info is not None else ""
    combined = f"{text} {info_text}".strip()
    if not combined:
        return False
    if _PERMANENT_RE.search(combined):
        return False
    code = _extract_http_status(info)
    if code is not None:
        return code in TRANSIENT_HTTP_CODES
    return bool(_TRANSIENT_RE.search(combined))


def _short_reason(message: str | None) -> str:
    one = " ".join((message or "transient provider error").split())
    return one if len(one) <= 140 else one[:139] + "…"


def _parse_ts(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def inspect_rollout_tail(path: str) -> tuple[str, TransientFailure | None]:
    """Inspect the tail of a Codex rollout JSONL.
    Returns ('transient', failure), ('clean', None), ('permanent', None), or ('none', None)."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            start = max(0, size - TAIL_BYTES)
            fh.seek(start)
            chunk = fh.read()
    except OSError:
        return "none", None
    lines = chunk.splitlines()
    if start > 0 and lines:
        lines = lines[1:]
    for raw in reversed(lines):
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(obj, dict):
            continue
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue
        ptype = payload.get("type")
        if ptype == "task_complete":
            err = payload.get("error")
            last_msg = payload.get("last_agent_message")
            if isinstance(last_msg, str) and _BROWSER_COMPLETE_RE.search(last_msg):
                turn_id = payload.get("turn_id") or payload.get("root_turn_id") or obj.get("timestamp") or "marker"
                return "transient", TransientFailure(
                    key=f"browser-complete:{turn_id}",
                    reason="turn ended prematurely after ::browser-complete",
                    at=_parse_ts(obj.get("timestamp") if isinstance(obj.get("timestamp"), str) else None),
                    kind="browser-complete",
                )
            if err is None or last_msg:
                return "clean", None
            if isinstance(err, dict):
                msg = err.get("message") if isinstance(err.get("message"), str) else str(err)
                info = err.get("codex_error_info")
            else:
                msg, info = str(err), None
            if is_transient_error(msg, info):
                turn_id = payload.get("turn_id") or payload.get("root_turn_id") or obj.get("timestamp") or msg
                return "transient", TransientFailure(
                    key=f"rollout:{turn_id}",
                    reason=_short_reason(msg),
                    at=_parse_ts(obj.get("timestamp") if isinstance(obj.get("timestamp"), str) else None),
                )
            return "permanent", None
        if ptype in ("task_started", "turn_started", "turn_aborted"):
            return "none", None
        if ptype == "item_completed":
            item = payload.get("item")
            if isinstance(item, dict) and item.get("type") in ("UserMessage", "AgentMessage"):
                return "none", None
    return "none", None


def _screen_transient_failure(
    screen_plain: str | None, hook_detail: str | None, hook_msg: str | None
) -> TransientFailure | None:
    """Fallback detector for non-rollout runtimes (e.g. Claude Code StopFailure) when in ERROR state."""
    candidates = [hook_detail, hook_msg]
    if screen_plain:
        tail_lines = [line.strip() for line in screen_plain.splitlines() if line.strip()][-12:]
        candidates.append("\n".join(tail_lines))
    for text in candidates:
        if text and is_transient_error(text):
            digest = hashlib.sha1(text.encode("utf-8", errors="ignore")).hexdigest()[:12]
            return TransientFailure(key=f"error:{digest}", reason=_short_reason(text), at=None)
    return None


def backoff_seconds(attempt: int) -> float:
    return min(MAX_BACKOFF_SECONDS, RETRY_STEP_SECONDS * max(1, attempt))


class AutoRetry:
    def __init__(
        self,
        sessions: SessionService,
        send_input: Callable[[str, SendInput], None],
        audit: AuditLog,
        *,
        input_lock: Callable[[str], threading.Lock] | None = None,
        is_paused: Callable[[str], bool] | None = None,
        on_changed: Callable[[], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.sessions = sessions
        self.send_input = send_input
        self.audit = audit
        self.input_lock = input_lock
        self.is_paused = is_paused
        self.on_changed = on_changed
        self.clock = clock
        self.wall_clock = wall_clock
        self._started_wall = wall_clock()
        self._lock = threading.Lock()
        self._file_cache: dict[str, tuple[str, int, int, str, TransientFailure | None]] = {}
        self._handled: dict[str, set[str]] = {}
        self._attempts: dict[str, int] = {}
        self._pending: dict[str, _PendingRetry] = {}

    def cancel(self, session_id: str) -> bool:
        """Cancel any pending auto-retry for `session_id` (called when the owner hits Stop/Pause).
        Returns True if a pending retry was cancelled."""
        with self._lock:
            pending = self._pending.pop(session_id, None)
            if pending is not None:
                self._handled.setdefault(session_id, set()).add(pending.key)
                self._attempts.pop(session_id, None)
        if pending is not None:
            self.audit.record("owner", "auto_retry_cancel", session_id, f"attempt={pending.attempt}")
            logger.info("session %s: cancelled pending auto-retry #%d", session_id, pending.attempt)
            if self.on_changed is not None:
                self.on_changed()
            return True
        return False

    def _evaluate(self, record: Any, raw_state: AgentState) -> _PendingRetry | None:
        """Inspect `record` under its underlying CLI state and return an active pending retry if one should run."""
        if record.interrupted_at:
            with self._lock:
                self._pending.pop(record.id, None)
            return None
        if self.is_paused is not None and self.is_paused(record.id):
            with self._lock:
                self._pending.pop(record.id, None)
            return None
        if raw_state == AgentState.BUSY:
            with self._lock:
                self._pending.pop(record.id, None)
            return None
        if raw_state not in (AgentState.IDLE, AgentState.ERROR):
            return None

        kind, failure = self._detect(record.id, raw_state)
        if kind == "clean":
            with self._lock:
                self._attempts.pop(record.id, None)
                self._pending.pop(record.id, None)
            return None
        if kind != "transient" or failure is None:
            with self._lock:
                self._pending.pop(record.id, None)
            return None

        now_mono = self.clock()
        now_wall = self.wall_clock()
        with self._lock:
            handled = self._handled.setdefault(record.id, set())
            if failure.key in handled:
                return None
            if (
                failure.at is not None
                and failure.at < self._started_wall
                and (now_wall - failure.at).total_seconds() > STALE_FAILURE_SECONDS
            ):
                handled.add(failure.key)
                return None
            if failure.kind == "browser-complete" and self._attempts.get(record.id, 0) >= MAX_BROWSER_COMPLETE_RETRIES:
                handled.add(failure.key)
                return None
            pending = self._pending.get(record.id)
            if pending is None or pending.key != failure.key:
                attempt = self._attempts.get(record.id, 0) + 1
                delay = BROWSER_COMPLETE_RETRY_SECONDS if failure.kind == "browser-complete" else backoff_seconds(attempt)
                pending = _PendingRetry(
                    key=failure.key,
                    reason=failure.reason,
                    attempt=attempt,
                    retry_at=now_mono + delay,
                    kind=failure.kind,
                )
                self._pending[record.id] = pending
                logger.info(
                    "session %s (%s): detected transient error (%s); scheduling auto-retry #%d in %.0fs",
                    record.id,
                    record.name,
                    failure.reason,
                    attempt,
                    delay,
                )
            return pending

    def keep_busy(self, record: Any, raw_state: AgentState) -> bool:
        """Called during effective-state merging so a session waiting for auto-retry stays in `working` (BUSY)
        instead of flickering to `idle` or `error`."""
        return self._evaluate(record, raw_state) is not None

    def _inspect_rollout(self, session_id: str, path: str) -> tuple[str, TransientFailure | None]:
        try:
            st = os.stat(path)
        except OSError:
            return "none", None
        cached = self._file_cache.get(session_id)
        if cached is not None and cached[0] == path and cached[1] == st.st_mtime_ns and cached[2] == st.st_size:
            return cached[3], cached[4]
        kind, failure = inspect_rollout_tail(path)
        self._file_cache[session_id] = (path, st.st_mtime_ns, st.st_size, kind, failure)
        return kind, failure

    def _detect(self, session_id: str, eff_state: AgentState) -> tuple[str, TransientFailure | None]:
        transcript = self.sessions.transcript_of(session_id)
        if transcript:
            kind, failure = self._inspect_rollout(session_id, transcript)
            if kind != "none":
                return kind, failure
        if eff_state == AgentState.ERROR:
            live = self.sessions.live.get(session_id)
            hook = live.hook if live else None
            screen = live.screen.plain if (live and live.screen) else None
            found = _screen_transient_failure(
                screen,
                hook.detail if hook else None,
                hook.last_message if hook else None,
            )
            if found is not None:
                return "transient", found
        return "none", None

    def tick(self) -> None:
        """Called after each monitor tick: schedules and dispatches automatic retries for transient failures."""
        records = self.sessions.repo.list()
        active_ids = {r.id for r in records}
        with self._lock:
            for stale in set(self._pending) - active_ids:
                self._pending.pop(stale, None)
                self._attempts.pop(stale, None)
                self._handled.pop(stale, None)
                self._file_cache.pop(stale, None)

        now_mono = self.clock()

        for record in records:
            live = self.sessions.live.get(record.id)
            if live is None or live.screen is None:
                continue
            raw_eff = self.sessions.raw_effective(record)
            pending = self._evaluate(record, raw_eff.state)
            if pending is None or now_mono < pending.retry_at:
                continue

            lock = self.input_lock(record.id) if self.input_lock else None
            if lock is not None and not lock.acquire(blocking=False):
                continue
            try:
                fresh = self.sessions.repo.get(record.id)
                if fresh is None or fresh.interrupted_at:
                    continue
                if self.is_paused is not None and self.is_paused(record.id):
                    continue
                if self.sessions.raw_effective(fresh).state not in (AgentState.IDLE, AgentState.ERROR):
                    continue
                if pending.kind == "browser-complete":
                    body = (
                        "The previous turn ended early because `::browser-complete{...}` was emitted without a tool call "
                        f"(auto-continue #{pending.attempt}). Do not emit `::browser-complete{{...}}`. "
                        "If you still have steps to run, call the next tool directly now; if the task is already finished, "
                        "reply with the final answer without `::browser-complete{...}`."
                    )
                else:
                    body = (
                        f"The previous turn ended due to a transient provider error ({pending.reason}; "
                        f"auto-retry #{pending.attempt}). Continue right where you left off and finish the task."
                    )
                self.send_input(record.id, SendInput(text=f"{events_head()} {body}", enter=True))
                with self._lock:
                    self._handled.setdefault(record.id, set()).add(pending.key)
                    self._attempts[record.id] = pending.attempt
                    self._pending.pop(record.id, None)
                self.audit.record(
                    "auto-retry",
                    "auto_retry",
                    record.id,
                    f"attempt={pending.attempt} reason={pending.reason}",
                )
                logger.info(
                    "session %s (%s): sent auto-retry #%d after transient error",
                    record.id,
                    record.name,
                    pending.attempt,
                )
            except BoxTaken:
                with self._lock:
                    if record.id in self._pending:
                        self._pending[record.id].retry_at = now_mono + BOX_TAKEN_DEFER_SECONDS
                logger.info("session %s (%s): input box holds draft; deferring auto-retry", record.id, record.name)
            except Exception:  # noqa: BLE001
                with self._lock:
                    if record.id in self._pending:
                        self._pending[record.id].retry_at = now_mono + RETRY_STEP_SECONDS
                logger.warning("session %s (%s): auto-retry send failed; will try again", record.id, record.name)
            finally:
                if lock is not None:
                    lock.release()
