"""A connection ends with its pairing: whichever way a device's token goes, every stream opened with it is closed
(4401) and sent nothing more, here and for the sessions of other computers; those of other devices stay. A token
replaced by a new one of the same name is gone too. Made-up names and addresses only."""

import asyncio
import hashlib
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from muxtower.auth.stream_cookie import COOKIE_NAME
from muxtower.nodes.direct import token_name
from muxtower.nodes.direct_keys import NO_HUB
from muxtower.security.models import FailureKind
from muxtower.sessions.models import Conversation, ConversationItem, ConversationNews
from muxtower.terminal import stream
from muxtower.terminal.patches import ScreenUpdate
from tests.command_client import command_client
from tests.test_security_counting import kinds  # noqa: F401 - a fixture

ELSEWHERE = "build-box~s1"  # a session on another computer, as its hub lists it
CLOSED_SECONDS = 10.0
PHONE = token_name("phone")  # a hub's device, as a computer joined to that hub names it


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@contextmanager
def opened(client: TestClient, token: str) -> Iterator[WebSocketTestSession]:
    with client.websocket_connect("/v1/stream", subprotocols=["muxtower", f"bearer.{token}"]) as ws:
        alive(ws)
        yield ws


def alive(ws: WebSocketTestSession) -> None:
    ws.send_json({"type": "ping"})
    assert ws.receive_json() == {"type": "pong"}


def closed(ws: WebSocketTestSession) -> int:
    """The code it was closed with; any frame before that, or nothing at all for `CLOSED_SECONDS`, fails."""
    got: list[Any] = []

    def receive() -> None:
        try:
            ws.send_json({"type": "ping"})  # answered at once by a connection that is still there
            got.append(ws.receive_json())
        except WebSocketDisconnect as end:
            got.append(end)

    waiting = threading.Thread(target=receive, daemon=True)  # a receive has no time limit of its own
    waiting.start()
    waiting.join(CLOSED_SECONDS)
    assert got, "neither closed nor sent anything"
    assert isinstance(got[0], WebSocketDisconnect), f"still sent: {got[0]}"
    return got[0].code


@pytest.fixture
def elsewhere(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, bool]]:
    """`ELSEWHERE` can be read; which screens are watched, as it is asked for."""
    watched: list[tuple[str, bool]] = []
    directory = app.state.directory
    monkeypatch.setattr(directory, "screen", lambda *_: SimpleNamespace(ansi="one", text="one"))
    monkeypatch.setattr(directory, "watch_screen", lambda sid, _history, on: watched.append((sid, on)))
    items = [ConversationItem(seq=1, kind="prompt", text="hi")]
    monkeypatch.setattr(
        directory, "conversation", lambda sid, *_: Conversation(session_id=sid, items=items, latest_seq=1)
    )
    return watched


def follow_all(ws: WebSocketTestSession) -> None:
    for topic in ("sessions", "screen", "conversation"):
        ws.send_json({"type": "subscribe", "topic": topic, "session_id": ELSEWHERE})
        assert ws.receive_json()["type"] == topic


def publish_all(app: FastAPI) -> None:
    app.state.bus.publish("sessions", None)
    app.state.bus.publish(f"screen:{ELSEWHERE}", ScreenUpdate(ansi="two", seq=2))
    news = ConversationNews([ConversationItem(seq=2, kind="reply", text="done")])
    app.state.bus.publish(f"conversation:{ELSEWHERE}", news)


def by_a_device(app: FastAPI, client: TestClient, name: str, other: str) -> None:
    assert client.delete(f"/v1/devices/{name}", headers=bearer(other)).status_code == 204


def by_the_command(app: FastAPI, client: TestClient, name: str, other: str) -> None:
    assert command_client(app).delete(f"/v1/devices/{name}").status_code == 204


def by_the_hub(app: FastAPI, client: TestClient, name: str, other: str) -> None:
    app.state.hub.api.handle("revoke_token", {"name": name})


def new_key(app: FastAPI, name: str) -> str:
    app.state.hub.keys.settle()
    key: str = app.state.hub.api.mint_token(name, NO_HUB)
    return key


def by_a_new_key(app: FastAPI, client: TestClient, name: str, other: str) -> None:
    new_key(app, name)


WAYS = [by_a_device, by_the_command, by_the_hub, by_a_new_key]


