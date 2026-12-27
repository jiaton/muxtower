"""Where the `muxtower` command acts at once: on a computer that joined a hub and that no computer has joined; and,
to pair, for an hour after a start that found the word `open` in the lock's file. What the owner is told of it.
Made-up data only."""

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.auth.latch import LATCH_FILE
from muxtower.nodes.direct import token_name
from muxtower.nodes.store import Joined
from tests.command_client import command_client
from tests.test_cli_confirm import _claim, _inbox, _paired

HUB = Joined("https://hub.example", "build-box-2", "made-up")
JOIN = {"url": "https://other.example", "code": "ABCD-EFGH"}
Make = Callable[..., FastAPI]


def _asked(app: FastAPI) -> dict[str, int]:
    """What each of the four commands is answered. Leaving comes last: it ends what is looked at."""
    command = command_client(app)
    return {
        "pair": command.post("/v1/pair/codes").status_code,
        "revoke": command.delete("/v1/devices/tablet").status_code,
        "join": command.post("/v1/hub", json=JOIN).status_code,
        "leave": command.delete("/v1/hub").status_code,
    }


WAIT = {"pair": 202, "revoke": 202, "join": 202, "leave": 202}
AT_ONCE = {"pair": 200, "revoke": 204, "join": 200, "leave": 204}


