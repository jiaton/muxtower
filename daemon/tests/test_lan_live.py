"""Live listeners against the uvicorn installed here, on real sockets (127.0.0.1): the gate for a uvicorn bump.
A listener added while serving answers; a removed one refuses new connections while a request on another
listener finishes; once shutdown starts, LAN listeners refuse at once."""

import asyncio
import socket
from collections.abc import AsyncIterator, Callable

import pytest
import uvicorn
import uvloop

from muxtower.lan import live
from muxtower.lan.live import LanServer, LiveUnavailable


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


class App:
    def __init__(self) -> None:
        self.release = asyncio.Event()

    async def __call__(self, scope: dict, receive: object, send: object) -> None:  # type: ignore[type-arg]
        if scope["type"] == "lifespan":
            while True:
                message = await receive()  # type: ignore[operator]
                kind = message["type"].removeprefix("lifespan.")
                await send({"type": f"lifespan.{kind}.complete"})  # type: ignore[operator]
                if kind == "shutdown":
                    return
        if scope["path"] == "/slow":
            await self.release.wait()
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"2")]})  # type: ignore[operator]
        await send({"type": "http.response.body", "body": b"ok"})  # type: ignore[operator]


async def get(port: int, path: str = "/") -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"GET {path} HTTP/1.1\r\nHost: test\r\nConnection: close\r\n\r\n".encode())
    await writer.drain()
    body = await asyncio.wait_for(reader.read(), 5)
    writer.close()
    return body


async def refused(port: int) -> bool:
    try:
        await get(port)
    except (ConnectionRefusedError, ConnectionResetError, asyncio.IncompleteReadError):
        return True
    return False


@pytest.fixture
async def serving(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[tuple[LanServer, App, int, asyncio.Task[None]]]:
    monkeypatch.setattr(live, "bindable", lambda address: address == "127.0.0.1")  # loopback stands in for a LAN
    app = App()
    primary = socket.create_server(("127.0.0.1", 0))
    server = LanServer(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=5))
    task = asyncio.create_task(server.serve(sockets=[primary]))
    for _ in range(200):
        if server.started:
            break
        await asyncio.sleep(0.01)
    assert server.started
    yield server, app, primary.getsockname()[1], task
    app.release.set()
    server.should_exit = True
    await asyncio.wait_for(task, 10)
    primary.close()


async def test_add_serve_and_remove_live(serving: tuple[LanServer, App, int, asyncio.Task[None]]) -> None:
    server, app, primary, _ = serving
    server.check()
    lan = free_port()
    await server.add("127.0.0.1", lan)
    assert server.bound() == {"127.0.0.1"}
    assert (await get(lan)).endswith(b"ok")
    slow = asyncio.create_task(get(primary, "/slow"))  # in flight on another listener
    await asyncio.sleep(0.2)
    server.remove("127.0.0.1")
    assert server.bound() == set()
    assert await refused(lan)
    app.release.set()
    assert (await slow).endswith(b"ok")


async def test_shutdown_closes_lan_listeners_first(serving: tuple[LanServer, App, int, asyncio.Task[None]]) -> None:
    server, app, primary, task = serving
    lan = free_port()
    await server.add("127.0.0.1", lan)
    slow = asyncio.create_task(get(primary, "/slow"))  # keeps uvicorn's graceful wait busy
    await asyncio.sleep(0.2)
    server.should_exit = True
    await asyncio.sleep(0.5)  # shutdown has started and waits on the slow request
    assert not task.done()
    assert await refused(lan)
    await server.add("127.0.0.1", free_port())  # stopping: adds nothing
    assert server.bound() == set()
    app.release.set()
    await slow


async def test_never_a_wildcard_or_loopback_with_the_real_check() -> None:
    server = LanServer(uvicorn.Config(App()))
    for address in ("0.0.0.0", "127.0.0.1", "100.64.1.2", "203.0.113.5"):  # noqa: S104
        with pytest.raises(LiveUnavailable):
            await server.add(address, 1)


LOOPS = [asyncio.new_event_loop, uvloop.new_event_loop]


class Noted(App):
    def __init__(self) -> None:
        super().__init__()
        self.stopped = False

    async def __call__(self, scope: dict, receive: object, send: object) -> None:  # type: ignore[type-arg]
        await super().__call__(scope, receive, send)
        self.stopped |= scope["type"] == "lifespan"


def test_a_port_another_took_in_the_same_moment_ends_it(caplog: pytest.LogCaptureFixture) -> None:
    """Both could bind it, and only listening refuses the second: uvloop says nothing of that and serves nobody."""
    with socket.socket() as first, socket.socket() as second:
        for sock in (first, second):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        first.bind(("127.0.0.1", 0))
        second.bind(first.getsockname())
        first.listen()
        app, began = Noted(), []
        server = LanServer(uvicorn.Config(app, port=first.getsockname()[1], log_level="warning", log_config=None))
        server.after_start = lambda: began.append(True)

        async def serve() -> None:
            serving = asyncio.create_task(server.serve(sockets=[second]))
            await asyncio.wait([serving], timeout=3)
            server.should_exit = True  # one that serves all the same ends too, and is found out below
            await serving

        with asyncio.Runner(loop_factory=uvloop.new_event_loop) as runner, pytest.raises(SystemExit) as ended:
            runner.run(serve())
    assert ended.value.code == 3 and app.stopped and not server.started and not began
    assert f"port {server.config.port} is in use by another program" in caplog.text


@pytest.mark.parametrize("loop", LOOPS)
def test_it_starts_on_a_free_port_on_either_loop(loop: Callable[[], asyncio.AbstractEventLoop]) -> None:
    async def serve() -> bytes:
        server = LanServer(uvicorn.Config(App(), host="127.0.0.1", port=free_port(), log_level="warning"))
        serving = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.01)
        answer = await get(server.config.port)
        server.should_exit = True
        await serving
        return answer

    with asyncio.Runner(loop_factory=loop) as runner:
        assert runner.run(asyncio.wait_for(serve(), 10)).endswith(b"ok")


def test_check_refuses_a_server_without_the_shutdown_override() -> None:
    class Plain(LanServer):
        shutdown = uvicorn.Server.shutdown  # type: ignore[assignment]

    server = Plain(uvicorn.Config(App()))
    server.config.load()
    server.lifespan = server.config.lifespan_class(server.config)
    with pytest.raises(LiveUnavailable):
        server.check()
