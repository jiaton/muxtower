"""The keys a computer gave its hub's devices belong to one joining: whenever the hub that is stored is another than the
one they were made for, or none, they go, in one transaction with the note of whose they are. What is paired with the
computer itself stays. Made-up names only."""

import asyncio
import json
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.auth.latch import LATCH_FILE
from muxtower.errors import Conflict, Unavailable
from muxtower.nodes.direct import token_name
from muxtower.nodes.direct_keys import joining_of
from muxtower.nodes.session import LinkSession
from muxtower.nodes.store import HubStore, Joined
from tests.command_client import command_client
from tests.integration.test_node_switch import Unreadable
from tests.test_connection_ends import bearer, closed, opened

A = Joined("http://a.example", "build-box", "mxn_made-up-a")
AGAIN = Joined("http://a.example", "build-box", "mxn_made-up-a-again")
B = Joined("http://b.example", "build-box", "mxn_made-up-b")
PHONE, TABLET = token_name("phone"), token_name("tablet")


def names(app: FastAPI) -> list[str]:
    return sorted(t.name for t in app.state.tokens.list())


def joined(app: FastAPI, hub: Joined | None) -> None:
    """What is stored says so; nothing else has happened yet."""
    store = app.state.hub.store
    if hub is None:
        store.clear()
    else:
        store.save(hub)


def with_keys(app: FastAPI) -> tuple[str, str]:
    """Joined to A, with a key for the phone, and a laptop paired here: their tokens."""
    joined(app, A)
    app.state.hub.keys.settle()
    _, laptop = app.state.tokens.create("laptop")
    return app.state.hub.keys.mint(PHONE, joining_of(A)), laptop


@pytest.mark.parametrize("now", [None, AGAIN, B], ids=["no hub", "the same hub again", "another hub"])
def test_the_keys_of_one_joining_go_when_another_is_stored(
    app: FastAPI, client: TestClient, now: Joined | None
) -> None:
    key, laptop = with_keys(app)
    code = client.post("/v1/pair/codes", headers=bearer(key)).json()["code"]
    with opened(client, key) as direct, opened(client, laptop) as own:
        app.state.hub.keys.settle()
        assert names(app) == [PHONE, "laptop"]  # the same joining: kept
        joined(app, now)
        app.state.hub.keys.settle()
        assert names(app) == ["laptop"]
        assert closed(direct) == 4401
        own.send_json({"type": "ping"})
        assert own.receive_json() == {"type": "pong"}
    for path in ("/v1/me", "/v1/sessions", "/v1/sessions/s1/shared/f1"):
        assert client.get(path, headers=bearer(key)).status_code == 401, path
    assert client.get("/v1/sessions", headers=bearer(laptop)).status_code == 200
    # The code it made goes with it, as with any device that is removed.
    assert client.post("/v1/pair/claim", json={"code": code, "device_name": "new"}).status_code == 401


def test_a_device_paired_here_by_way_of_a_key_is_the_computer_s_own(app: FastAPI, client: TestClient) -> None:
    key, _ = with_keys(app)
    code = client.post("/v1/pair/codes", headers=bearer(key)).json()["code"]
    paired = client.post("/v1/pair/claim", json={"code": code, "device_name": "desk"}).json()["token"]
    joined(app, None)
    app.state.hub.keys.settle()
    assert names(app) == ["desk", "laptop"]
    assert client.get("/v1/me", headers=bearer(paired)).status_code == 200


def as_0_1_412_left_it(make_app: Callable[..., FastAPI], hub: Joined | None) -> FastAPI:
    """Two keys and a laptop, and no note of whose the keys are."""
    app = make_app()
    joined(app, hub)
    for name in (PHONE, TABLET, "laptop"):
        app.state.tokens.create(name)
    with app.state.tokens.repo.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM direct_keys").fetchone()[0] == 0
    return app


