"""A device's push subscriptions end with its pairing: in the same transaction, whichever way it ends, and none is saved
for one that is gone. Made-up names only."""

import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.auth.ports import DeviceToken
from muxtower.nodes.direct_keys import joining_of
from tests import screens
from tests.fakes import FakeTmux
from tests.test_connection_ends import bearer
from tests.test_direct_keys import PHONE, A, joined
from tests.test_push import SUB, FakeSender

SHARED = "a-made-up-shared-token"
MakeApp = Callable[..., FastAPI]


def save(app: FastAPI, token: str, at: str) -> int:
    body = {**SUB, "endpoint": f"https://push.example/{at}"}
    return int(TestClient(app).post("/v1/push/subscriptions", json=body, headers=bearer(token)).status_code)


def kept(app: FastAPI) -> dict[str, str | None]:
    return {s.endpoint.rsplit("/", 1)[1]: s.device for s in app.state.push.repo.list()}


def pair(app: FastAPI, name: str) -> str:
    return str(app.state.tokens.create(name)[1])


def revoke(app: FastAPI, name: str, by: str) -> int:
    return int(TestClient(app).delete(f"/v1/devices/{name}", headers=bearer(by)).status_code)


def test_they_go_with_the_device_and_nobody_elses_do(app: FastAPI) -> None:
    phone, tablet = pair(app, "phone"), pair(app, "tablet")
    for token, at in ((phone, "phone"), (tablet, "tablet-1"), (tablet, "tablet-2")):
        assert save(app, token, at) == 200
    assert revoke(app, "tablet", phone) == 204
    assert kept(app) == {"phone": "phone"}
    assert revoke(app, "phone", phone) == 204  # itself
    assert kept(app) == {}


@pytest.mark.parametrize("step", ["device_tokens", "push_subscriptions"])
def test_stopped_on_the_way_both_are_still_there(app: FastAPI, step: str) -> None:
    assert save(app, pair(app, "phone"), "phone") == 200
    db = app.state.push.repo.db
    with db.connect() as conn:
        conn.execute(f"CREATE TRIGGER stop BEFORE DELETE ON {step} BEGIN SELECT RAISE(ABORT, 'stopped here'); END")
    with pytest.raises(sqlite3.DatabaseError, match="stopped here"):
        app.state.tokens.revoke("phone")
    assert app.state.tokens.exists("phone") and kept(app) == {"phone": "phone"}
    with db.connect() as conn:
        conn.execute("DROP TRIGGER stop")
    assert app.state.tokens.revoke("phone")
    assert not app.state.tokens.exists("phone") and kept(app) == {}


@pytest.mark.parametrize("anew", [False, True], ids=["gone", "its name paired anew"])
def test_none_is_saved_for_a_device_gone_since_the_request_was_let_in(app: FastAPI, anew: bool) -> None:
    token, tokens = pair(app, "phone"), app.state.tokens
    verify = tokens.verify

    def gone_then(presented: str, *, guessable: bool) -> DeviceToken | None:
        found: DeviceToken | None = verify(presented, guessable=guessable)
        tokens.verify = verify
        tokens.revoke("phone")
        if anew:
            tokens.create("phone")
        return found

    tokens.verify = gone_then
    answer = TestClient(app).post("/v1/push/subscriptions", json=SUB, headers=bearer(token))
    assert answer.status_code == 401 and answer.headers["X-Muxtower-Auth"]
    assert kept(app) == {}


def test_a_device_that_ends_while_one_is_saved_takes_it_along(app: FastAPI) -> None:
    token, tokens = pair(app, "phone"), app.state.tokens
    still = tokens.still
    ending = threading.Thread(target=tokens.revoke, args=("phone",))

    def asked(device: DeviceToken) -> bool:
        there = bool(still(device))
        ending.start()
        ending.join(0.3)  # waits for the saving
        return there

    tokens.still = asked
    assert save(app, token, "phone") == 200
    ending.join(10)
    assert not ending.is_alive() and not tokens.exists("phone")
    assert kept(app) == {}


def test_a_name_paired_anew_gets_its_own_pushes_alone(app: FastAPI, tmux: FakeTmux) -> None:
    sender = app.state.push.sender = FakeSender()
    assert save(app, pair(app, "tablet"), "before") == 200
    assert app.state.tokens.revoke("tablet")
    assert save(app, pair(app, "tablet"), "now") == 200
    tmux.add_pane("default", "work", "claude").screen = screens.QUESTION
    assert app.state.push.notify(app.state.monitor.tick().attention[0]) == 1
    assert [endpoint for endpoint, _ in sender.sent] == ["https://push.example/now"]


def test_paired_again_the_browser_keeps_its_push(app: FastAPI) -> None:
    before, now = pair(app, "phone"), pair(app, "phone-2")
    assert save(app, before, "browser") == 200
    assert save(app, now, "browser") == 200  # first this
    assert revoke(app, "phone", before) == 204  # then the one before, with its own token
    assert kept(app) == {"browser": "phone-2"}


def test_the_shared_tokens_stay(make_app: MakeApp) -> None:
    app = make_app(pairing={"shared_token": SHARED})
    tablet = pair(app, "tablet")
    assert (save(app, SHARED, "shared"), save(app, tablet, "tablet")) == (200, 200)
    assert revoke(app, "tablet", SHARED) == 204
    assert kept(app) == {"shared": "shared"}
    assert kept(make_app(pairing={"shared_token": SHARED})) == {"shared": "shared"}


def test_a_hubs_key_made_anew_takes_nothing_else_along(app: FastAPI) -> None:
    assert save(app, pair(app, "phone"), "phone") == 200
    joined(app, A)
    app.state.hub.keys.settle()
    assert save(app, app.state.hub.keys.mint(PHONE, joining_of(A)), "direct") == 200
    app.state.hub.keys.mint(PHONE, joining_of(A))
    assert kept(app) == {"phone": "phone"}


def test_a_start_drops_those_of_nobody_once_and_keeps_every_paired_ones(make_app: MakeApp, tmp_path: Path) -> None:
    app = make_app(pairing={"shared_token": SHARED})
    for token, at in ((pair(app, "phone"), "phone"), (SHARED, "shared"), (pair(app, "tablet"), "tablet")):
        assert save(app, token, at) == 200
    with app.state.push.repo.db.connect() as conn:  # one of a device that is not there, one of none
        conn.execute("DELETE FROM device_tokens WHERE name = 'tablet'")
        conn.execute("CREATE TEMP TABLE one AS SELECT * FROM push_subscriptions WHERE device = 'phone'")
        conn.execute("UPDATE one SET id = 'nobody', endpoint = 'https://push.example/nobody', device = NULL")
        conn.execute("INSERT INTO push_subscriptions SELECT * FROM one")
    assert kept(app) == {"phone": "phone", "shared": "shared", "tablet": "tablet", "nobody": None}
    app = make_app(pairing={"shared_token": SHARED})
    assert kept(app) == {"phone": "phone", "shared": "shared"}
    with app.state.push.repo.db.connect() as conn:
        conn.execute(
            "CREATE TRIGGER none_left BEFORE DELETE ON push_subscriptions BEGIN SELECT RAISE(ABORT, 'one'); END"
        )
    assert kept(make_app(pairing={"shared_token": SHARED})) == {"phone": "phone", "shared": "shared"}
