"""What muxtower's MCP adds to every agent's context: the tools/list it lists (an ordinary session's and the
concierge's) and the instructions, in characters. Kept under a budget, so a description that grows shows up
here. `pytest -s tests/test_mcp_size.py` prints the numbers. Made-up data only."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.nodes.store import Joined
from tests.fakes import FakeTmux
from tests.test_inbox_mcp import _hub, _rpc

pytestmark = pytest.mark.usefixtures("signed_in")  # the concierge on its automatic runtime: one signed in

# Characters of the tools as listed (JSON, compact), and of the instructions. The triggers an agent keeps
# (create_trigger, list_triggers, change_trigger: 1227 chars, and two lines of instructions: 184) raised them
# by just that, from 10000, 16500 and 2300; create_trigger's `to` taken out (92 chars, with its line on
# send_task in) lowered the tools' by that. approve's and deny's `expected` (the request the agent read, so
# an answer never lands on the next one) raised both by 227. start_session's `note` (roles are short labels,
# what a session does goes in its note) raised everyone's by 53 and the instructions' by 24. `versions` (muxtower's
# version on each machine, so an agent checks it with its own token, not the CLI's) raised both by 149. "send a
# slash command (only those its runtime lets agents send; others are the owner's)" raised the instructions' by 66.
# fresh_start adds 476 characters for ordinary sessions and one instruction line (66).
# add_todo adds 281 characters for ordinary sessions only.
# start_session's `model` and `effort`, with when to give them, add 157 characters to it and to everyone's.
# start_session's `project` says what giving a name does, and whose project leaving it out gives: 22 more characters
# (6 on everyone's and the concierge's budgets, which had 16 left).
# An agent's own timers (create_trigger's `at`, `every`, `daily` and `until`; change_trigger's `nothing_new` and
# `done`) raised both by 550. Its words put the timer first, and say when to take it and not a cron or a script of the
# agent's own, and how it ends: 337 more, and 51 on the instructions' line about it.
# Its `fresh` (started fresh before each run) raised both by 75.
# Its `to`, `new_session` and `only_push`, and that they wait for the owner's approval, raised both by 341.
# The concierge is shown create_trigger without `to` and `new_session`; its own set_timer_for raised its by 970 in all.
# Its create_trigger has `new_session` again, with the place the owner named (`project`, `cwd`, `machine`): 119 more.
# Triggers that go off by what other sessions do (create_trigger's `when_session` and `on`, and when to take them)
# raised everyone's by 425 and the concierge's, which is shown `to` for them, by 540.
EVERYONES_BUDGET = 14212
CONCIERGES_BUDGET = 21045
INSTRUCTIONS_BUDGET = 2691
START_SESSION_BUDGET = 1930
LOCAL_PLAYBOOK_BUDGET = 1416  # only the two extra tools on a direct connection to the hub


def _size(tools: list[dict[str, object]]) -> int:
    return sum(len(json.dumps(t, ensure_ascii=False, separators=(",", ":"))) for t in tools)


def test_what_every_agent_is_given_stays_small(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    app, concierge, worker, _ = _hub(make_app, tmp_path, tmux)
    client = TestClient(app)
    everyones = _rpc(client, worker, "tools/list").json()["result"]["tools"]
    concierges = _rpc(client, concierge, "tools/list").json()["result"]["tools"]
    instructions = _rpc(client, worker, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
    start = next(t for t in everyones if t["name"] == "start_session")
    assert "fresh_start" not in {t["name"] for t in concierges}
    sizes = {
        "tools (an ordinary session)": (len(everyones), _size(everyones)),
        "tools (the concierge)": (len(concierges), _size(concierges)),
        "instructions": (1, len(instructions["instructions"])),
        "start_session": (1, _size([start])),
    }
    for what, (count, chars) in sizes.items():
        print(f"{what}: {count} tool(s), {chars} chars")
    for t in sorted(everyones, key=lambda t: -_size([t]))[:6]:
        print(f"  {t['name']}: {_size([t])}")
    assert sizes["tools (an ordinary session)"][1] <= EVERYONES_BUDGET
    assert sizes["tools (the concierge)"][1] <= CONCIERGES_BUDGET
    assert sizes["instructions"][1] <= INSTRUCTIONS_BUDGET
    assert sizes["start_session"][1] <= START_SESSION_BUDGET


def test_only_direct_hub_sessions_get_the_extra_playbook_tools(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    app, concierge, worker, _ = _hub(make_app, tmp_path, tmux)
    _, device = app.state.tokens.create("phone")
    baseline = TestClient(app)
    local = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 1234))

    def listed(client: TestClient, token: str) -> list[dict[str, object]]:
        return _rpc(client, token, "tools/list").json()["result"]["tools"]

    ordinary = listed(baseline, worker)
    direct = listed(local, worker)
    names = {"get_playbook_part", "write_playbook"}
    extra = [t for t in direct if t["name"] in names]
    assert len(extra) == 2 and {t["name"] for t in extra} == names
    assert [t for t in direct if t["name"] not in names] == ordinary
    print(f"direct session: {_size(direct)} chars, extra: {_size(extra)} chars")
    assert _size(extra) <= LOCAL_PLAYBOOK_BUDGET

    for token in (concierge, device):
        tools = listed(local, token)
        assert tools == listed(baseline, token)
        assert not names.intersection(t["name"] for t in tools)
    remote = TestClient(app, base_url="http://127.0.0.1", client=("192.0.2.1", 1234))
    assert listed(remote, worker) == ordinary
    local.headers["X-Forwarded-For"] = "127.0.0.1"
    assert listed(local, worker) == ordinary
    del local.headers["X-Forwarded-For"]
    app.state.hub.store.save(Joined("https://app.example", "build-box", "synthetic"))
    assert listed(local, worker) == ordinary
