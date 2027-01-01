"""What a timer's run says to its session. Its first line is today's head, so that everything that reads heads goes on
working, then the run's number and time: by this line a run is found again in a conversation."""

from collections.abc import Callable
from datetime import datetime
from zoneinfo import ZoneInfo

from muxtower.teams.heads import strip_brought, trigger_head
from muxtower.triggers.plan_store import Cause, PlanRow, Whose
from muxtower.triggers.plans import Daily, Every, Once, Plan, RunBy
from muxtower.triggers.session_events import SessionEvent, SessionEvents

NAME_CHARS = 60
NAMED = 3  # sessions a trigger goes by, said one by one
_DOES = {
    SessionEvent.FINISHED: "finishes", SessionEvent.NEEDS_OWNER: "needs the owner", SessionEvent.FAILED: "fails"
}  # fmt: skip


def _on_one_line(name: str) -> str:
    """A session's name, which its agent may have given it, inside a line of muxtower's own."""
    flat = " ".join(name.split())
    return flat if len(flat) <= NAME_CHARS else flat[: NAME_CHARS - 1] + "…"


def _what_sessions_do(events: SessionEvents, name: Callable[[str], str]) -> str:
    named = events.sessions
    who = f"a session of {events.project}" if events.project else f"any of {len(named)} sessions"
    if 0 < len(named) <= NAMED:
        who = " or ".join(_on_one_line(name(s)) for s in named)
    return f"when {who} {' or '.join(_DOES[e] for e in events.on)}"


def how_often(when: Cause, name: Callable[[str], str] = str) -> str:
    """`name`: what a session is called; its id where nobody says."""
    if isinstance(when, SessionEvents):
        return _what_sessions_do(when, name)
    if isinstance(when, Once):
        return "once"
    if isinstance(when, Every):
        for unit, size in (("h", 3600), ("min", 60)):
            if when.seconds % size == 0:
                return f"every {when.seconds // size} {unit}"
        return f"every {when.seconds} s"
    assert isinstance(when, Daily)
    days = ", ".join(d.value.capitalize() for d in when.days) or "daily"
    return f"{days} at {when.time}"


def clock_time(at: datetime, zone: str, now: datetime) -> str:
    """In the plan's zone, with its day when that is not today there."""
    there, today = at.astimezone(ZoneInfo(zone)), now.astimezone(ZoneInfo(zone)).date()
    return f"{there:%H:%M}" if there.date() == today else f"{there.day} {there:%b %H:%M}"


def span(seconds: float) -> str:
    """How long until then, as one says it."""
    minutes, hours = round(seconds / 60), int(seconds // 3600)
    if seconds < 90:
        return f"{round(seconds)} s"
    if minutes < 90:
        return f"{minutes} min"
    if hours < 48:
        return f"{hours} h {int(seconds % 3600 // 60)} min"
    return f"{hours // 24} days {hours % 24} h"


def next_time(plan: Plan, now: datetime) -> str:
    """With its zone, which may not be the reader's, and how long until then."""
    if plan.next_at is None:
        return "no next time"
    return f"{clock_time(plan.next_at, plan.zone, now)} {plan.zone}, in {span((plan.next_at - now).total_seconds())}"


def its_end(plan: Plan) -> str:
    if isinstance(plan.when, Once):
        return "ends with it"
    ends = [f"after {plan.ends.runs} runs" if plan.ends.runs else "", f"on {plan.ends.on}" if plan.ends.on else "",
            "when done" if plan.ends.when_done else ""]  # fmt: skip
    return f"ends {' or '.join(e for e in ends if e)}" if any(ends) else "no end"


NOT_FRESH = (
    "You were to start fresh before this run, and that did not work, as far as can be told: what was said here before "
    "is not part of it."
)


_WHOSE: dict[Whose, str] = {
    "agent": "Your own timer", "owner": "The owner's trigger", "asked": "A trigger the owner approved",
    "concierge": "Set by the Concierge for the owner",
}  # fmt: skip


def first_line(name: str, number: int) -> str:
    """How a run's message opens, whatever follows on its line."""
    return f"{trigger_head(name)} Run {number},"


def run_message(
    name: str, instruction: str, plan: PlanRow, number: int, by: RunBy, planned: datetime, now: datetime, *,
    last: bool, tools: bool, never_says: bool = False, not_fresh: bool = False,
    name_of: Callable[[str], str] = str,
) -> str:  # fmt: skip
    """`plan` as it stands once this run is counted. `last`: none comes after it. `tools`: its agent can call
    muxtower's. `never_says`: and did not say nothing_new of its last runs, so that they push once an hour.
    `not_fresh`: its session was to start fresh before it, and did not, as far as can be told. `name_of`: what a session
    is called, for one that goes by what sessions do."""
    assert plan.when is not None
    own = plan.whose == "agent"
    what = {RunBy.NOW: "asked for now", RunBy.EVENT: "set off just now"}.get(by)
    what = what or f"planned {clock_time(planned, plan.zone, now)}"
    whose = "Your own" if own and isinstance(plan.when, SessionEvents) else _WHOSE[plan.whose]
    lines = [
        f"{first_line(name, number)} {what}. {whose}, {how_often(plan.when, name_of)}.",
        strip_brought(instruction).strip(),
    ]
    if not_fresh:
        lines += ["", NOT_FRESH]
    if isinstance(plan.when, Once):
        return "\n".join(lines)
    end = []
    if last:
        counted = plan.ends.runs is not None and plan.runs >= plan.ends.runs
        why = f"{plan.runs} of {plan.ends.runs}" if counted else f"its last day is {plan.ends.on:%Y-%m-%d}"
        if plan.whose == "concierge":
            end.append(f"This is the last run ({why}).")
        elif not own:
            end.append(f"This is the last run ({why}): the owner's end.")
        else:
            again = f" To go on, call create_trigger with the same name ({name})." if tools else ""
            end.append(f"This is the last run ({why}).{again}")
    if tools:
        hint = f"Nothing new? Call change_trigger {name} nothing_new and end without a report."
        end.append(hint if last else f"{hint} All done? Call it with done.")
        if never_says:
            end.append(
                "None of your last three runs said so: the owner now hears of this trigger once an hour at most."
            )
    return "\n".join([*lines, "", *end]) if end else "\n".join(lines)
