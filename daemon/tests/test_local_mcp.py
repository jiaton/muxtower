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
from muxtower.command import link
from muxtower.command.listener import CommandOnly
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

    def check(headers: dict[str, str], allowed: bool = False, on: Any = None) -> None:
        at: dict[str, Any] = {"base_url": "http://127.0.0.1", "client": ("127.0.0.1", 1234)}
        client = TestClient(on or CommandOnly(app), headers=headers, **at)
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        listed = client.post("/v1/mcp", json=body).json()["result"]["tools"]
        assert any(t["name"] == "echo_actor" for t in listed) == allowed
        body.update(method="tools/call", params={"name": "echo_actor"})
        answer = client.post("/v1/mcp", json=body).json()
        if allowed:
            assert answer["result"]["content"][0]["text"] == CLI_TOKEN_NAME
        else:
            assert "unknown tool" in answer["error"]["message"]

    check({}, True)
    check(auth)  # a device, on the command's socket or at the port
    check(auth, on=app)
    for header in ("Forwarded", "X-Forwarded-For", "X-Forwarded-Port", "Via", "CF-Ray", "X-Real-IP"):
        check({header: ""})
    with pytest.raises(Invalid, match="no team tool"):
        _team_tool(tools, "build-box", {"tool": "echo_actor", "owner": True})
    _refused(tools, Caller(CLI_TOKEN_NAME, device=True, cli=True))
    store = app.state.hub.store
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text("broken")
    check({})
    _refused(tools, Caller(CLI_TOKEN_NAME, device=True, cli=True, direct=True))
    store.save(Joined("https://app.example", "build-box", "synthetic"))
    check({})
    store.clear()
    check({}, True)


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
    for host in ("app.example", "localhost:", "localhost?", "127.0.0.1#", "127.0.0.1/", "[::1]x", "[::1]:1:2",
                 "localhost:65536"):  # fmt: skip
        assert "error" in client.post("/v1/mcp", headers=headers | {"Host": host}, json=packet).json(), host
    six = client.post("/v1/mcp", headers=headers | {"Host": "[::1]:8080"}, json=packet).json()
    assert "result" in six
    for base, peer in (("http://127.0.0.1", "192.0.2.1"), ("http://127.0.0.1", "unknown"),
                       ("http://192.0.2.1", "127.0.0.1")):  # fmt: skip
        elsewhere = TestClient(app, base_url=base, client=(peer, 1234), headers=headers | {"Host": "localhost"})
        assert "error" in elsewhere.post("/v1/mcp", json=packet).json(), (base, peer)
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
    sent: list[str | None] = []

    class Example(BaseModel):
        value: str = "example"

    class Connection:
        def __init__(self, host: str, port: int, timeout: float) -> None:
            assert host == "127.0.0.1"

        def request(self, method: str, path: str, body: bytes, headers: dict[str, str]) -> None:
            assert method == "POST" and path == "/v1/mcp"
            assert json.loads(body)["params"]["arguments"] == {"value": "example"}
            sent.append(headers.get("Authorization"))

        def getresponse(self) -> Any:
            return self

        status = 307

        def close(self) -> None:
            pass

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    monkeypatch.setattr(link, "by_socket", lambda state_dir, timeout: Connection("127.0.0.1", 0, timeout))
    monkeypatch.setenv("HTTP_PROXY", "http://app.example")
    with pytest.raises(DaemonError, match="307"):  # the command itself: its socket, no credential
        daemon.local_tool("echo_actor", Example())
    assert sent == [None]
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
