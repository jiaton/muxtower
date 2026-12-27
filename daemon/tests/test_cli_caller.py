"""The `muxtower` command (`local-cli`, known by its socket, which any process of the owner's can open, an agent's
too) is a caller of its own kind: never the owner. Over MCP it has none of a device's exemptions (a shell prefix is
refused as from an agent); over the API it reads anything and writes only what the command writes
(`auth.deps.CLI_WRITES`), and starts a session here only (no node). Every `muxtower` subcommand's request still goes
through."""

import contextvars
import re
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.auth.deps import CLI_WRITES, NOT_THE_CLIS, READS_BY_POST
from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.auth.service import TokenNameTaken, TokenService
from muxtower.mcp.caller import CALLER, Caller
from muxtower.nodes.client import HubClient
from muxtower.teams.heads import device_label
from muxtower.teams.ports import Task
from muxtower.teams.tasks import from_owner
from tests.command_client import command_client, command_tool
from tests.fakes import FakeTmux
from tests.test_task_box import team, typed

REFUSED = "muxtower refuses text that starts a line with '!' into"


def test_the_command_is_its_own_kind_never_the_owner() -> None:
    assert Caller("phone", device=True).is_owner
    assert not Caller(CLI_TOKEN_NAME, device=True, cli=True).is_owner


def test_over_mcp_it_is_refused_a_shell_prefix_as_an_agent_is(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path
) -> None:
    _, worker, pane = team(app, client, tmux, tmp_path)
    said = command_tool(app, "send_message", session_id=worker.id, text="look\n!ls")
    assert said.startswith(f"ERROR {REFUSED} worker"), said
    said = command_tool(app, "send_task", to=worker.id, text="run:\n!ls")
    assert said.startswith(f"ERROR {REFUSED} worker"), said
    said = command_tool(app, "start_session", cwd=str(tmp_path), prompt="go\n!ls")
    assert said.startswith(f"ERROR {REFUSED}"), said
    assert typed(pane) == []
    assert not command_tool(app, "send_message", session_id=worker.id, text="it works!").startswith("ERROR")
    assert typed(pane)[-1].endswith("it works!")  # anything else goes, headed as the command's


def test_its_task_held_from_before_is_checked_as_it_goes_in() -> None:
    def task(label: str) -> Task:
        return Task(0, datetime.now(UTC), None, label, "s1", "a\n!ls", "held")

    assert from_owner(task(device_label("tablet")))
    assert not from_owner(task(device_label(CLI_TOKEN_NAME)))


def test_a_node_does_not_say_it_is_the_owner() -> None:
    asked: list[dict[str, Any]] = []
    client: Any = HubClient.__new__(HubClient)
    client.ask = lambda method, params, wait: asked.append(params) or {"text": "ok"}
    client.store = SimpleNamespace(load=lambda: object())
    caller = Caller(CLI_TOKEN_NAME, device=True, cli=True)
    contextvars.copy_context().run(lambda: (CALLER.set(caller), client.team_tool("send_task", {}, None)))
    assert [p["owner"] for p in asked] == [False]