@pytest.fixture
def locked(make_app: Make, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """Two devices of its own were paired here, so the lock is closed. A hub that is joined is not really asked."""
    app = make_app()
    client = TestClient(app)
    _paired(app, client)
    _paired(app, client, "tablet")
    _no_network(app, monkeypatch)
    return app


def _no_network(app: FastAPI, monkeypatch: pytest.MonkeyPatch, status: int = 200) -> None:
    import httpx

    body = {"token": "made-up-2", "name": "build-box", "hub_name": "other"}
    monkeypatch.setattr("muxtower.nodes.client.httpx.post", lambda *a, **kw: httpx.Response(status, json=body))


# --- the rule ----------------------------------------------------------------------------------------------------


def test_in_no_hub_all_four_wait(locked: FastAPI) -> None:
    assert _asked(locked) == WAIT


def test_joined_to_a_hub_all_four_act_at_once(locked: FastAPI) -> None:
    locked.state.hub.store.save(HUB)
    assert _asked(locked) == AT_ONCE


def test_a_computer_that_others_joined_waits_though_it_joined_a_hub_itself(locked: FastAPI) -> None:
    locked.state.hub.store.save(HUB)
    locked.state.nodes.claim("laptop")
    assert _asked(locked) == WAIT


def test_after_leaving_the_lock_applies_from_the_next_command(locked: FastAPI) -> None:
    locked.state.hub.store.save(HUB)
    command = command_client(locked)
    assert command.delete("/v1/hub").status_code == 204
    assert command.post("/v1/pair/codes").status_code == 202


def test_removed_on_the_hub_the_lock_applies_once_the_hub_is_forgotten(locked: FastAPI) -> None:
    store = locked.state.hub.store
    store.save(HUB)
    assert command_client(locked).post("/v1/pair/codes").status_code == 200
    assert store.clear_if(HUB)  # as its link does, told that the hub no longer knows it
    assert command_client(locked).post("/v1/pair/codes").status_code == 202


def test_a_link_file_that_cannot_be_read_now_counts_as_no_hub(locked: FastAPI) -> None:
    store = locked.state.hub.store
    store.save(HUB)
    store.path.write_text("{")
    assert store.load() == HUB  # what was last read goes on elsewhere
    assert _asked(locked)["pair"] == 202


def test_a_start_with_the_lock_closed_finds_a_joined_computer_free(locked: FastAPI, make_app: Make) -> None:
    locked.state.hub.store.save(HUB)
    again = make_app()
    assert again.state.pairing_latch.closed
    assert command_client(again).post("/v1/pair/codes").status_code == 200
    assert again.state.pairing_latch.path.exists()


# --- keys of the hub's devices --------------------------------------------------------------------------------------


def test_keys_of_the_hubs_devices_do_not_close_the_lock_at_a_start(make_app: Make, tmp_path: Path) -> None:
    make_app().state.tokens.create(token_name("phone"))
    again = make_app()
    assert not (tmp_path / "state" / LATCH_FILE).exists()
    assert command_client(again).post("/v1/pair/codes").status_code == 200


def test_with_only_such_keys_behind_a_closed_lock_the_answer_comes_at_once(make_app: Make) -> None:
    app = make_app()
    app.state.tokens.create(token_name("phone"))
    app.state.pairing_latch.close()
    refused = command_client(app).post("/v1/pair/codes")
    assert refused.status_code == 409 and "echo open >" in refused.json()["detail"], refused.text


# --- what the owner is told -----------------------------------------------------------------------------------------


@pytest.fixture
def told(locked: FastAPI, monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    """What this computer's own devices are told, and what the hub is asked to add to its Todo."""
    said: dict[str, list[str]] = {"here": [], "hub": []}
    monkeypatch.setattr(locked.state.push, "notify_inbox", lambda t, body, i: said["here"].append(f"{t} | {body}"))
    monkeypatch.setattr(locked.state.command_notices, "hub", said["hub"].append)
    locked.state.hub.store.save(HUB)
    return said


@pytest.mark.parametrize(
    ("ask", "what", "here"),
    [
        (lambda c: c.post("/v1/pair/codes"), "make a pairing code", False),
        (lambda c: c.delete("/v1/devices/tablet"), "revoke a device", True),
        (lambda c: c.post("/v1/hub", json=JOIN), "join a hub", True),
        (lambda c: c.delete("/v1/hub"), "leave its hub", True),
    ],
)
def test_the_hub_and_this_computers_devices_are_told(
    locked: FastAPI, told: dict[str, list[str]], ask: Callable[[TestClient], Any], what: str, here: bool
) -> None:
    assert ask(command_client(locked)).status_code in (200, 204)
    [hub] = told["hub"]
    assert f"on build-box-2 asked to {what}" in hub and "security.md#remove-an-unknown-device" in hub
    assert len(told["here"]) == here and all(what in text and "build-box-2" in text for text in told["here"])
    said = " ".join([hub, *told["here"]])
    assert not [secret for secret in ("tablet", "other.example", "hub.example", "ABCD") if secret in said]


def test_a_join_with_a_wrong_code_tells_nobody(
    locked: FastAPI, told: dict[str, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_network(locked, monkeypatch, status=401)
    assert command_client(locked).post("/v1/hub", json=JOIN).status_code >= 400
    assert told == {"here": [], "hub": []} and locked.state.hub.store.load() == HUB


def test_the_hub_before_is_told_before_the_new_one_is_stored(
    locked: FastAPI, told: dict[str, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    joined: list[Any] = []
    monkeypatch.setattr(locked.state.command_notices, "hub", lambda text: joined.append(locked.state.hub.store.load()))
    assert command_client(locked).post("/v1/hub", json=JOIN).status_code == 200
    assert joined == [HUB] and locked.state.hub.store.load().url == "https://other.example"


def test_what_a_device_allowed_or_asked_itself_is_not_told(
    locked: FastAPI, told: dict[str, list[str]], make_app: Make
) -> None:
    locked.state.tokens.revoke("tablet")
    phone = _paired(locked, TestClient(locked), "laptop")
    assert TestClient(locked).post("/v1/pair/codes", headers=phone).status_code == 200
    assert TestClient(locked).delete("/v1/hub", headers=phone).status_code == 204
    assert told == {"here": [], "hub": []}


def test_nobody_answering_holds_the_command_for_two_seconds_at_most(
    locked: FastAPI, told: dict[str, list[str]], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    ends = threading.Event()
    monkeypatch.setattr(locked.state.command_notices, "hub", lambda text: ends.wait(20))
    monkeypatch.setattr(locked.state.push, "notify_inbox", lambda *a: ends.wait(20))
    started = time.monotonic()
    assert command_client(locked).delete("/v1/devices/tablet").status_code == 204
    assert 1.4 < time.monotonic() - started < 4  # both at once, not one after the other
    ends.set()


def test_a_hub_that_cannot_be_told_is_one_line_in_the_log(locked: FastAPI, caplog: pytest.LogCaptureFixture) -> None:
    locked.state.hub.store.save(HUB)  # there is no link
    caplog.set_level(logging.WARNING, logger="muxtower")
    assert command_client(locked).delete("/v1/devices/tablet").status_code == 204
    assert len([r for r in caplog.records if "could not tell" in r.getMessage()]) == 1


def _used(app: FastAPI) -> list[str]:
    return [t for t in _inbox(app) if "pairing code" in t and "was used" in t]


def test_every_use_of_a_code_the_command_made_is_told(make_app: Make) -> None:
    app = make_app()
    client, command = TestClient(app), command_client(app)
    assert _claim(client, command.post("/v1/pair/codes").json()["code"], "phone").status_code == 200
    [told] = _used(app)
    assert "phone" not in told and "test-machine" not in told.replace(app.state.daemon_name, "")
    assert app.state.daemon_name in told and "security.md#remove-an-unknown-device" in told
    phone = _paired(app, client, "tablet")  # another maker's code: not told
    assert len(_used(app)) == 1
    asked = command.post("/v1/pair/codes").json()
    client.post(f"/v1/confirmations/{asked['id']}/allow", headers=phone)
    joined = client.post("/v1/nodes/claim", json={"code": asked["code"], "name": "laptop"})  # a computer; tapped
    assert joined.status_code == 200 and len(_used(app)) == 2
    with app.state.audit.db.connect() as conn:
        rows = conn.execute("SELECT actor, detail FROM audit_log WHERE action = 'node-joined'").fetchall()
    assert [tuple(r) for r in rows] == [("laptop", "via CLI")]


def test_a_use_is_told_before_the_new_key_exists(make_app: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    app = make_app()
    devices: list[int] = []
    monkeypatch.setattr(app.state.push, "notify_inbox", lambda *a: devices.append(len(app.state.tokens.list())))
    code = command_client(app).post("/v1/pair/codes").json()["code"]
    assert _claim(TestClient(app), code, "phone").status_code == 200
    assert devices == [0]


# --- `open` in the lock's file --------------------------------------------------------------------------------------


@pytest.fixture
def opened(locked: FastAPI, make_app: Make) -> FastAPI:
    locked.state.pairing_latch.path.write_text(" open\n")
    return make_app()


def test_open_lets_the_command_pair_with_a_device_still_paired_and_nothing_else(opened: FastAPI) -> None:
    assert _asked(opened) == WAIT | {"pair": 200}


def test_open_is_used_up_by_the_start_that_read_it(
    locked: FastAPI, make_app: Make, caplog: pytest.LogCaptureFixture
) -> None:
    path = locked.state.pairing_latch.path
    path.write_text("open\n")
    caplog.set_level(logging.WARNING, logger="muxtower")
    make_app()
    assert "for an hour" in caplog.text
    assert "A device was paired here" in path.read_text() and path.stat().st_mode & 0o777 == 0o600
    assert command_client(make_app()).post("/v1/pair/codes").status_code == 202


def test_open_ends_after_an_hour(opened: FastAPI) -> None:
    latch = opened.state.pairing_latch
    now = latch.clock()
    latch.clock = lambda: now + 3590
    assert command_client(opened).post("/v1/pair/codes").status_code == 200
    latch.clock = lambda: now + 3601
    assert command_client(opened).post("/v1/pair/codes").status_code == 202


@pytest.mark.parametrize(
    ("path", "named"), [("/v1/pair/claim", {"device_name": "new"}), ("/v1/nodes/claim", {"name": "new"})]
)
def test_open_ends_with_the_first_use_of_a_code_and_so_do_the_others(
    opened: FastAPI, path: str, named: dict[str, str]
) -> None:
    client, command = TestClient(opened), command_client(opened)
    first, second = (command.post("/v1/pair/codes").json()["code"] for _ in range(2))
    device = opened.state.pairing.create_code("phone").code
    assert client.post(path, json={"code": first, **named}).status_code == 200
    assert client.post(path, json={"code": second, **named}).status_code == 401
    assert command.post("/v1/pair/codes").status_code == 202
    assert _claim(client, device, "other").status_code == 200  # a device's own code goes on


@pytest.mark.parametrize("word", ["opened", "open now", "OPEN", "", "\udcff"])
def test_anything_but_the_word_is_closed(locked: FastAPI, make_app: Make, word: str) -> None:
    locked.state.pairing_latch.path.write_bytes(word.encode(errors="surrogateescape"))
    assert command_client(make_app()).post("/v1/pair/codes").status_code == 202


@pytest.mark.parametrize("refused", ["read_text", "write_text"])
def test_a_file_that_cannot_be_read_or_written_back_is_closed(
    locked: FastAPI, make_app: Make, monkeypatch: pytest.MonkeyPatch, refused: str
) -> None:
    path = locked.state.pairing_latch.path
    path.write_text("open\n")
    real = getattr(Path, refused)

    def refuse(self: Path, *args: Any, **kw: Any) -> Any:
        if self == path:
            raise PermissionError(13, "Permission denied", str(path))
        return real(self, *args, **kw)

    monkeypatch.setattr(Path, refused, refuse)
    assert command_client(make_app()).post("/v1/pair/codes").status_code == 202
