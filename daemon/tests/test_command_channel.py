"""The `muxtower` command talks to its daemon over a socket of its own; the network port knows devices, sessions and
nodes only. Made-up data, a fake tmux."""

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.auth.stream_cookie import COOKIE_NAME
from muxtower.sessions.models import CreateSession
from tests.fakes import FakeTmux
from tests.test_teams import _rpc

ELSEWHERE = ("203.0.113.7", 50000)


@pytest.fixture
def port(make_app: Callable[..., FastAPI]) -> TestClient:
    """The network port of a daemon a device is paired with."""
    app = make_app()
    app.state.tokens.create("phone")
    app.state.pairing_latch.close()
    return TestClient(app, client=ELSEWHERE)


def _kept(tmp_path: Path) -> str:
    """What the state folder's `cli-token` holds; a made-up one where the daemon keeps none."""
    path = tmp_path / "state" / "cli-token"
    return path.read_text().strip() if path.exists() else "made-up"


@pytest.mark.xfail(strict=True, reason="the command has no channel of its own yet")
def test_a_session_is_started_over_the_commands_own_channel(port: TestClient, tmp_path: Path, tmux: FakeTmux) -> None:
    body = {"runtime": "claude", "cwd": str(tmp_path)}
    answer = port.post("/v1/sessions", headers={"Authorization": f"Bearer {_kept(tmp_path)}"}, json=body)
    assert answer.status_code == 401, answer.status_code
    assert not tmux.panes


@pytest.mark.xfail(strict=True, reason="the command has no channel of its own yet")
def test_a_message_is_typed_over_the_commands_own_channel(port: TestClient, tmp_path: Path, tmux: FakeTmux) -> None:
    session = port.app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="work"))  # type: ignore[attr-defined]
    call = {"name": "send_message", "arguments": {"session_id": session.id, "text": "made-up words"}}
    answer = _rpc(port, _kept(tmp_path), "tools/call", call)
    assert answer.status_code == 401, answer.status_code
    assert not [sent for pane in tmux.panes.values() for sent in pane.sent]


@pytest.mark.xfail(strict=True, reason="the command has no channel of its own yet")
def test_the_stream_is_a_devices(port: TestClient) -> None:
    for name, taken in (("phone", True), (CLI_TOKEN_NAME, False)):
        cookie = port.app.state.stream_cookies.issue(name)  # type: ignore[attr-defined]
        headers = {"origin": "http://testserver", "cookie": f"{COOKIE_NAME}={cookie}"}
        try:
            with port.websocket_connect("/v1/stream", headers=headers):
                accepted = True
        except WebSocketDisconnect:
            accepted = False
        assert accepted is taken, name