@pytest.mark.parametrize("hub", [A, None], ids=["joined", "no hub"])
def test_keys_from_before_there_was_a_note_go_once(
    make_app: Callable[..., FastAPI], tmp_path: Path, hub: Joined | None
) -> None:
    latch = tmp_path / "state" / LATCH_FILE
    app = as_0_1_412_left_it(make_app, hub)
    latch.write_text("closed\n")
    app.state.hub.keys.settle()
    assert names(app) == ["laptop"]
    if hub is not None:
        app.state.hub.keys.mint(PHONE, joining_of(hub))
    kept = names(app)
    for _ in range(2):  # a restart, another update
        app = make_app()
        app.state.hub.keys.settle()
        assert names(app) == kept
    assert latch.read_text() == "closed\n"


def test_an_older_version_in_between_keeps_what_the_same_joining_has(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    with_keys(app)
    app = make_app()  # 0.1.412 for a while: it knows no note, and makes keys as it did
    app.state.tokens.create(TABLET)
    app = make_app()
    app.state.hub.keys.settle()
    assert names(app) == [PHONE, TABLET, "laptop"]
    joined(app, B)  # joined another under the older version
    app.state.hub.keys.settle()
    assert names(app) == ["laptop"]


@pytest.mark.parametrize("step", ["device_tokens", "pair_codes", "direct_keys"])
def test_all_of_it_or_nothing(make_app: Callable[..., FastAPI], step: str) -> None:
    """Stopped at any step, the keys and the note are as they were, and the next start does it all."""
    app = make_app()
    key, _ = with_keys(app)
    joined(app, None)
    with app.state.tokens.repo.db.connect() as conn:
        event = "INSERT OR UPDATE" if step == "direct_keys" else "DELETE"
        for at in event.split(" OR "):
            conn.execute(
                f"CREATE TRIGGER stop_{at} BEFORE {at} ON {step} BEGIN SELECT RAISE(ABORT, 'stopped here'); END"
            )
    with TestClient(app) as client:
        if step == "pair_codes":
            client.post("/v1/pair/codes", headers=bearer(key))
        with opened(client, key) as ws:
            with pytest.raises(sqlite3.DatabaseError, match="stopped here"):
                app.state.hub.keys.settle()
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}  # not committed: nothing ended
    assert names(app) == [PHONE, "laptop"] and app.state.hub.keys.noted() == joining_of(A)
    with app.state.tokens.repo.db.connect() as conn:
        for (trigger,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'stop_%'"):
            conn.execute(f"DROP TRIGGER {trigger}")
    app = make_app()
    app.state.hub.keys.settle()
    assert names(app) == ["laptop"] and app.state.hub.keys.noted() == joining_of(None)


def test_a_hub_that_cannot_be_read_is_waited_for(
    make_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    app = as_0_1_412_left_it(make_app, A)
    hub = app.state.hub
    hub.store = hub.keys.store = HubStore(hub.store.path)  # a new process: it has not read it yet
    file = Unreadable(hub.store.path, monkeypatch)
    file.on = True
    with pytest.raises(Unavailable):
        hub.keys.settle()
    assert names(app) == [PHONE, TABLET, "laptop"] and hub.keys.noted() is None
    file.on = False
    hub.keys.settle()
    app.state.hub.keys.mint(PHONE, joining_of(A))
    file.on = True  # for a moment, in the same joining: nothing to do, nothing to wait for
    assert hub.keys.settle() == joining_of(A) and names(app) == [PHONE, "laptop"]


@pytest.mark.parametrize("now", [None, B], ids=["no hub", "another hub"])
def test_a_key_is_made_for_the_joining_its_link_belongs_to_only(app: FastAPI, now: Joined | None) -> None:
    with_keys(app)
    joined(app, now)
    app.state.hub.keys.settle()
    with pytest.raises(Conflict):  # asked over the link to the hub before, answered only now
        app.state.hub.keys.mint(PHONE, joining_of(A))
    assert names(app) == ["laptop"]


def test_a_link_asks_for_keys_of_its_own_joining_whatever_is_noted(app: FastAPI) -> None:
    """A link may live a moment longer than its joining: its call runs, or it has only just connected, as the note
    says another already."""
    with_keys(app)
    joined(app, B)
    app.state.hub.keys.settle()
    sent: list[dict[str, Any]] = []

    async def send(frame: str) -> None:
        sent.append(json.loads(frame))

    async def asked_over(joining: Joined) -> dict[str, Any]:
        ws: Any = SimpleNamespace(send=send)
        state = app.state
        session = LinkSession(ws, state.hub.api, state.monitor, state.bus, state.hub.hello, joining=joining_of(joining))
        await session.answer({"id": len(sent) + 1, "method": "mint_token", "params": {"name": PHONE}})
        return sent[-1]

    refused = asyncio.run(asked_over(A))
    assert not refused.get("result") and names(app) == ["laptop"], refused
    assert asyncio.run(asked_over(B))["result"].startswith("mxt_") and names(app) == [PHONE, "laptop"]


def test_a_key_being_made_as_the_hub_changes_is_not_left(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """Made before the clean-up, it goes with the others; the clean-up waits for it."""
    with_keys(app)
    keys, tokens = app.state.hub.keys, app.state.tokens
    making, go_on = threading.Event(), threading.Event()
    create = tokens.create

    def slowly(name: str) -> Any:
        making.set()
        assert go_on.wait(10)
        return create(name)

    monkeypatch.setattr(tokens, "create", slowly)
    minting = threading.Thread(target=keys.mint, args=(PHONE, joining_of(A)))
    minting.start()
    assert making.wait(10)
    joined(app, None)
    settling = threading.Thread(target=keys.settle)
    settling.start()
    go_on.set()
    minting.join(10)
    settling.join(10)
    assert names(app) == ["laptop"]


def test_leaving_and_joining_end_them_before_they_answer(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    with_keys(app)
    answer = httpx.Response(200, json={"token": "mxn_made-up-b", "name": "build-box", "hub_name": "b"})
    monkeypatch.setattr(httpx, "post", lambda *_args, **_kwargs: answer)
    app.state.hub.join(B.url, "code")
    assert names(app) == ["laptop"] and app.state.hub.keys.noted() == joining_of(B)
    app.state.hub.keys.mint(PHONE, joining_of(B))
    app.state.hub.leave()
    assert names(app) == ["laptop"] and app.state.hub.keys.noted() == joining_of(None)


def test_a_key_that_cannot_be_replaced_stays_with_its_connection(
    app: FastAPI, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, _ = with_keys(app)

    def stopped(_name: str) -> Any:
        raise sqlite3.OperationalError("stopped here")

    with opened(client, key) as ws:
        with monkeypatch.context() as patch:
            patch.setattr(app.state.tokens, "create", stopped)
            with pytest.raises(sqlite3.OperationalError):
                app.state.hub.keys.mint(PHONE, joining_of(A))
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}
        app.state.hub.keys.mint(PHONE, joining_of(A))
        assert closed(ws) == 4401


def test_the_note_holds_no_token(app: FastAPI) -> None:
    with_keys(app)
    with app.state.tokens.repo.db.connect() as conn:
        (row,) = conn.execute("SELECT * FROM direct_keys").fetchall()
    assert A.token not in str(tuple(row)) and len(row["joining"]) == 64


@pytest.mark.parametrize("own", [True, False], ids=["own device", "none of its own"])
@pytest.mark.parametrize("latch", [True, False], ids=["latched", "never latched"])
def test_the_lock_answers_as_before_once_the_computer_is_removed(
    make_app: Callable[..., FastAPI], tmp_path: Path, own: bool, latch: bool
) -> None:
    """Joined, the command never waits. Removed, the lock counts again, by its file and the computer's own devices only:
    the keys that went never counted."""
    app = make_app()
    joined(app, A)
    app.state.hub.keys.settle()
    app.state.hub.keys.mint(PHONE, joining_of(A))
    path = tmp_path / "state" / LATCH_FILE
    if latch:
        path.write_text("closed\n")
    app = make_app()  # read at the start
    if own:
        app.state.tokens.create("laptop")
    assert command_client(app).post("/v1/pair/codes").status_code == 200
    joined(app, None)
    before = command_client(app).post("/v1/pair/codes").status_code  # as with the keys still there
    app.state.hub.keys.settle()
    after = command_client(app).post("/v1/pair/codes").status_code
    assert before == after == (200 if not latch else 202 if own else 409)
    assert path.exists() is latch
