"""What is seen of a session from a limit of its plan until a while after it resets, one line each to the log
`muxtower.limits` of the computer it runs on: to learn whether its agent waits and goes on by itself, before anything
in muxtower relies on that. It only writes lines: no state, no screen rule and no delivery reads it.

Never written: what a screen, a prompt, a message or a hook says, an account, a session's name or folder. What a hook
calls itself is written only where it is one of the names known here, else as "other"."""

import logging
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import wraps
from typing import TYPE_CHECKING, ParamSpec

from muxtower.runtimes.errors import ErrorKind, Errors
from muxtower.teams.heads import read_head

if TYPE_CHECKING:
    from muxtower.hooks.events import HookEvent
    from muxtower.sessions.failures import FailedTurn

logger = logging.getLogger("muxtower.limits")

AFTER = timedelta(minutes=15)  # watched this long after the reset
NO_RESET = timedelta(hours=1)  # in all, where no reset time is known
WENT_ON = timedelta(minutes=10)  # an agent that waits has a turn this soon after the reset
EARLY = timedelta(minutes=1)  # two clocks may differ: a turn this little before the reset is at it
SETTLE = timedelta(seconds=30)  # after a turn began: the hook that says why may come behind it
SAME = timedelta(minutes=1)  # two sources telling of one failure
ASLEEP = timedelta(minutes=2)  # nothing looked at for this long: the computer slept, or muxtower was off
EVERY = timedelta(minutes=1)  # each hook's name at most this often
UNSEEN = timedelta(hours=1)  # a wait on the screen of a session with no limit told: at most this often

LIMITS = (ErrorKind.USAGE_LIMIT, ErrorKind.RATE_LIMITED)  # the second: a plan's limit told in words no rule knows
FIRED = "quota_auto_resume_fired"
QUOTA = re.compile(r"quota_[a-z_]{1,40}")  # written as they are, a new one too
TYPES = frozenset({"permission_prompt", "idle_prompt", "elicitation_dialog", "agent_needs_input", "auth_success"})
EVENTS = frozenset(
    "SessionStart SessionEnd UserPromptSubmit PreToolUse PostToolUse PostToolUseFailure PermissionRequest "
    "PermissionDenied Notification Stop StopFailure Interrupt".split()
)
# On trial: nothing but this log uses them. Any space between words: a narrow pane wraps them.
TRIAL = {
    "waits": re.compile(r"Continuing\s+automatically\s+at"),
    "shortly": re.compile(r"Continuing\s+shortly"),
    "menu": re.compile(r"Wait\s+here,\s+then\s+continue\s+automatically"),
}


P = ParamSpec("P")


def _harmless(told: Callable[P, None]) -> Callable[P, None]:
    """A fault of this log never stops the hook or look it is told of. Without its words: they may be a screen's."""

    @wraps(told)
    def tries(*args: P.args, **more: P.kwargs) -> None:
        try:
            told(*args, **more)
        except Exception as exc:  # noqa: BLE001
            logger.warning("limits log: %s in %s", type(exc).__name__, told.__name__)

    return tries


@dataclass
class _Watch:
    agent: str
    since: datetime
    source: str
    reset: datetime | None
    looked_at: datetime
    hooks: dict[str, datetime] = field(default_factory=dict)  # name → last written
    screen: tuple[str, ...] | None = None  # as last written
    waits: bool = False  # seen at any time
    waits_gone: datetime | None = None  # it showed, and no longer does
    fired: bool = False
    prompt: str | None = None  # whose prompt came: "muxtower" | "no head"
    over: bool = False  # its session ended, or started anew
    slept: bool = False
    told_since: datetime | None = None  # as `source` has it: a second source may put the same failure a little later
    began: datetime | None = None  # its failure was over

    @property
    def until(self) -> datetime:
        return self.reset + AFTER if self.reset else self.since + NO_RESET


