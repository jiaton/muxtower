"""What an agent still runs in the background, as its status bar names it ("1 shell": `background_tasks_of`), and
whether one of it may ask the owner something at any moment. One rule for the computer that types into a session and
for the hub that says so on its card."""

import re
from collections.abc import Iterable

# At most these wake their agent. Any other kind counts as a helper, which may ask for a permission by itself.
NEVER_ASK = ("shell", "shells", "bash", "bashes", "monitor", "monitors", "cron", "cron job", "cron jobs")
MAY_ASK = ("task", "tasks", "agent", "agents", "subagent", "subagents")  # only to tell a word a narrow pane cut
_WHERE = re.compile(r"^(?:background|local|remote) ")


def may_ask(running: Iterable[str]) -> bool:
    return any(_asks(told) for told in running)


def _asks(told: str) -> bool:
    words = told.casefold().partition(" ")[2]
    kind, cut = _WHERE.sub("", words.removesuffix("…")), words.endswith("…")
    if not cut:
        return kind.removesuffix(" running") not in NEVER_ASK
    # Not one that could also be another kind, or only the "background" before it.
    return not kind or _starts(kind, (*MAY_ASK, "background")) or not _starts(kind, NEVER_ASK)


def _starts(cut: str, kinds: Iterable[str]) -> bool:
    return any(f"{kind} running".startswith(cut) for kind in kinds)
