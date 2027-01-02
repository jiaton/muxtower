"""Turning agent tool calls and long text into the short lines a phone or glasses can show."""

import hashlib
import json
from typing import Any

from muxtower.runtimes.models import PendingQuestion, QuestionOption

DETAIL_LIMIT = 4000

# The agents' own tools that one field tells all about (`_one`): what else such a call holds is not shown of a request.
TOLD_BY_ONE = frozenset(
    "Bash Read Edit Write MultiEdit Glob Grep WebFetch WebSearch Task ExitPlanMode "  # Claude Code's
    "shell local_shell exec_command apply_patch".split()  # Codex's
)


def truncate(text: str) -> str:
    return text if len(text) <= DETAIL_LIMIT else text[:DETAIL_LIMIT] + "…"


def tool_description(tool_input: Any) -> str | None:
    """What the agent said a tool call does, when it said (Claude Code's Bash and Task take one)."""
    value = tool_input.get("description") if isinstance(tool_input, dict) else None
    return (value.strip()[:200] or None) if isinstance(value, str) else None


def describe_tool_input(tool_input: Any) -> str | None:
    """The one thing a human needs to judge a tool call: the command, the path, the URL…"""
    return truncate(whole) if (whole := _whole(tool_input)) else None


def describe_request(tool: str | None, tool_input: Any, asking: bool = False) -> tuple[str | None, int | None]:
    """What a call that waits for the owner asks, and how many characters were left out of it (None: none). Of a tool
    not known (`TOLD_BY_ONE`), an MCP server's first of all, its whole input: any field of it may matter. `asking`: the
    call is the agent's question or plan, known by its words."""
    one = _one(tool_input) if asking or tool in TOLD_BY_ONE else None
    whole = one or _fields(tool_input)
    return (truncate(whole), max(0, len(whole) - DETAIL_LIMIT) or None) if whole else (None, None)


def _fields(tool_input: Any) -> str | None:
    """Every field, in the order given, its texts as they are. One text alone needs no name."""
    if not isinstance(tool_input, dict):
        return None
    if len(tool_input) == 1 and isinstance(alone := next(iter(tool_input.values())), str) and alone.strip():
        return alone
    said = {k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for k, v in tool_input.items()}
    return "\n".join(f"{name}: {value}" for name, value in said.items()) or None


def _whole(tool_input: Any) -> str | None:
    if one := _one(tool_input):
        return one
    return json.dumps(tool_input, ensure_ascii=False, indent=1) if tool_input and isinstance(tool_input, dict) else None


def _one(tool_input: Any) -> str | None:
    if not isinstance(tool_input, dict):
        return None
    for key in ("command", "cmd", "file_path", "path", "url", "pattern", "query", "prompt", "plan"):
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            return value
    questions = tool_input.get("questions")
    if isinstance(questions, list):
        texts = [q.get("question", "") for q in questions if isinstance(q, dict)]
        return "\n".join(t for t in texts if t) or None
    return None


def questions_of(tool_input: Any) -> list[PendingQuestion]:
    """The questions of a multiple-choice prompt (AskUserQuestion's input), each with its options."""
    raw = tool_input.get("questions") if isinstance(tool_input, dict) else None
    found = []
    for q in raw if isinstance(raw, list) else []:
        options = [
            QuestionOption(
                label=str(o["label"]), description=str(o["description"]) if o.get("description") else None,
                preview=str(o["preview"]) if o.get("preview") else None,
            )
            for o in q.get("options") or [] if isinstance(o, dict) and o.get("label")
        ] if isinstance(q, dict) else []  # fmt: skip
        if options and q.get("question"):
            found.append(PendingQuestion(
                question=str(q["question"]), header=str(q["header"]) if q.get("header") else None,
                multi_select=bool(q.get("multiSelect")), options=options,
            ))  # fmt: skip
    return found


def call_id(tool: str | None, tool_input: Any) -> str:
    """An id for a tool call that waits for the owner: the tool and its whole input, more than `detail` says of it, so
    two edits of one file are two requests. The same call asked twice has one id, as `questions_id`."""
    call = json.dumps([tool, tool_input], sort_keys=True, default=str)
    return "c-" + hashlib.sha256(call.encode()).hexdigest()[:16]


def questions_id(questions: list[PendingQuestion]) -> str | None:
    """An id for a prompt whose agent gives none: its questions' own words, so the hooks that tell of one prompt
    (PreToolUse, then PermissionRequest) agree, and an answer never goes to a prompt with other questions.
    The same questions asked twice get the same id: nothing in them tells the two apart."""
    if not questions:
        return None
    asked = [[q.question, q.multi_select, [o.label for o in q.options]] for q in questions]
    return "q-" + hashlib.sha256(json.dumps(asked, ensure_ascii=False).encode()).hexdigest()[:16]
