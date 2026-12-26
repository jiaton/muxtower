"""Local tools never join the relay or trust a forwarded address, even with a valid bearer."""

import http.client
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.cli.client import DaemonError, LocalDaemon
from muxtower.errors import Invalid
from muxtower.hooks.ports import HOOK_TOKEN_ENV, MCP_TOKEN_ENV
from muxtower.mcp.caller import CALLER, Caller
from muxtower.mcp.local import local_caller
from muxtower.mcp.tool import Tool
from muxtower.nodes.asked import _team_tool
from muxtower.sessions.launch_marks import SESSION_ENV


class Empty(BaseModel):
    pass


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
    CALLER.set(Caller(CLI_TOKEN_NAME, device=True, cli=True))
    with pytest.raises(Invalid, match="loopback"):
        tools.local_tools["echo_actor"].run(Empty())
    tools.is_node = lambda: True
    check("127.0.0.1", bearer)


def test_local_transport(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    daemon = LocalDaemon(app.state.settings)
    for key in (SESSION_ENV, HOOK_TOKEN_ENV, MCP_TOKEN_ENV):
        monkeypatch.delenv(key, raising=False)
    sent = []

    class Connection:
        def __init__(self, host: str, port: int, timeout: float) -> None:
            assert host == "127.0.0.1"

        def request(self, method: str, path: str, body: str, headers: dict[str, str]) -> None:
            assert method == "POST" and path == "/v1/mcp"
            sent.append(headers["Authorization"])

        def getresponse(self) -> Any:
            return self

        status = 307

        def close(self) -> None:
            pass

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    monkeypatch.setenv("HTTP_PROXY", "http://app.example")
    with pytest.raises(DaemonError, match="307"):
        daemon.local_tool("echo_actor", Empty())
    assert sent == [f"Bearer {app.state.tokens.extra[CLI_TOKEN_NAME]}"]
    monkeypatch.setenv(SESSION_ENV, "one")
    for token in (None, "", "bad", "session.two.secret"):
        if token is not None:
            monkeypatch.setenv(MCP_TOKEN_ENV, token)
        with pytest.raises(DaemonError, match="session credential"):
            daemon.local_tool("echo_actor", Empty())
    assert len(sent) == 1
    monkeypatch.setenv(MCP_TOKEN_ENV, "session.one.secret")
    with pytest.raises(DaemonError, match="307"):
        daemon.local_tool("echo_actor", Empty())
    assert len(sent) == 2 and sent[-1] == "Bearer session.one.secret"
    daemon.settings.host = "app.example"
    with pytest.raises(DaemonError, match="loopback"):
        daemon.local_tool("echo_actor", Empty())
    assert len(sent) == 2
