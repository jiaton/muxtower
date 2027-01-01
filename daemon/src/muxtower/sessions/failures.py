"""The turn that failed last in a session, while nothing came after it: one record, whoever said so (its hook, its
linked server, its transcript, its screen), that stands until evidence of a later turn ends it. Never because time
passed, the input box is back, the agent says it waits for input, or the error left the screen (pure; `live.py`
merges it)."""

import hashlib
import json
import re
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from muxtower.agent_text import truncate
from muxtower.runtimes.errors import SAID, ErrorKind, Errors
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import LimitWait, PendingAction, TurnError

if TYPE_CHECKING:
    from muxtower.hooks.events import HookEvent
    from muxtower.hooks.linked import LinkedEvent
    from muxtower.sessions.live import HookState, ScreenState
    from muxtower.sessions.models import Session

# A screen read this long after a turn started shows what came after it: a new prompt would be drawn below the error.
DRAWN_SECONDS = 2.0
SAME_SECONDS = 60.0  # two sources telling of one failure
TOLD_AGAIN = timedelta(seconds=SAME_SECONDS)
# What a usage limit may be told as, where its words are not known: the agent's lines tell (`limit_waits.py`).
LIMIT_LIKE = frozenset({ErrorKind.USAGE_LIMIT, ErrorKind.RATE_LIMITED, ErrorKind.UNKNOWN})
ENDS = frozenset({"UserPromptSubmit", "Stop", "SessionStart", "SessionEnd", "Interrupt"})
# At work again; a subagent's says nothing of the main turn.
WORKS = frozenset({"PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionRequest", "PermissionDenied"})


def episode(session: "Session") -> str | None:
    """The same while a session keeps failing the same way, through turns that try again: told once. By its kind; an
    unknown error by its words too, numbers aside. None when its last turn did not fail."""
    if session.state != AgentState.ERROR:
        return None
    pending = session.pending
    kind = pending.error.kind if pending and pending.error else ErrorKind.UNKNOWN
    if kind != ErrorKind.UNKNOWN:
        return kind.value
    words = " ".join(re.sub(r"\d+", "#", (pending.detail if pending else None) or "").split())
    return f"{kind.value}:{hashlib.sha256(words.encode()).hexdigest()[:16]}"


def goes_on_soon(session: "Session") -> bool:
    """After a usage limit, by itself or resumed by muxtower: nothing is asked of anyone."""
    return session.continues is not None and session.continues.state in ("waits", "typing")


def limit_said(session: "Session") -> str | None:
    """Of a usage limit it goes on after, by itself or resumed by muxtower, or has not (`limits_over.py`)."""
    goes_on = session.continues
    if goes_on is None or goes_on.state == "offered":
        return None
    if goes_on_soon(session):
        at, now = goes_on.at.astimezone(), datetime.now().astimezone()
        return f"usage limit, continues by itself at {at:{'%H:%M %Z' if at.date() == now.date() else '%b %d %H:%M %Z'}}"
    if goes_on.state == "blocked":
        return "usage limit is over, it needs the owner: something is in the way of resuming it"
    if goes_on.state == "not_known":
        return "usage limit is over, it needs the owner: it may have continued or not"
    return f"usage limit is over, {'its computer is offline' if goes_on.unseen else 'it has not continued'}"


def failure_said(session: "Session") -> str:
    """Why its last turn failed, in a few words, for agents and pushes."""
    if (limit := limit_said(session)) is not None:
        return limit
    pending = session.pending
    kind = pending.error.kind if pending and pending.error else ErrorKind.UNKNOWN
    resets = pending.resets_at if pending else None
    return SAID[kind] + (f" (resets {resets.astimezone():%b %d %H:%M %Z})" if resets else "")


def prompt_digest(text: str) -> str:
    """Names a prompt without its words, whitespace aside (a box wraps it)."""
    return hashlib.sha256("".join(text.split()).encode()).hexdigest()[:16]


def on_clock(at: float) -> datetime:
    """A monotonic time as the clock's."""
    return datetime.fromtimestamp(time.time() - (time.monotonic() - at), UTC)


