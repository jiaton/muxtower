"""The bearer must still identify the same ordinary launch when a local playbook edit commits."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.mcp.caller import Caller
from muxtower.playbook.tools import GET, WRITE
from muxtower.sessions.ports import SessionSource
from tests.fakes import FakeTmux, mcp_bearer
from tests.test_local_playbook import EDIT, PROJECT, Hub
from tests.test_recovery import AGENT

REFUSED = "current MCP credential"


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Hub:
    hub = Hub(app, tmux, tmp_path)
    app.state.teams.set_project(hub.sid, "acme/web")
    return hub


def _unchanged(hub: Hub, events: list[str]) -> None:
    for scope in ("shared", PROJECT):
        assert hub.store.part(scope).version == 0
        assert hub.store.versions(scope) == []
    assert "playbook" not in events


@pytest.mark.parametrize(
    "changes",
    [
        {"interrupted_at": datetime(2025, 1, 1, tzinfo=UTC)},
        {"login_terminal": True},
        {"source": SessionSource.ADOPTED},
    ],
)
def test_retained_credential_cannot_edit(hub: Hub, changes: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    repo = hub.state.sessions.repo
    repo.upsert(replace(repo.get(hub.sid), **changes))
    events: list[str] = []
    monkeypatch.setattr(hub.state.bus, "publish", lambda topic, payload: events.append(topic))
    for scope in ("shared", PROJECT):
        hub.call(GET, {"scope": scope}, REFUSED)
        hub.call(WRITE, EDIT | {"scope": scope}, REFUSED)
    _unchanged(hub, events)
    # The existing read tool still accepts the session's bearer.
    packet = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "read_playbook"}}
    assert not hub.client.post("/v1/mcp", headers=hub.headers, json=packet).json()["result"]["isError"]


@pytest.mark.parametrize("scope", ["shared", PROJECT])
@pytest.mark.parametrize("change", ["rotate", "delete"])
def test_credential_changes_after_authentication(
    hub: Hub, scope: str, change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = hub.state.sessions.repo
    tools = hub.state.mcp
    find = tools.find
    events: list[str] = []
    checked: list[bool] = []
    monkeypatch.setattr(hub.state.bus, "publish", lambda topic, payload: events.append(topic))

    def after_auth(name: str, caller: Caller) -> Any:
        tool = find(name, caller)
        assert tool and caller.current_launch and caller.current_launch()
        if change == "rotate":
            repo.upsert(replace(repo.get(hub.sid), hook_token_hash="0" * 64))
        else:
            repo.delete(hub.sid)
        get = repo.get

        def persisted(sid: str) -> Any:
            checked.append(hub.store.db.in_transaction)
            return get(sid)

        monkeypatch.setattr(repo, "get", persisted)
        return tool

    monkeypatch.setattr(tools, "find", after_auth)
    hub.call(WRITE, EDIT | {"scope": scope}, REFUSED)
    assert True in checked
    _unchanged(hub, events)


def test_recovery_requires_the_new_launch(hub: Hub, tmux: FakeTmux, auth: dict[str, str]) -> None:
    sessions = hub.state.sessions
    record = sessions.repo.get(hub.sid)
    record.agent_id = AGENT
    tmux.panes.clear()
    sessions.interrupt(record)
    hub.call(WRITE, EDIT, REFUSED)
    response = hub.client.post("/v1/recovery", json={"session_ids": [hub.sid]}, headers=auth)
    assert response.status_code == 200 and response.json()[0]["id"] == hub.sid
    packet = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": WRITE, "arguments": EDIT}}
    assert hub.client.post("/v1/mcp", headers=hub.headers, json=packet).status_code == 401
    token = mcp_bearer(next(iter(tmux.panes.values())))
    hub.headers = {"Authorization": f"Bearer {token}"}
    for scope in ("shared", PROJECT):
        assert hub.call(WRITE, EDIT | {"scope": scope})["version"] == 1
