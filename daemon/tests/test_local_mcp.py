"""Local tools never join the relay or trust a forwarded address, even with a valid bearer."""

import http.client
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from starlette.requests import HTTPConnection

from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.cli.client import DaemonError, LocalDaemon
from muxtower.errors import Invalid
from muxtower.hooks.ports import HOOK_TOKEN_ENV, MCP_TOKEN_ENV
from muxtower.mcp.caller import CALLER, Caller
from muxtower.mcp.local import direct, local_caller
from muxtower.mcp.tool import Tool
from muxtower.nodes.asked import _team_tool
from muxtower.nodes.store import Joined
from muxtower.sessions.launch_marks import SESSION_ENV
from muxtower.sessions.models import CreateSession
from muxtower.teams.repository import SqliteTeamRepository
from tests.fakes import FakeTmux, mcp_bearer


class Empty(BaseModel):
    pass


def _refused(tools: Any, caller: Caller) -> None:
    token = CALLER.set(caller)
    try:
        with pytest.raises(Invalid, match="loopback"):
            tools.local_tools["echo_actor"].run(Empty())
    finally:
        CALLER.reset(token)


def test_local_registry(app: FastAPI, auth: dict[str, str]) -> None:
    tools = app.state.mcp
    tools.register_local([Tool("echo_actor", "who", Empty, lambda _: local_caller().actor)])
    bearer = {"Authorization": f"Bearer {app.state.tokens.extra[CLI_TOKEN_NAME]}"}

    def check(peer: str, headers: dict[str, str], allowed: bool = False) -> None:
        client = TestClient(app, base_url="http://127.0.0.1", client=(peer, 1234), headers=headers)
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        listed = client.post("/v1/mcp", json=body).json()["result"]["tools"]
        assert any(t["name"] == "echo_actor" for t in listed) == allowed
        body.update(method="tools/call", params={"name": "echo_actor"})
        answer = client.post("/v1/mcp", json=body).json()
        if allowed:
            assert answer["result"]["content"][0]["text"] == CLI_TOKEN_NAME
        else:
            assert "unknown tool" in answer["error"]["message"]

    check("127.0.0.1", bearer, True)
    check("::1", bearer | {"Host": "[::1]:8080"}, True)
    check("127.0.0.1", auth)
    check("192.0.2.1", bearer)
    check("192.0.2.1", bearer | {"X-Forwarded-For": "127.0.0.1"})
    check("unknown", bearer)
    check("127.0.0.1", bearer | {"Host": "app.example"})
    for header in ("Forwarded", "X-Forwarded-For", "X-Forwarded-Port", "Via", "CF-Ray", "X-Real-IP"):
        check("127.0.0.1", bearer | {header: ""})
    with pytest.raises(Invalid, match="no team tool"):
        _team_tool(tools, "build-box", {"tool": "echo_actor", "owner": True})
    _refused(tools, Caller(CLI_TOKEN_NAME, device=True, cli=True))
    for host in ("localhost:", "localhost?", "127.0.0.1#", "127.0.0.1/", "[::1]x", "[::1]:1:2", "localhost:65536"):
        check("127.0.0.1", bearer | {"Host": host})
    remote = TestClient(app, base_url="http://192.0.2.1", client=("127.0.0.1", 1234))
    packet = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "echo_actor"}}
    assert "error" in remote.post("/v1/mcp", headers=bearer | {"Host": "localhost"}, json=packet).json()
    store = app.state.hub.store
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text("broken")
    check("127.0.0.1", bearer)
    _refused(tools, Caller(CLI_TOKEN_NAME, device=True, cli=True, direct=True))
    store.save(Joined("https://app.example", "build-box", "synthetic"))
    check("127.0.0.1", bearer)
    store.clear()
    check("127.0.0.1", bearer, True)


def test_local_session(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    made = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path)))
    token = mcp_bearer(next(p for p in tmux.panes.values() if p.info.session_name == made.tmux_session))
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 1234))
    tools = app.state.mcp
    tools.register_local([Tool("echo_actor", "who", Empty, lambda _: local_caller().actor)])
    headers = {"Authorization": f"Bearer {token}"}
    packet = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "echo_actor"}}
    result = client.post("/v1/mcp", headers=headers, json=packet).json()["result"]
    assert result["content"][0]["text"] == f"session {made.id}"
    project = SqliteTeamRepository(app.state.playbook.db).registered_project
    assert project(made.id) is None
    app.state.teams.set_project(made.id, "acme/web")
    assert project(made.id) == "acme/web"
    for pending, active in ((made.id, None), (None, made.id)):
        tools.concierge = SimpleNamespace(
            session_id=active, starts=SimpleNamespace(pending=SimpleNamespace(session_id=pending))
        )
        app.state.concierge = tools.concierge
        assert "error" in client.post("/v1/mcp", headers=headers, json=packet).json()
        _refused(tools, Caller(f"session {made.id}", made.id, direct=True))


def test_local_transport(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    daemon = LocalDaemon(app.state.settings)
    for key in (SESSION_ENV, HOOK_TOKEN_ENV, MCP_TOKEN_ENV):
        monkeypatch.delenv(key, raising=False)
    sent: list[str] = []

    class Example(BaseModel):
        value: str = "example"

    class Connection:
        def __init__(self, host: str, port: int, timeout: float) -> None:
            assert host == "127.0.0.1"

        def request(self, method: str, path: str, body: bytes, headers: dict[str, str]) -> None:
            assert method == "POST" and path == "/v1/mcp"
            assert json.loads(body)["params"]["arguments"] == {"value": "example"}
            sent.append(headers["Authorization"])

        def getresponse(self) -> Any:
            return self

        status = 307

        def close(self) -> None:
            pass

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    monkeypatch.setenv("HTTP_PROXY", "http://app.example")
    with pytest.raises(DaemonError, match="307"):
        daemon.local_tool("echo_actor", Example())
    assert sent == [f"Bearer {app.state.tokens.extra[CLI_TOKEN_NAME]}"]
    monkeypatch.setenv(SESSION_ENV, "one")
    for token in (None, "", "bad", "session.two.secret"):
        if token is not None:
            monkeypatch.setenv(MCP_TOKEN_ENV, token)
        with pytest.raises(DaemonError, match="session credential"):
            daemon.local_tool("echo_actor", Example())
    assert len(sent) == 1
    monkeypatch.setenv(MCP_TOKEN_ENV, "session.one.secret")
    with pytest.raises(DaemonError, match="307"):
        daemon.local_tool("echo_actor", Example())
    assert len(sent) == 2 and sent[-1] == "Bearer session.one.secret"
    daemon.settings.host = "app.example"
    with pytest.raises(DaemonError, match="loopback"):
        daemon.local_tool("echo_actor", Example())
    assert len(sent) == 2


@pytest.mark.parametrize(
    "header", ["tailscale-user-login", "tailscale-funnel-request", "cf-connecting-ip", "x-forwarded"]
)
def test_forwarding_evidence_can_only_deny(header: str) -> None:
    scope = {
        "type": "http",
        "server": ("127.0.0.1", 8080),
        "client": ("127.0.0.1", 1234),
        "headers": [(b"host", b"localhost")],
    }
    assert direct(HTTPConnection(scope))
    assert not direct(HTTPConnection({**scope, "headers": [(b"host", b"localhost"), (header.encode(), b"")]}))
