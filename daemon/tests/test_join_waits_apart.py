"""`muxtower pair --join` asks a device (`auth/confirm.py`): however long telling the owner takes (a push service that
does not answer), the daemon answers everyone else meanwhile. Made-up data only."""

import asyncio
import threading
from collections.abc import Callable

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.command.listener import CommandOnly
from tests.test_cli_confirm import _paired

STUCK_SECONDS = 5.0  # the push service lets go by itself then: a test that fails does not hang


def test_others_are_answered_while_a_join_tells_the_owner(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    phone = _paired(app, TestClient(app))
    telling, answered = threading.Event(), threading.Event()
    meanwhile: list[bool] = []

    def tell(title: str, text: str) -> int:
        telling.set()
        meanwhile.append(answered.wait(STUCK_SECONDS))
        return 1

    app.state.cli_confirmations.tell = tell

    async def both() -> tuple[int, int]:
        command = httpx.AsyncClient(transport=httpx.ASGITransport(CommandOnly(app)), base_url="http://testserver")
        device = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://testserver", headers=phone)
        async with command, device:
            body = {"url": "https://hub.example", "code": "ABCD-EFGH"}
            join = asyncio.create_task(command.post("/v1/hub", json=body))
            while not telling.is_set():
                await asyncio.sleep(0.01)
            other = await device.get("/v1/me")
            answered.set()
            return (await join).status_code, other.status_code

    assert asyncio.run(both()) == (202, 200)
    assert meanwhile == [True]
