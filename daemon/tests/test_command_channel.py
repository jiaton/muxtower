"""The `muxtower` command talks to its daemon over a socket of its own; the network port knows devices, sessions and
nodes only. Made-up data, a fake tmux; a real server on a free port."""

import http.client
import json
import logging
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from starlette.websockets import WebSocketDisconnect

from muxtower.auth.command import command_caller
from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.auth.stream_cookie import COOKIE_NAME
from muxtower.cli.client import DaemonError, LocalDaemon
from muxtower.command.link import OLD_TOKEN, by_socket
from muxtower.config import load_settings
from muxtower.hooks.ports import HOOK_TOKEN_ENV, MCP_TOKEN_ENV
from muxtower.sessions.launch_marks import SESSION_ENV
from muxtower.sessions.models import CreateSession
from tests.command_client import command_client, daemon_of
from tests.fakes import FakeTmux, mcp_bearer
from tests.test_teams import _rpc


class QuickServer(ThreadingHTTPServer):
    def server_bind(self) -> None:  # without asking for this machine's name, which can take many seconds on macOS
        TCPServer.server_bind(self)


ELSEWHERE = ("203.0.113.7", 50000)
MADE_UP = "made-up-token"


@pytest.fixture(autouse=True)
def no_session(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (SESSION_ENV, HOOK_TOKEN_ENV, MCP_TOKEN_ENV):  # as in a terminal, whoever runs the tests
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def paired(app: FastAPI) -> FastAPI:
    app.state.tokens.create("phone")
    app.state.pairing_latch.close()
    return app


@pytest.fixture
def port(paired: FastAPI) -> TestClient:
    """The network port of a daemon a device is paired with."""
    return TestClient(paired, client=ELSEWHERE)


def _kept(tmp_path: Path) -> str:
    """What the state folder's `cli-token` holds; a made-up one where the daemon keeps none."""
    path = tmp_path / "state" / OLD_TOKEN
    return path.read_text().strip() if path.exists() else MADE_UP


def _typed(tmux: FakeTmux) -> list[Any]:
    return [sent for pane in tmux.panes.values() for sent in pane.sent]


def test_a_session_is_started_over_the_commands_own_channel(
    port: TestClient, paired: FastAPI, tmp_path: Path, tmux: FakeTmux
) -> None:
    body = {"runtime": "claude", "cwd": str(tmp_path)}
    for token in (_kept(tmp_path), CLI_TOKEN_NAME, ""):
        answer = port.post("/v1/sessions", headers={"Authorization": f"Bearer {token}"}, json=body)
        assert answer.status_code == 401, answer.status_code
    assert port.post("/v1/sessions", json=body).status_code == 401 and not tmux.panes
    with daemon_of(paired):
        assert LocalDaemon(paired.state.settings).request("POST", "/v1/sessions", body)["id"]
    assert len(tmux.panes) == 1


def test_a_message_is_typed_over_the_commands_own_channel(
    port: TestClient, paired: FastAPI, tmp_path: Path, tmux: FakeTmux
) -> None:
    session = paired.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="work"))
    call = {"name": "send_message", "arguments": {"session_id": session.id, "text": "made-up words"}}
    answer = _rpc(port, _kept(tmp_path), "tools/call", call)
    assert answer.status_code == 401, answer.status_code
    assert not _typed(tmux)
    packet = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call}
    assert not command_client(paired).post("/v1/mcp", json=packet).json()["result"]["isError"]
    assert "made-up words" in str(_typed(tmux))


def test_the_stream_is_a_devices(port: TestClient) -> None:
    for name, taken in (("phone", True), (CLI_TOKEN_NAME, False)):
        state = port.app.state  # type: ignore[attr-defined]
        token = state.tokens.named(name) or command_caller()
        cookie = state.stream_cookies.issue(name, state.tokens.identity(token))
        headers = {"origin": "http://testserver", "cookie": f"{COOKIE_NAME}={cookie}"}
        try:
            with port.websocket_connect("/v1/stream", headers=headers):
                accepted = True
        except WebSocketDisconnect:
            accepted = False
        assert accepted is taken, name