@pytest.mark.parametrize("end", WAYS)
def test_a_connection_ends_with_its_pairing(
    app: FastAPI,
    client: TestClient,
    elsewhere: list[tuple[str, bool]],
    end: Callable[[FastAPI, TestClient, str, str], None],
) -> None:
    app.state.hub.keys.settle()
    _, token = app.state.tokens.create(PHONE)
    _, other = app.state.tokens.create("laptop")
    with opened(client, token) as one, opened(client, token) as two, opened(client, other) as stays:
        for ws in (one, two, stays):
            follow_all(ws)
        end(app, client, PHONE, other)
        publish_all(app)
        assert [closed(one), closed(two)] == [4401, 4401]
        assert [stays.receive_json()["type"] for _ in range(2)] == ["screen", "conversation"]
        alive(stays)
    assert elsewhere.count((ELSEWHERE, True)) == elsewhere.count((ELSEWHERE, False)) == 3
    assert client.get("/v1/me", headers=bearer(token)).status_code == 401


def test_the_new_key_of_the_same_device_connects(app: FastAPI, client: TestClient) -> None:
    old = new_key(app, PHONE)
    with opened(client, old) as before:
        new = new_key(app, PHONE)
        assert closed(before) == 4401
        with opened(client, new) as after:
            alive(after)
        with pytest.raises(WebSocketDisconnect), opened(client, old):
            pass


def cookie_of(client: TestClient, token: str) -> dict[str, str]:
    """As the bundled app asks for it, and as its browser sends it."""
    assert client.post("/v1/stream/cookie", headers=bearer(token)).status_code == 204
    value = client.cookies.get(COOKIE_NAME)
    client.cookies.clear()
    return {"cookie": f"{COOKIE_NAME}={value}", "origin": "http://testserver"}


def refused(client: TestClient, headers: dict[str, str], **kwargs: Any) -> int:
    with pytest.raises(WebSocketDisconnect) as end, client.websocket_connect("/v1/stream", headers=headers, **kwargs):
        pass
    return end.value.code


def test_a_connection_by_cookie_ends_with_its_token(app: FastAPI, client: TestClient) -> None:
    _, token = app.state.tokens.create("phone")
    with client.websocket_connect("/v1/stream", headers=cookie_of(client, token)) as ws:
        alive(ws)
        app.state.tokens.revoke("phone")
        assert closed(ws) == 4401


@pytest.mark.parametrize("again", [False, True], ids=["removed", "removed, and another has its name"])
def test_a_cookie_is_for_the_token_it_was_issued_to(
    app: FastAPI,
    client: TestClient,
    kinds: list[FailureKind],  # noqa: F811
    again: bool,
) -> None:
    _, token = app.state.tokens.create("phone")
    cookie = cookie_of(client, token)
    app.state.tokens.revoke("phone")
    if again:  # in the same row, as the last one removed
        _, token = app.state.tokens.create("phone")
    assert refused(client, cookie) == 4401
    assert kinds == []  # one of our own, for something that has ended
    if again:
        with client.websocket_connect("/v1/stream", headers=cookie_of(client, token)) as ws:
            alive(ws)
        # An old cookie that the browser sends along stands in nobody's way.
        offered = ["muxtower", f"bearer.{token}"]
        with client.websocket_connect("/v1/stream", headers=cookie, subprotocols=offered) as ws:
            alive(ws)


def test_a_cookie_from_before_there_was_a_mark_leads_to_a_new_one(
    app: FastAPI,
    client: TestClient,
    kinds: list[FailureKind],  # noqa: F811
) -> None:
    _, token = app.state.tokens.create("phone")
    payload = f"cGhvbmU.{int(time.time()) + 3600}"  # name and time only, signed by this daemon
    old = f"{COOKIE_NAME}={payload}.{app.state.stream_cookies._sig(payload)}"
    assert refused(client, {"cookie": old, "origin": "http://testserver"}) == 4401
    assert kinds == []
    with client.websocket_connect("/v1/stream", headers=cookie_of(client, token)) as ws:
        alive(ws)


def test_a_cookie_past_its_time_or_not_signed_here_is_refused(
    app: FastAPI,
    client: TestClient,
    kinds: list[FailureKind],  # noqa: F811
) -> None:
    """Each with the right name and the right mark."""
    _, token = app.state.tokens.create("phone")
    cookie = cookie_of(client, token)
    name, mark, expires, signature = cookie["cookie"].removeprefix(f"{COOKIE_NAME}=").split(".")

    def sent(*parts: str) -> dict[str, str]:
        return {**cookie, "cookie": f"{COOKIE_NAME}={'.'.join(parts)}"}

    past = f"{name}.{mark}.{int(time.time()) - 1}"
    assert refused(client, sent(past, app.state.stream_cookies._sig(past))) == 4401
    assert kinds == []  # one of our own
    assert refused(client, sent(name, mark, str(int(expires) + 1), signature)) == 4401
    assert refused(client, sent(name, mark, expires, signature[::-1])) == 4401
    assert kinds == [FailureKind.DEVICE_TOKEN] * 2


