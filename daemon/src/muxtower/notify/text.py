"""What a notification says (pure). The title is the session, like a message's sender, so a shade full of
them reads as a list of sessions; the body starts with what happened or what is wanted, then where it
runs. Agents write Markdown; a notification shows plain text."""

import re

from muxtower.runtimes.models import DIALOG, AgentState
from muxtower.sessions.failures import failure_said
from muxtower.sessions.models import Session

BODY_CHARS = 180
FOLDER_CHARS = 32  # longer folders keep their last two parts
_MARKS = re.compile(r"\*\*|__|`|^#+\s+|^>\s+|^[-*]\s+", re.MULTILINE)
_HOME = re.compile(r"^/(?:home|Users)/[^/]+(?=/|$)|^/root(?=/|$)")


def dialog_reason(label: str | None) -> str:
    """What a session in a dialog known only as one waits on: "Waiting on a Claude Code dialog" (as the app's
    `dialogReason`). Without its agent's name, a dialog."""
    if not label:
        return "Waiting on a dialog"
    return f"Waiting on {'an' if label[0].lower() in 'aeiou' else 'a'} {label} dialog"


def one_line(text: str, limit: int = BODY_CHARS) -> str:
    flat = " ".join(_MARKS.sub("", text).split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def place(session: Session) -> str:
    """Where it runs, as far as known: "nas · ~/projects/web"."""
    folder = _HOME.sub("~", session.folder.rstrip("/")) if session.folder else ""
    if len(folder) > FOLDER_CHARS:
        folder = "…/" + "/".join(folder.split("/")[-2:])
    return " · ".join(part for part in (session.machine, folder) if part)


# Why one the owner asked to resume has not gone on, by the word on it (`sessions/resumes_told.py`): as its card says.
STILL = {
    "draft": "The limit is over. There is unsent text in the terminal: send or clear it, then it continues.",
    "menu": "The limit is over. A menu is open in the terminal. Answer what it asks there, then it continues.",
    "unseen": "The limit is over. The terminal's input box is not showing. Open the terminal to see why.",
    "held": "The limit is over. A message of yours waits to be sent. Send it, or drop it and the session continues "
    "by itself.",
    "running": "The limit is over. An agent that this session started may still be running. Have a look and resume it, "
    "or it continues once that is done.",
    "unsent": "The limit is over. muxtower's line was typed in the terminal but not sent. Send or clear what is in the "
    "input box.",
    "not_known": "The limit is over. It may have continued. Open the terminal to see.",
}


def limits_over_text(names: list[str], computer: str, offline: bool, late: bool = False) -> tuple[str, str]:
    """Usage limits are over and nothing went on, of sessions of one computer; `offline`: it may have, there. `late`:
    all of them were to be resumed, and it was too long ago for that."""
    if late and not offline:
        if len(names) == 1:
            return names[0], "The limit was over long ago, so it did not continue by itself."
        return computer, f"The limit was over long ago, so {len(names)} sessions did not continue by themselves."
    if len(names) == 1:
        if offline:
            return names[0], "The limit is over. Its computer is offline, so it may have continued or not."
        return names[0], "The limit is over, and it has not continued."
    if offline:
        maybe = "This computer is offline, so they may have continued or not."
        return computer, f"The limit is over for {len(names)} sessions. {maybe}"
    return computer, f"The limit is over, and {len(names)} sessions have not continued."


def _with_place(what: str, session: Session) -> str:
    where = place(session)
    return f"{what}\n{where}" if where else what


def attention_text(session: Session) -> tuple[str, str]:
    return session.name, _with_place(_wanted(session), session)


def _wanted(session: Session) -> str:
    """What it waits on the owner for: "Approve Bash: npm test"."""
    pending = session.pending
    detail = one_line(pending.detail) if pending and pending.detail else ""
    tool = pending.tool_name if pending else None
    if pending and pending.kind == "peer_message":
        sender = pending.sender or "another session"
        return f"{session.name} received a message from {sender}: deliver?"
    if pending and pending.kind == DIALOG:  # a dialog known only as one: its title, when it has one
        reason = dialog_reason(session.runtime_label or session.runtime)  # an older node's: its runtime's name
        return f"{reason}: {detail}" if detail else reason
    match session.state:
        case AgentState.NEEDS_PERMISSION:
            what = f"Approve {tool}: {detail}" if tool and detail else f"Approve {tool or 'a tool call'}"
        case AgentState.NEEDS_ANSWER:
            what = f"Question: {detail}" if detail else "Has a question for you"
        case AgentState.NEEDS_TRUST:
            what = f"Trust prompt: {detail}" if detail else "Asks to trust this folder"
        case AgentState.PLAN_REVIEW:
            what = "Plan ready for review"
        case AgentState.ERROR:
            why = f"Its turn failed: {failure_said(session)}"
            what = f"{why}. {detail}" if detail else why
        case _:
            what = "Needs you"
    return what


def ended_text(last: Session, declined: bool) -> tuple[str, str]:
    """A session that ended on its own (`notify/ended.py`), `last` as it was then: at its trust prompt, it
    never started; else after the owner said no to what it asked."""
    if last.state == AgentState.NEEDS_TRUST:
        what = "Not started: you didn't trust this folder" if declined else "Not started: its folder was not trusted"
    elif last.needs_attention:
        what = f"Ended after you declined. {_wanted(last)}"
    else:
        what = "Ended after you declined its prompt"
    return last.name, _with_place(one_line(what), last)


def done_text(session: Session) -> tuple[str, str]:
    """A finished turn: what it says it left for you, else what it did or said."""
    summary = session.summary
    if summary and summary.needs:
        return session.name, _with_place(f"Done, waiting for you: {one_line(summary.needs)}", session)
    said = (summary and (summary.detail or summary.recent)) or session.reply_summary or session.last_message
    return session.name, _with_place(f"Done: {one_line(said)}" if said else "Finished its turn", session)


def login_expired_text(daemon_name: str) -> tuple[str, str]:
    return "Claude login expired", (
        f"{daemon_name}: sessions from Claude Desktop and the Claude app stop updating here "
        "until you log in again there (claude /login)."
    )


def interrupted_text(daemon_name: str, count: int) -> tuple[str, str]:
    sessions = f"{count} session{'s' if count != 1 else ''}"
    return f"{sessions} interrupted", f"{daemon_name} restarted under them. Open muxtower to start them again."
