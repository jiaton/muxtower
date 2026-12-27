"""How a test asks as the `muxtower` command: as its socket's listener hands it on, or over the socket."""

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.command.listener import CommandOnly, CommandSocket
from muxtower.lan.live import LanServer


def command_client(app: Any) -> TestClient:
    return TestClient(CommandOnly(app))


def command_rpc(app: FastAPI, method: str, params: dict[str, Any] | None = None) -> httpx.Response:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return command_client(app).post("/v1/mcp", json=body)


def command_tool(app: FastAPI, tool: str, /, **arguments: Any) -> str:
    result = command_rpc(app, "tools/call", {"name": tool, "arguments": arguments}).json()["result"]
    text: str = result["content"][0]["text"]
    return ("ERROR " if result["isError"] else "") + text


@contextmanager
def daemon_of(app: FastAPI) -> Iterator[int]:
    """The app served as `muxtower serve` does, on a free port (yielded) and on the command's socket."""
    settings = app.state.settings
    server = LanServer(uvicorn.Config(app, host="127.0.0.1", port=0, proxy_headers=False, log_config=None))
    server.command = CommandSocket(settings.state_dir)
    server.command.open()
    place = server.command.place
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        until = time.monotonic() + 60
        while not server.started and time.monotonic() < until:
            time.sleep(0.01)
        yield server.servers[0].sockets[0].getsockname()[1]
    finally:
        server.should_exit = True
        thread.join(60)
        server.command.close()
        if place is not None:
            place.lock.unlink(missing_ok=True)  # it may be in /tmp: a daemon leaves it, a test does not