@dataclass(frozen=True)
class FailedTurn:
    kind: ErrorKind
    at: float  # monotonic
    text: str | None = None  # what the agent said of it
    code: str | None = None  # its own code for it
    resets_at: datetime | None = None
    source: str = "hook"  # hook | link | transcript | screen
    since: datetime = field(default_factory=lambda: datetime.now(UTC))  # `at` on the clock, the same at every reading

    signed_in_at: datetime | None = None  # its sign-in changed since
    prompt: str | None = None  # the prompt whose turn it was (`prompt_digest`); None: not known
    wait: LimitWait | None = None  # as `TurnError.wait`
    wait_until: datetime | None = None
    gone_since: float | None = field(default=None, compare=False)  # monotonic: its lines read as gone (`limit_waits`)
    rule: str | None = field(default=None, compare=False)  # the `errors.text` entry that read it, for `limit_log.py`

    def pending(self) -> PendingAction:
        return PendingAction(
            state=AgentState.ERROR,
            detail=self.text,
            resets_at=self.resets_at,
            error=TurnError(
                kind=self.kind,
                since=self.since,
                signed_in_at=self.signed_in_at,
                prompt=self.prompt,
                wait=self.wait,
                wait_until=self.wait_until,
            ),
        )

    def dump(self) -> str:
        """JSON for storage, with the clock's time, which survives a restart."""
        at = self.since.timestamp()
        resets = self.resets_at.isoformat() if self.resets_at else None
        data = {
            "kind": self.kind,
            "at": at,
            "text": self.text,
            "code": self.code,
            "resets_at": resets,
            "prompt": self.prompt,
            "wait": self.wait,
            "wait_until": self.wait_until.isoformat() if self.wait_until else None,
        }
        signed_in = self.signed_in_at.isoformat() if self.signed_in_at else None
        return json.dumps({**data, "source": self.source, "signed_in_at": signed_in}, ensure_ascii=False)

    @classmethod
    def load(cls, raw: str) -> "FailedTurn | None":
        """None for one that cannot be read (a newer muxtower's kind): what the session shows next says it again."""
        try:
            data = json.loads(raw)
            at = time.monotonic() - max(0.0, time.time() - float(data["at"]))
            resets = datetime.fromisoformat(data["resets_at"]) if data.get("resets_at") else None
            since = datetime.fromtimestamp(float(data["at"]), UTC)
            kind, text, code = ErrorKind(data["kind"]), data.get("text"), data.get("code")
            signed_in = datetime.fromisoformat(data["signed_in_at"]) if data.get("signed_in_at") else None
            wait, until = _kept_wait(data)
            return cls(kind, at, text, code, resets, str(data["source"]), since, signed_in, data.get("prompt"),
                       wait, until, rule="not-kept")  # fmt: skip
        except (ValueError, KeyError, TypeError, OverflowError):
            return None


def _kept_wait(data: dict[str, Any]) -> tuple[LimitWait | None, datetime | None]:
    """As `TurnError` reads them from a computer: what it cannot use is not told."""
    now = datetime.now(UTC)
    try:
        read = TurnError.model_validate(
            {"kind": data["kind"], "since": now, "wait": data.get("wait"), "wait_until": data.get("wait_until")}
        )
    except ValidationError:
        return None, None
    return read.wait, read.wait_until


@dataclass(frozen=True)
class TurnMark:
    """The last start or end of a turn a transcript records."""

    at: float | None = None  # epoch seconds, as written; None: not said
    turn_id: str | None = None
    ended: bool = False  # a turn ended; else one started
    failed: bool = False  # it ended in an error
    text: str | None = None
    code: str | None = None


def failed(
    errors: Errors | None, at: float, text: str | None, code: str | None, source: str, since: datetime | None = None
) -> FailedTurn:
    """`since`: `at` on the clock, where it is known better."""
    said = errors.read(code, text) if errors else None
    text = truncate(text) if text else None
    kind, resets = (said.kind, said.resets_at) if said else (ErrorKind.UNKNOWN, None)
    rule = said.rule if said else None
    return FailedTurn(kind, at, text, code, resets, source, since or on_clock(at), rule=rule)