@contextmanager
def _relay(port: int) -> Iterator[int]:
    """Another program on this machine that passes requests on to the port, and does not say for whom."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            on = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            on.request("POST", self.path, body, {k: v for k, v in self.headers.items() if k.lower() != "host"})
            answer = on.getresponse()
            said = answer.read()
            self.send_response(answer.status)
            self.send_header("Content-Length", str(len(said)))
            self.end_headers()
            self.wfile.write(said)
            on.close()

        def log_message(self, *_: Any) -> None: ...

    server = QuickServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def _ask(connection: http.client.HTTPConnection, headers: dict[str, str], path: str = "/v1/devices") -> int:
    if path == "/v1/sessions":
        connection.request("POST", path, "{}", headers)
    else:
        connection.request("GET", path, headers=headers)
    answer = connection.getresponse()
    answer.read()
    connection.close()
    return answer.status


def test_only_a_request_on_the_socket_that_names_nobody_is_the_commands(
    paired: FastAPI, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    for name in ("uvicorn", "uvicorn.access"):  # an earlier test may have left uvicorn's own settings on either
        monkeypatch.setattr(logging.getLogger(name), "propagate", True)
    caplog.set_level(logging.INFO, logger="uvicorn.access")
    settings = paired.state.settings
    phone = f"Bearer {paired.state.tokens.create('tablet')[1]}"
    with daemon_of(paired) as number, _relay(number) as relay:

        def own() -> http.client.HTTPConnection:
            return by_socket(settings.state_dir, 5)

        def tcp(at: int = number) -> http.client.HTTPConnection:
            return http.client.HTTPConnection("127.0.0.1", at, timeout=5)

        assert _ask(own(), {}) == 200 and _ask(own(), {"Authorization": phone}) == 200
        for wrong in ("", "Bearer", "Bearer ", "Bearer wrong", "Basic bWFkZTp1cA==", CLI_TOKEN_NAME):
            assert _ask(own(), {"Authorization": wrong}) == 401, wrong
            assert _ask(tcp(), {"Authorization": wrong}) == 401, wrong
        for name in ("muxtower.command", "X-Muxtower-Command"):  # nothing a request can say of itself
            assert _ask(tcp(), {name: "True"}) == 401
            assert _ask(tcp(), {}, f"/v1/devices?{name}=True") == 401
        assert _ask(tcp(relay), {}, "/v1/sessions") == 401
        assert _ask(tcp(relay), {"Authorization": f"Bearer {MADE_UP}"}, "/v1/sessions") == 401
        # A WebSocket names somebody, there too.
        upgrade = {"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Version": "13",
                   "Sec-WebSocket-Key": "bWFkZS11cC1ub25jZTEyMw=="}  # fmt: skip
        assert _ask(own(), upgrade, "/v1/stream") == 403
        found = LocalDaemon(settings).request("GET", "/v1/connection")
        assert found["funnel_url"] is None
    assert '"GET /v1/devices HTTP/1.1" 200' in caplog.text


# --- another version on the other side --------------------------------------------------------------------------------


class OlderDaemon:
    """A daemon's port as a version before the socket has it: its health, and its own token on the rest."""

    def __init__(self, version: str) -> None:
        self.sent: list[tuple[str, str | None]] = []
        older = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                token = self.headers["Authorization"]
                older.sent.append((self.path, token))
                health = self.path == "/v1/health"
                said = json.dumps({"version": version} if health else []).encode()
                self.send_response(200 if health or token == f"Bearer {MADE_UP}" else 401)
                self.send_header("Content-Length", str(len(said)))
                self.end_headers()
                self.wfile.write(said)

            def log_message(self, *_: Any) -> None: ...

        self.server = QuickServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def older(request: pytest.FixtureRequest) -> Iterator[OlderDaemon]:
    daemon = OlderDaemon(request.param)
    yield daemon
    daemon.server.shutdown()
    daemon.server.server_close()


def _command(tmp_path: Path, port: int) -> LocalDaemon:
    overrides = {"state_dir": tmp_path / "s", "port": port}
    return LocalDaemon(load_settings(config_file=tmp_path / "none.toml", env={}, overrides=overrides))