class LimitLog:
    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.clock = clock
        self._lock = threading.Lock()
        self._watches: dict[str, _Watch] = {}
        self._unseen: dict[str, datetime] = {}  # session → when a wait without a limit told was last written

    # --- what is told -----------------------------------------------------------------------------------

    @_harmless
    def failure(self, session_id: str, agent: str, failure: "FailedTurn | None", errors: Errors | None) -> None:
        """Its last turn's failure as it is now, None without one: asked at every look, and after every hook."""
        now = self.clock()
        with self._lock:
            watch = self._watches.get(session_id)
            limit = failure if failure is not None and failure.kind in LIMITS else None
            if watch is not None:
                if limit is not None and watch.began is None and self._same(watch, limit):
                    watch.source, watch.told_since = limit.source, limit.since
                    watch.reset = limit.resets_at or watch.reset
                    return
                if failure is None:
                    watch.began = watch.began or now
                    return
                self._end(session_id, watch, None if watch.began else "a new failure", now)
            if limit is None:
                return
            watch = _Watch(agent, limit.since, limit.source, limit.resets_at, now)
            if now >= watch.until:
                return  # an old one, still standing
            self._watches[session_id] = watch
            code = "none" if limit.code is None else limit.code if errors and limit.code in errors.kinds else "other"
            reset = limit.resets_at.astimezone(UTC).isoformat(timespec="seconds") if limit.resets_at else "none"
            self._line("failed", session_id, watch, now, source=limit.source, code=code, rule=limit.rule or "none",
                       reset=reset)  # fmt: skip

    @_harmless
    def heard(self, session_id: str, agent: str, event: "HookEvent") -> None:
        """Before the failure it may end."""
        name = event.hook_event_name if event.hook_event_name in EVENTS else "other"
        kind = event.notification_type or "other"
        quota = name == "Notification" and QUOTA.fullmatch(kind) is not None
        kind = kind if quota or kind in TYPES else "other"
        told = f"{name}:{kind}" if name == "Notification" else name
        now = self.clock()
        with self._lock:
            watch = self._watches.get(session_id)
            if watch is None:
                if quota:  # of a limit that was not seen
                    logger.info("hook session=%s agent=%s after=unknown event=%s", session_id, agent, told)
                return
            watch.fired |= name == "Notification" and kind == FIRED
            if watch.began is None:
                watch.over |= name in ("SessionEnd", "SessionStart")
            if name == "UserPromptSubmit" and watch.prompt is None:
                watch.prompt = "no head" if read_head(event.prompt_text) is None else "muxtower"
            if (last := watch.hooks.get(told)) is None or now - last >= EVERY:
                watch.hooks[told] = now
                self._line("hook", session_id, watch, now, event=told)

    @_harmless
    def looked(self, session_id: str, agent: str, rule: str | None, text: str) -> None:
        """A screen just read, and the rule that knew it."""
        with self._lock:
            if (watch := self._watches.get(session_id)) is None:
                if "Continuing" in text:
                    self._waits_unseen(session_id, agent, rule, text)
                return
            if watch.began is not None:
                return
            now, found = self.clock(), self._trial(text)
            if "waits" in found:
                watch.waits, watch.waits_gone = True, None
            elif watch.waits:
                watch.waits_gone = watch.waits_gone or now
            if (seen := (rule or "none", *found)) != watch.screen:
                watch.screen = seen
                self._line("screen", session_id, watch, now, rule=seen[0], trial=",".join(found) or "none")

    @_harmless
    def tick(self, here: Callable[[str], bool]) -> None:
        """After every round of looks. `here`: whether muxtower still has that session."""
        if not self._watches:
            return
        now = self.clock()
        with self._lock:
            for session_id, watch in list(self._watches.items()):
                watch.slept |= watch.began is None and now - watch.looked_at > ASLEEP
                watch.looked_at = now
                if not here(session_id):
                    self._end(session_id, watch, None if watch.began else "session over", now)
                elif watch.began is not None:
                    if now - watch.began >= SETTLE:
                        self._end(session_id, watch, None, now)
                elif now >= watch.until:
                    self._end(session_id, watch, "time up", now)

    @staticmethod
    def _trial(text: str) -> list[str]:
        return [name for name, pattern in TRIAL.items() if pattern.search(text)]

    def _waits_unseen(self, session_id: str, agent: str, rule: str | None, text: str) -> None:
        """Its agent seems to wait, though no failure was told."""
        found, now = self._trial(text), self.clock()
        if not {"waits", "shortly"} & set(found) or now - self._unseen.get(session_id, now - UNSEEN) < UNSEEN:
            return
        self._unseen = {s: at for s, at in self._unseen.items() if now - at < UNSEEN} | {session_id: now}
        said = f"rule={rule or 'none'} trial={','.join(found)}"
        logger.info("screen session=%s agent=%s after=unknown %s", session_id, agent, said)

    # --- what is written --------------------------------------------------------------------------------

    @staticmethod
    def _same(watch: _Watch, failure: "FailedTurn") -> bool:
        told = watch.told_since or watch.since
        return failure.since == told or (failure.source != watch.source and abs(failure.since - told) <= SAME)

    def _end(self, session_id: str, watch: _Watch, how: str | None, now: datetime) -> None:
        """`how`: None for one whose failure was over at `began`."""
        del self._watches[session_id]
        how = how or ("session over" if watch.over else "a turn began")
        at = watch.began or now
        to_reset = "unknown" if watch.reset is None else f"{(at - watch.reset).total_seconds():+.0f}"
        self._line("ended", session_id, watch, at, how=f'"{how}"', from_reset=to_reset,
                   by=f'"{watch.prompt or "none seen"}"', fired="yes" if watch.fired else "no",
                   verdict=f'"{self._verdict(watch, how, at)}"')  # fmt: skip

    @staticmethod
    def _verdict(watch: _Watch, how: str, at: datetime) -> str:
        """Whether the trial pattern `waits` told rightly that its agent goes on by itself."""
        if watch.screen is None or how not in ("a turn began", "time up"):
            return "unclear"  # no screen was read, or nothing to tell it by
        turn = how == "a turn began"
        if watch.fired:
            if not watch.waits:
                return "missed wait"
            return "right" if turn else "unclear"
        if watch.reset is None or watch.slept or watch.prompt == "muxtower" or (turn and at < watch.reset - EARLY):
            return "unclear"
        if not watch.waits:
            return "unclear" if turn else "right"
        if watch.waits_gone is not None and watch.waits_gone < watch.reset - EARLY:
            return "unclear"  # its line went away before the time: stopped there, by Esc perhaps
        return "right" if turn and at <= watch.reset + WENT_ON else "false wait"

    @staticmethod
    def _line(what: str, session_id: str, watch: _Watch, at: datetime, **more: str) -> None:
        said = " ".join(f"{key}={value}" for key, value in more.items())
        after = f"{(at - watch.since).total_seconds():.0f}"
        logger.info("%s session=%s agent=%s after=%s %s", what, session_id, watch.agent, after, said)