def after_event(failure: FailedTurn | None, event: "HookEvent", errors: Errors | None, now: float) -> FailedTurn | None:
    name, extra = event.hook_event_name, event.model_extra or {}
    if name == "StopFailure":
        if extra.get("agent_id"):
            return failure  # a subagent's: the main turn goes on
        code, details = extra.get("error"), extra.get("error_details")
        text = event.last_assistant_message or event.message or (details if isinstance(details, str) else None)
        return _told_again(failure, failed(errors, now, text, code if isinstance(code, str) else None, "hook"))
    if name == "Notification" and failure is not None and failure.kind == ErrorKind.USAGE_LIMIT:
        return _will_not(failure, event.notification_type)
    if name in ENDS or (name in WORKS and not extra.get("agent_id")):
        return None
    return failure


def _told_again(stands: FailedTurn | None, told: FailedTurn) -> FailedTurn:
    """A limit its agent's lines told of, and now a second source, maybe in words no rule knows: the same failure."""
    if stands is None or stands.kind != ErrorKind.USAGE_LIMIT or stands.wait in (None, "looking"):
        return told
    if told.kind not in LIMIT_LIKE or abs(told.at - stands.at) > SAME_SECONDS:
        return told
    return replace(
        stands,
        source=told.source,
        text=told.text or stands.text,
        code=told.code or stands.code,
        resets_at=told.resets_at or stands.resets_at,
        rule=told.rule or stands.rule,
    )


def _will_not(failure: FailedTurn, kind: str | None) -> FailedTurn:
    """Its agent's own word that it does not go on by itself after the limit. A third kind, `quota_auto_resume_fired`,
    only says that it tries: a turn seen to begin is what counts."""
    if kind == "quota_auto_resume_disabled":
        return replace(failure, wait="stopped", wait_until=None, gone_since=None)
    if kind == "quota_auto_resume_stale":
        until = failure.wait_until or failure.resets_at or datetime.now(UTC)
        return replace(failure, wait="stale", wait_until=until, gone_since=None)
    return failure


def after_linked(
    failure: FailedTurn | None, event: "LinkedEvent | None", errors: Errors | None, now: float
) -> FailedTurn | None:
    """An idle right after an error is the end of the turn that failed, not a turn that went well."""
    if event is None:
        return failure
    if event.kind == "error":
        return failed(errors, now, event.error, None, "link")
    if event.kind == "turn_ended" and not event.last_message and not event.interrupted:
        return failure
    return None


def after_mark(
    failure: FailedTurn | None, mark: TurnMark, hook: "HookState | None", errors: Errors | None, now: float
) -> FailedTurn | None:
    """A mark just read, asked once for each. Times compare, as one machine wrote both: what a hook told of since the
    mark is a later turn, or a later conversation."""
    at = now - max(0.0, time.time() - mark.at) if mark.at is not None else now
    if not mark.failed:
        if mark.ended and failure is not None and failure.source == "screen":
            return failure  # an agent that writes no error into its transcript ends a failed turn like any other
        return None if failure is not None and at > failure.at else failure
    if hook is not None and hook.at > at and hook.state != AgentState.ERROR:
        return failure
    if failure is not None and failure.source not in ("screen", "transcript"):
        return failure  # the agent said so itself, with what it knows
    since = datetime.fromtimestamp(mark.at, UTC) if mark.at is not None else None
    return _told_again(failure, failed(errors, at, mark.text, mark.code, "transcript", since))


def after_screen(
    failure: FailedTurn | None,
    hook: "HookState | None",
    screen: "ScreenState | None",
    errors: Errors | None,
    now: float,
) -> FailedTurn | None:
    """What a screen just read adds: work seen since ends it; an error its rules see as the last thing said is one."""
    if screen is None:
        return failure
    seen = screen.classification
    if seen.state == AgentState.BUSY and seen.rule is not None:
        return None if failure is not None and screen.since > failure.at else failure
    if seen.state != AgentState.ERROR or failure is not None:
        return failure
    if hook is not None and hook.state == AgentState.BUSY and now - hook.at < DRAWN_SECONDS:
        return None  # maybe drawn before the turn that hook told of
    at = max(screen.since, hook.at) if hook is not None else screen.since
    found = failed(errors, at, seen.detail, None, "screen")
    resets = seen.resets_at or found.resets_at
    kind = ErrorKind.USAGE_LIMIT if found.kind == ErrorKind.UNKNOWN and seen.resets_at else found.kind
    return replace(found, kind=kind, resets_at=resets)
