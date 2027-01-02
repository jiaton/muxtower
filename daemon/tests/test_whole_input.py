"""A tool whose one telling field is not known shows its whole input while it waits for an answer; what its conversation
says stays short."""

from typing import Any

import pytest

from muxtower.agent_text import describe_tool_input
from muxtower.hooks.events import AskingTools, HookEvent, apply_event
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Classification
from muxtower.sessions.live import HookState, _asked_for
from muxtower.sessions.request_ids import contradicts

ASKING = AskingTools(questions=frozenset({"AskUserQuestion"}), plans=frozenset({"ExitPlanMode"}))
PAY = "mcp__shop__refund"


def asked(tool: str, tool_input: Any, event: str = "PermissionRequest") -> HookState:
    state = apply_event(None, HookEvent(hook_event_name=event, tool_name=tool, tool_input=tool_input), ASKING)
    assert state is not None
    return state


def test_several_fields_are_told_by_name_in_the_order_given() -> None:
    given = {
        "query": "order 7\nand 8",
        "amount": 120,
        "to": {"name": "made up"},
        "note": "",
        "until": None,
        "dry_run": False,
    }
    assert asked(PAY, given).detail == (
        'query: order 7\nand 8\namount: 120\nto: {"name": "made up"}\nnote: \nuntil: null\ndry_run: false'
    )
    assert describe_tool_input(given) == "order 7\nand 8"  # its line in the conversation


@pytest.mark.parametrize(
    ("given", "told"),
    [
        ({"id": "order-7"}, "order-7"),
        ({"command": "make build"}, "make build"),
        ({"count": 5}, "count: 5"),
        ({"note": ""}, "note: "),
        ({}, None),
        (None, None),
    ],
)
def test_one_field_or_none(given: Any, told: str | None) -> None:
    assert asked(PAY, given).detail == told


@pytest.mark.parametrize(
    ("tool", "given", "told"),
    [
        ("Bash", {"command": "make build", "description": "Builds it", "timeout": 5}, "make build"),
        ("Edit", {"file_path": "/srv/made-up/a.py", "old_string": "a", "new_string": "b"}, "/srv/made-up/a.py"),
        ("WebFetch", {"url": "https://shop.example/a", "prompt": "Read it"}, "https://shop.example/a"),
        ("ExitPlanMode", {"plan": "1. Build", "allowed": ["make"]}, "1. Build"),
        ("AskUserQuestion", {"questions": [{"question": "Which?"}], "more": 1}, "Which?"),
    ],
)
def test_a_known_tool_is_told_by_its_one_field(tool: str, given: Any, told: str) -> None:
    assert asked(tool, given).detail == told


def test_a_known_tool_without_its_field_shows_what_it_has() -> None:
    assert asked("Bash", {"cmds": ["make"], "timeout": 5}).detail == 'cmds: ["make"]\ntimeout: 5'


def test_it_is_cut_and_counted_as_a_whole() -> None:
    hook = asked(PAY, {"a": "x" * 3000, "b": "y" * 3000})
    whole = f"a: {'x' * 3000}\nb: {'y' * 3000}"
    assert (hook.detail, hook.detail_left_out) == (whole[:4000] + "…", len(whole) - 4000)


def test_both_hooks_of_one_call_tell_the_same() -> None:
    given = {"query": "order 7", "amount": 120}
    for tool in (PAY, "ExitPlanMode", "AskUserQuestion"):
        one, other = asked(tool, given), asked(tool, given, "PreToolUse")
        if one.state == other.state:
            assert one.detail == other.detail


@pytest.mark.parametrize("stored", [False, True])
def test_the_dialog_drawn_of_it_is_still_its_own_and_another_s_is_not(stored: bool) -> None:
    hook = asked(PAY, {"query": "order 7", "note": "two\nlines"})
    if stored:
        hook = HookState.load(hook.dump())

    def drawn(body: str) -> Classification:
        return Classification(AgentState.NEEDS_PERMISSION, "r", tool_name=PAY, detail=body, asks=(body,))

    # Drawn in words of its own: the fields in another order, a line break as it is written there.
    assert not contradicts(hook, drawn('shop - refund(note: "two\\nlines", query: "order 7")'))
    assert contradicts(hook, drawn('shop - refund(note: "two\\nlines", query: "order 9")'))
    assert _asked_for(hook, drawn("order 7"))
