"""What the daemon says of a `detail` that is not the whole request: how much it left out of it (`detail_left_out`), and
that it is the agent's notice only (`detail_is_notice`)."""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from muxtower.hooks.events import AskingTools, HookEvent, apply_event
from muxtower.runtimes.models import AgentState, Option
from muxtower.runtimes.spec import Classification, Menu
from muxtower.sessions.live import HookState, ScreenState, merge
from muxtower.sessions.models import PendingAction
from tests.fakes import FakeTmux

LIMIT = 4000
ASKING = AskingTools(questions=frozenset({"AskUserQuestion"}), plans=frozenset({"ExitPlanMode"}))


def asked(tool: str, tool_input: Any, event: str = "PermissionRequest") -> HookState:
    state = apply_event(None, HookEvent(hook_event_name=event, tool_name=tool, tool_input=tool_input), ASKING)
    assert state is not None
    return state


def shown(hook: HookState, screen: ScreenState | None = None) -> PendingAction:
    pending = merge(hook, screen, hook.at + 1).pending
    assert pending is not None
    return pending


def dialog(**fields: Any) -> ScreenState:
    menu = Menu(options=[Option(key="1", label="Yes")], cursor=0)
    c = Classification(state=AgentState.NEEDS_PERMISSION, rule="r", menu=menu, **fields)
    return ScreenState(classification=c, text="", since=0.0)


@pytest.mark.parametrize(("length", "left_out"), [(1, None), (LIMIT, None), (LIMIT + 1, 1), (LIMIT + 1234, 1234)])
def test_what_is_cut_from_a_command_is_counted(length: int, left_out: int | None) -> None:
    pending = shown(asked("Bash", {"command": "x" * length}))
    assert pending.detail_left_out == left_out
    assert (pending.detail or "").rstrip("…") == "x" * min(length, LIMIT)
    assert (pending.detail or "").endswith("…") == (left_out is not None)


def test_a_command_that_ends_in_an_ellipsis_itself_has_nothing_left_out() -> None:
    assert shown(asked("Bash", {"command": "echo wait…"})).detail_left_out is None


@pytest.mark.parametrize("event", ["PreToolUse", "PermissionRequest"])
def test_a_plan_and_questions_are_counted_too(event: str) -> None:
    assert shown(asked("ExitPlanMode", {"plan": "p" * (LIMIT + 7)}, event)).detail_left_out == 7
    questions = {"questions": [{"question": "q" * (LIMIT + 5), "options": [{"label": "A"}]}]}
    assert shown(asked("AskUserQuestion", questions, event)).detail_left_out == 5


def test_an_input_told_as_json_is_counted_as_it_is_told() -> None:
    tool_input = {"cells": "c" * LIMIT}
    whole = json.dumps(tool_input, ensure_ascii=False, indent=1)
    assert shown(asked("NotebookEdit", tool_input)).detail_left_out == len(whole) - LIMIT


def test_it_outlives_a_restart() -> None:
    hook = asked("Bash", {"command": "x" * (LIMIT + 9)})
    assert shown(HookState.load(hook.dump())).detail_left_out == 9


def test_what_was_stored_before_the_count_reads_as_not_known() -> None:
    stored = json.loads(asked("Bash", {"command": "x" * (LIMIT + 9)}).dump())
    del stored["detail_left_out"]
    assert shown(HookState.load(json.dumps(stored))).detail_left_out is None


def test_it_goes_with_the_hook_s_own_words_only() -> None:
    hook = asked("Bash", {"command": "x" * (LIMIT + 9)})
    assert shown(hook, dialog(detail="make")).detail_left_out == 9  # the dialog of that request: the hook's words stay
    of_its_own = shown(hook, dialog(detail="Rerun the lint step", kind="peer_message"))
    assert (of_its_own.detail, of_its_own.detail_left_out) == ("Rerun the lint step", None)
    without_words = shown(hook, dialog(kind="peer_message"))
    assert (without_words.detail, without_words.detail_left_out) == (hook.detail, 9)