def test_a_cookie_by_the_shared_token_goes_by_its_value(make_app: Callable[..., FastAPI]) -> None:
    shared = {"shared_token": "made-up-shared-token"}
    cookie = cookie_of(TestClient(make_app(pairing=shared)), shared["shared_token"])
    with TestClient(make_app(pairing=shared)).websocket_connect("/v1/stream", headers=cookie) as ws:
        alive(ws)  # after a restart
    changed = make_app(pairing={"shared_token": "another-made-up-token"})
    assert refused(TestClient(changed), cookie) == 4401
    assert refused(TestClient(make_app()), cookie) == 4401  # no shared token any more
    # Nor does it give away what was in it: nothing in the cookie is a plain digest of the value.
    plain = hashlib.sha256(shared["shared_token"].encode()).hexdigest()
    assert all(part not in plain for part in cookie["cookie"].split(".")[1:2])


def test_the_shared_tokens_connection_stays(make_app: Callable[..., FastAPI]) -> None:
    app = make_app(pairing={"shared_token": "made-up-shared-token"})
    client = TestClient(app)
    _, token = app.state.tokens.create("phone")
    with opened(client, "made-up-shared-token") as shared, opened(client, token) as phone:
        app.state.tokens.revoke("phone")
        assert not app.state.tokens.revoke("shared")
        assert closed(phone) == 4401
        alive(shared)


@pytest.mark.parametrize("end", [by_the_hub, by_a_new_key])
def test_a_token_that_goes_as_its_connection_opens(
    app: FastAPI,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    end: Callable[[FastAPI, TestClient, str, str], None],
) -> None:
    """Also where the new key of that name gets the row id of the one before."""
    app.state.hub.keys.settle()
    _, token = app.state.tokens.create(PHONE)
    checked = stream._authenticate

    def then_gone(ws: Any) -> Any:
        found = checked(ws)
        end(app, client, PHONE, "")
        return found

    monkeypatch.setattr(stream, "_authenticate", then_gone)
    with client.websocket_connect("/v1/stream", subprotocols=["muxtower", f"bearer.{token}"]) as ws:
        assert closed(ws) == 4401


def test_a_token_that_could_not_be_removed_keeps_its_connection(
    app: FastAPI, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = app.state.tokens.create("phone")
    db = app.state.tokens.repo.db
    with opened(client, token) as ws:
        with db.connect() as conn:  # the codes go in the transaction of the token: that fails, and both stay
            conn.execute("ALTER TABLE pair_codes RENAME TO away")
        with pytest.raises(Exception, match="pair_codes"):
            app.state.tokens.revoke("phone")
        with db.connect() as conn:
            conn.execute("ALTER TABLE away RENAME TO pair_codes")
        alive(ws)


def test_nothing_goes_out_from_the_moment_the_token_is_gone(app: FastAPI) -> None:
    """Also before the event loop gets to close it."""
    sent: list[str] = []

    async def send_text(text: str) -> None:
        sent.append(text)

    async def run() -> None:
        device, _ = app.state.tokens.create("phone")
        held = app.state.tokens.connections.add(device)
        connection = stream._Connection(SimpleNamespace(app=app, send_text=send_text), held)  # type: ignore[arg-type]
        await connection.list_sessions(True)
        await connection.send(stream.PongFrame())
        await connection.send_sessions()
        assert len(sent) == 2
        app.state.tokens.revoke("phone")
        await connection.send(stream.PongFrame())
        await connection.send_sessions(always=True)
        assert len(sent) == 2

    asyncio.run(run())


def test_a_connection_that_ended_is_no_failed_credential(
    app: FastAPI,
    client: TestClient,
    kinds: list[FailureKind],  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, token = app.state.tokens.create("phone")
    with opened(client, token) as one, opened(client, token) as two:
        app.state.tokens.revoke("phone")
        assert [closed(one), closed(two)] == [4401, 4401]
    assert kinds == [] and "failed credential" not in caplog.text


def test_nothing_is_kept_of_a_connection_that_is_over(app: FastAPI, client: TestClient) -> None:
    _, token = app.state.tokens.create("phone")
    with opened(client, token):
        assert app.state.tokens.connections.count() == 1
    until = time.monotonic() + 10
    while app.state.tokens.connections.count() and time.monotonic() < until:
        time.sleep(0.01)
    assert app.state.tokens.connections.count() == 0
