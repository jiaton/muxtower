"""A node whose link ends after the hub accepted it and before its first message (`nodes/routes.py`): nothing is left to
say to it, and nothing goes wrong in the hub's log. Made-up nodes on this machine."""

import asyncio
import logging
import socket
import threading
from collections.abc import Callable
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocket, WebSocketDisconnect
from websockets.sync.client import connect

from muxtower.nodes.protocol import CLOSE_INCOMPATIBLE
from muxtower.nodes.routes import node_link
from tests.integration.test_node_link import _until


@pytest.mark.parametrize("close", [True, False], ids=["closed", "dropped"])
@pytest.mark.parametrize("ws", ["websockets", "websockets-sansio"])  # uvicorn's own choice changed between versions
def test_a_node_gone_before_its_hello_leaves_no_traceback(
    make_app: Callable[..., FastAPI], caplog: pytest.LogCaptureFixture, ws: Any, close: bool
) -> None:
    app = make_app()
    _, token = app.state.nodes.claim("mac")
    ended: list[object] = []
    app.state.failed_tokens.ended = ended.append  # called as each request ends (`security/middleware.py`)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None, ws=ws, lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    with caplog.at_level(logging.INFO):
        thread.start()
        _until(lambda: server.started)
        port = server.servers[0].sockets[0].getsockname()[1]
        link = connect(f"ws://127.0.0.1:{port}/v1/nodes/link", subprotocols=["muxtower", f"bearer.{token}"])  # type: ignore[list-item]
        link.recv(timeout=10)  # accepted: the hub has said its first word
        if close:
            link.close()
        else:
            link.socket.shutdown(socket.SHUT_RDWR)  # gone without a word
        _until(lambda: ended)
        server.should_exit = True
        thread.join(10)
    assert [r.getMessage() for r in caplog.records if r.exc_info or r.levelno >= logging.ERROR] == []


def test_a_node_that_stays_without_a_right_hello_is_told(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    _, token = app.state.nodes.claim("mac")
    with TestClient(app).websocket_connect("/v1/nodes/link", subprotocols=["muxtower", f"bearer.{token}"]) as ws:
        ws.send_json({"event": "made-up"})
        with pytest.raises(WebSocketDisconnect) as closed:
            while True:
                ws.receive_text()
    assert closed.value.code == CLOSE_INCOMPATIBLE


def test_a_node_gone_while_the_hub_says_its_first_words_ends_the_link(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    _, token = app.state.nodes.claim("mac")
    sent: list[str] = []

    async def receive() -> dict[str, Any]:
        return {"type": "websocket.connect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message["type"])
        if message["type"] == "websocket.send":
            raise WebSocketDisconnect(1006)

    headers = [(b"sec-websocket-protocol", f"muxtower, bearer.{token}".encode())]
    scope = {"type": "websocket", "app": app, "headers": headers, "path": "/v1/nodes/link", "query_string": b""}
    asyncio.run(node_link(WebSocket(scope, receive, send)))  # type: ignore[arg-type]
    assert sent == ["websocket.accept", "websocket.send"]