def test_over_the_api_it_reads_anything_and_writes_only_what_the_command_writes(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    _, worker, pane = team(app, client, tmux, tmp_path)
    cli = command_client(app)
    for path in ("/v1/sessions", "/v1/health", "/v1/hub", "/v1/nodes", "/v1/triggers", "/v1/settings"):
        assert cli.get(path).status_code == 200, path
    # A read too, though a POST (its words stay out of the URL, so out of the access log).
    assert cli.post("/v1/search", json={"q": "chart"}).status_code == 200
    refused = [
        ("POST", f"/v1/sessions/{worker.id}/input", {"text": "!ls", "enter": True}),
        ("POST", f"/v1/sessions/{worker.id}/input", {"text": "hello", "enter": True}),
        ("POST", f"/v1/sessions/{worker.id}/approve", {}),
        ("PATCH", "/v1/settings", {}),
        ("POST", "/v1/triggers/t1/approve", {"content": "x"}),
        ("PUT", "/v1/projects/acme/team-trust", {"enabled": False}),
        ("POST", "/v1/update/install", {}),  # the hub's update: a device's write
    ]
    for method, path, body in refused:
        answer = cli.request(method, path, json=body)
        assert answer.status_code == 409, (method, path, answer.text)  # a valid token: never 401/403
        assert "the muxtower command cannot do this" in answer.json()["detail"]
    assert typed(pane) == []
    # The same, from a device: the owner's.
    assert client.post(f"/v1/sessions/{worker.id}/input", headers=auth, json={"text": "!ls", "enter": True}).is_success
    assert typed(pane) == ["!ls"]


PICTURE = {"media_type": "image/png", "data": "YSBtYWRlLXVwIHBpY3R1cmU="}


@pytest.mark.parametrize(
    "extra", [{"node": "build-box"}, {"prompt": "go"}, {"images": [PICTURE]}, {"create_cwd": True}]
)
def test_it_starts_a_session_only_here_and_without_a_prompt(
    app: FastAPI, client: TestClient, tmp_path: Path, extra: dict[str, object]
) -> None:
    cli = command_client(app)
    body = {"runtime": "claude", "cwd": str(tmp_path), "name": "run", "args": []}
    answer = cli.post("/v1/sessions", json={**body, **extra})
    said = "here only (no node, no prompt, no images, no new folder)"
    assert answer.status_code == 409 and said in answer.json()["detail"], answer.text
    assert cli.post("/v1/sessions", json=body).status_code == 201  # as `muxtower run` asks


def test_every_write_the_command_makes_is_a_route_it_may_use(app: FastAPI) -> None:
    """`muxtower run`, `pair`, `pair --join/--leave/--revoke`, `trigger`, starting sessions again,
    `restore-continued` (`cli/`): each is a route, so a renamed one fails here, not on the owner's machine."""
    routes = {(method.upper(), path) for path, ops in app.openapi()["paths"].items() for method in ops}
    # The schema writes `{name:any_text}` as `{name}`.
    writes = {(method, re.sub(r":\w+}", "}", path)) for method, path in CLI_WRITES}
    assert writes <= routes, writes - routes
    assert READS_BY_POST <= routes, READS_BY_POST - routes


def test_the_writes_the_command_makes_go_through(app: FastAPI, client: TestClient) -> None:
    """Each gets its own answer (a missing trigger, a hub never joined), never the token's refusal."""
    cli = command_client(app)

    def not_refused(answer: Any) -> bool:
        return NOT_THE_CLIS not in answer.text and answer.status_code not in (401, 403)

    assert cli.post("/v1/pair/codes").status_code == 200
    assert not_refused(cli.post("/v1/recovery", json={"session_ids": ["gone"]}))
    assert not_refused(cli.post("/v1/continued/restore", json={"remote_id": "gone"}))
    assert not_refused(cli.post("/v1/triggers/fire-by-name", json={"name": "nightly"}))
    assert not_refused(cli.delete("/v1/devices/nobody"))
    assert not_refused(cli.delete("/v1/hub"))  # pair --leave


def test_no_device_is_named_as_the_command_is(app: FastAPI) -> None:
    """Who the token is decides what it may: a device paired under the command's name would be taken for it."""
    tokens = app.state.tokens
    with pytest.raises(TokenNameTaken):
        tokens.create(CLI_TOKEN_NAME)
    assert tokens.unique_name(CLI_TOKEN_NAME) == f"{CLI_TOKEN_NAME}-2"
    bare = TokenService(tokens.repo)  # reserved, whatever else is loaded
    with pytest.raises(TokenNameTaken):
        bare.create(CLI_TOKEN_NAME)
    assert bare.unique_name(CLI_TOKEN_NAME) == f"{CLI_TOKEN_NAME}-2"