def test_it_goes_with_the_words_of_a_linked_session_too() -> None:
    hook = asked("Bash", {"command": "x" * (LIMIT + 9)})  # told before its link came up
    pending = merge(hook, None, hook.at + 1, linked=True).pending
    assert pending is not None
    assert (pending.detail, pending.detail_left_out) == (hook.detail, 9)


def test_a_detail_read_off_the_screen_has_no_count() -> None:
    pending = merge(None, dialog(detail="x" * 500 + "…"), 1.0).pending
    assert pending is not None
    assert pending.detail_left_out is None


def test_the_next_request_does_not_keep_it() -> None:
    first = asked("Bash", {"command": "x" * (LIMIT + 9)})
    second = HookEvent(hook_event_name="PermissionRequest", tool_name="Bash", tool_input={"command": "ls"})
    after = apply_event(first, second, ASKING)
    assert after is not None
    assert shown(after).detail_left_out is None


def test_the_api_says_it(client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path) -> None:
    created = client.post("/v1/sessions", json={"runtime": "claude", "cwd": str(tmp_path)}, headers=auth)
    session_id = created.json()["id"]
    token = next(iter(tmux.panes.values())).env["MUXTOWER_HOOK_TOKEN"]
    body = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": "x" * (LIMIT + 3)}}
    headers = {"Authorization": f"Bearer {token}", "X-Muxtower-Session": session_id}
    assert client.post("/v1/hooks/claude-code", json=body, headers=headers).status_code == 200
    pending = client.get(f"/v1/sessions/{session_id}", headers=auth).json()["pending"]
    assert pending["detail_left_out"] == 3


NOTICE = "Claude needs your permission to use Bash"


def noticed(previous: HookState | None, kind: str = "permission_prompt", message: str | None = NOTICE) -> HookState:
    event = HookEvent(hook_event_name="Notification", notification_type=kind, message=message)
    state = apply_event(previous, event, ASKING)
    assert state is not None
    return state


@pytest.mark.parametrize("kind", ["permission_prompt", "elicitation_dialog", "agent_needs_input"])
def test_a_notice_without_its_tool_call_is_said_to_be_one(kind: str) -> None:
    pending = shown(noticed(None, kind))
    assert (pending.detail, pending.detail_is_notice, pending.detail_left_out) == (NOTICE, True, None)


def test_a_notice_without_words_is_no_detail_at_all() -> None:
    pending = shown(noticed(None, message=None))
    assert (pending.detail, pending.detail_is_notice) == (None, None)


def test_a_notice_after_the_tool_call_leaves_its_words() -> None:
    pending = shown(noticed(asked("Bash", {"command": "make"})))
    assert (pending.detail, pending.detail_is_notice) == ("make", None)


def test_a_tool_call_after_the_notice_is_the_request() -> None:
    call = HookEvent(hook_event_name="PermissionRequest", tool_name="Bash", tool_input={"command": "make"})
    after = apply_event(noticed(None), call, ASKING)
    assert after is not None
    assert (shown(after).detail, shown(after).detail_is_notice) == ("make", None)


def test_that_it_is_a_notice_outlives_a_restart_and_is_not_known_of_an_older_one() -> None:
    hook = noticed(None)
    assert shown(HookState.load(hook.dump())).detail_is_notice is True
    stored = json.loads(hook.dump())
    del stored["detail_is_notice"]
    assert shown(HookState.load(json.dumps(stored))).detail_is_notice is None


def test_a_dialog_s_own_words_are_no_notice() -> None:
    hook = noticed(None)
    of_its_own = shown(hook, dialog(detail="Rerun the lint step", kind="peer_message"))
    assert (of_its_own.detail, of_its_own.detail_is_notice) == ("Rerun the lint step", None)
    assert shown(hook, dialog(kind="peer_message")).detail_is_notice is True
    pending = merge(hook, None, hook.at + 1, linked=True).pending
    assert pending is not None
    assert pending.detail_is_notice is True