@pytest.mark.parametrize("older", ["0.1.402"], indirect=True)
def test_the_command_still_asks_a_daemon_from_before_the_socket(
    older: OlderDaemon, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    command = _command(tmp_path, older.port)
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")  # no proxy is told the token
    with pytest.raises(DaemonError, match="try again in a few seconds"):
        command.request("GET", "/v1/devices")
    assert not (tmp_path / "s").exists()  # the file is the daemon's to make
    (tmp_path / "s").mkdir()
    (tmp_path / "s" / OLD_TOKEN).write_text(MADE_UP + "\n")
    assert command.request("GET", "/v1/devices") == []
    assert older.sent[-1] == ("/v1/devices", f"Bearer {MADE_UP}")


@pytest.mark.parametrize("older", ["0.1.403", "0.2.0", "another program's"], indirect=True)
def test_no_other_daemon_is_told_the_old_token(older: OlderDaemon, tmp_path: Path) -> None:
    (tmp_path / "s").mkdir()
    (tmp_path / "s" / OLD_TOKEN).write_text(MADE_UP)
    with pytest.raises(DaemonError, match="command socket does not answer here"):
        _command(tmp_path, older.port).request("GET", "/v1/devices")
    assert older.sent == [("/v1/health", None)]


@pytest.mark.parametrize("older", ["0.1.402"], indirect=True)
def test_a_socket_that_is_busy_is_not_passed_over(older: OlderDaemon, short: Path) -> None:
    run = short / "s" / "run"
    run.mkdir(parents=True, mode=0o700)
    (short / "s" / OLD_TOKEN).write_text(MADE_UP)
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(run / "command.sock"))
        (run / "command.sock").chmod(0o600)
        sock.listen(1)  # a daemon that is starting
        with pytest.raises(DaemonError, match="did not answer within"):
            _command(short, older.port).request("GET", "/v1/devices", timeout=0.2)
    assert older.sent == []


def test_in_a_session_it_fires_with_the_sessions_token_at_the_port(
    paired: FastAPI, tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = paired.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path)))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == made.tmux_session)
    monkeypatch.setenv(MCP_TOKEN_ENV, mcp_bearer(pane))
    monkeypatch.setattr("muxtower.command.link.by_socket", None)  # not asked
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")  # nor a proxy
    with daemon_of(paired) as number:
        command = LocalDaemon(paired.state.settings)
        command.url = f"http://127.0.0.1:{number}"
        with pytest.raises(DaemonError) as refused:  # known, and there is no such trigger
            command.request("POST", "/v1/triggers/fire-by-name", {"name": "nightly"}, as_session=True)
    assert refused.value.status == 404


def test_a_command_from_before_the_socket_is_told_to_update(port: TestClient, tmp_path: Path) -> None:
    """It made itself a token where it found none, and sends that."""
    path = tmp_path / "state" / OLD_TOKEN
    incidents = port.app.state.incidents.tracker  # type: ignore[attr-defined]
    bearer = {"Authorization": f"Bearer {MADE_UP}"}
    packet = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    path.write_text(MADE_UP + "\n")
    for answer in (
        port.get("/v1/devices", headers=bearer),
        port.post("/v1/pair/codes", headers=bearer),
        port.post("/v1/mcp", headers=bearer, json=packet),
    ):
        assert answer.status_code == 409 and "older than the daemon: update it" in answer.json()["detail"]
    assert incidents.counted == 0
    for kept in ("", "\n", None):  # a file that says nothing is nobody's
        path.unlink() if kept is None else path.write_text(kept)
        for sent in ({}, {"Authorization": "Bearer "}, bearer):
            assert port.get("/v1/devices", headers=sent).status_code == 401
            assert port.post("/v1/mcp", headers=sent, json=packet).status_code == 401
    assert incidents.counted == 6
    path.mkdir()
    assert port.get("/v1/devices", headers=bearer).status_code == 401


class Nothing(BaseModel):
    pass


def test_a_local_tool_says_why_the_socket_did_not_answer(tmp_path: Path) -> None:
    overrides = {"state_dir": tmp_path / "s", "host": "192.0.2.1"}
    settings = load_settings(config_file=tmp_path / "none.toml", env={}, overrides=overrides)
    with pytest.raises(DaemonError, match="No such file.*must listen on loopback"):
        LocalDaemon(settings).local_tool("made_up", Nothing())
