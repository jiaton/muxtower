"""A device is revoked by its name, whatever the name holds: over the route, by the `muxtower` command, and on the
nodes. Made-up data only."""

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.cli import main as cli_main
from muxtower.cli.client import LocalDaemon
from muxtower.nodes.direct import DirectAccess, token_name
from muxtower.nodes.direct_keys import NO_HUB
from muxtower.nodes.protocol import PROTOCOL, Hello
from muxtower.nodes.store import Joined
from tests.command_client import daemon_of
from tests.test_direct import FakeLink
from tests.test_failed_tokens import served

NAMES = [
    "phone 2", "a/b", "/a", "a/", "/", "//", "a//b", "a/../b", "/v1/hub", "?x", "a?b=c", "#x", "%", "%2F", "a%2Fb",
    "", " ", " a", "a ", "a\nb", "a\n/b", "a\n", "\n", "a\r\nb", "a\u2028b", "\u202eab", "a\u200b/", "\u00e9/\u4e2d",
    "-x", "--", "'\"", "a/" * 30, "x" * 200,
]  # fmt: skip
DOTS = [".", ".."]  # no browser sends these as the last part of a path (it shortens it); the command does


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _path(name: str) -> str:
    return "/v1/devices/" + quote(name, safe="")  # as the app writes it (encodeURIComponent)


def _store(app: FastAPI, name: str) -> str:
    """A device as it lies in the table, whatever was checked when it was paired; its token."""
    token: str = app.state.tokens.create(name)[1]
    return token


def _names(app: FastAPI) -> list[str]:
    return [t.name for t in app.state.tokens.list()]


@contextmanager
def _asked(app: FastAPI) -> Iterator[httpx.Client]:
    """A client of the app on a real server, which reads a path once (the test client decodes it twice)."""
    with served(app) as port, httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
        yield client


@pytest.mark.parametrize("joined", [False, True])
def test_a_device_revokes_one_of_any_name(make_app: Callable[..., FastAPI], joined: bool) -> None:
    app = make_app()
    phone = _bearer(_store(app, "phone"))
    if joined:
        app.state.hub.store.save(Joined("https://hub.example", "build-box", "made-up"))
    with _asked(app) as client:
        for name in NAMES:
            gone = _bearer(_store(app, name))
            assert client.get("/v1/me", headers=gone).status_code == 200, name
            answer = client.delete(_path(name), headers=phone)
            assert answer.status_code == 204, (name, answer.text)
            assert _names(app) == ["phone"] and client.get("/v1/me", headers=gone).status_code == 401, name
            assert client.delete(_path(name), headers=phone).status_code == 404, name  # none of that name now
    with app.state.audit.db.connect() as conn:
        rows = conn.execute("SELECT detail FROM audit_log WHERE action = 'revoke-device' ORDER BY id").fetchall()
    assert [row[0] for row in rows] == NAMES


def test_the_commands_ask_revokes_one_of_any_name_once_allowed(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    app.state.pairing_latch.close()  # as once a device was paired
    phone = _bearer(_store(app, "phone"))
    command = LocalDaemon(app.state.settings)
    with daemon_of(app) as port, httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
        for name in NAMES:
            _store(app, name)
            asked = command.request("DELETE", _path(name))
            assert asked["action"] == "revoke_device", (name, asked)
            assert name in _names(app)
            allowed = client.post(f"/v1/confirmations/{asked['id']}/allow", headers=phone)
            assert allowed.json()["state"] == "allowed" and _names(app) == ["phone"], name


def test_the_command_revokes_one_of_any_name(
    make_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`muxtower pair --revoke=NAME`, over a real server: what the command writes is what the daemon reads."""
    app = make_app()  # no device was ever paired as it started: the command acts at once
    daemon = LocalDaemon(app.state.settings)
    monkeypatch.setattr(cli_main, "load_settings", lambda: app.state.settings)
    monkeypatch.setattr(cli_main, "LocalDaemon", lambda _settings: daemon)

    def run(*args: str) -> tuple[object, str]:
        with pytest.raises(SystemExit) as ended:
            cli_main.main(["pair", *args])
        said = capsys.readouterr()
        return ended.value.code, said.out + said.err

    with daemon_of(app):
        for name in [*NAMES, *DOTS]:
            _store(app, name)
            assert run(f"--revoke={name}") == (0, f"revoked {name!r}\n"), name
            assert _names(app) == [], name
            code, said = run(f"--revoke={name}")
            assert code == 1 and "no device named" in said, name
        _store(app, "-x")
        assert run("--revoke", "-x")[0] == 2  # read as an option: `--revoke=-x` is how it is given
        assert _names(app) == ["-x"]


@pytest.mark.parametrize("ui", [False, True])
def test_only_a_delete_takes_a_name(make_app: Callable[..., FastAPI], ui: bool) -> None:
    app = make_app(serve_ui=ui)
    client = TestClient(app)
    headers = _bearer(_store(app, "phone"))
    _store(app, "a/b")
    assert [d["name"] for d in client.get("/v1/devices", headers=headers).json()] == ["phone", "a/b"]
    for method in ("GET", "HEAD", "POST", "PUT", "PATCH", "OPTIONS"):
        for path in ("/v1/devices/a", "/v1/devices/a%2Fb"):
            answer = client.request(method, path, headers=headers)
            assert answer.status_code in (404, 405), (method, path, answer.status_code)
    assert client.delete("/v1/devices", headers=headers).status_code == 405
    assert client.delete("/v1/devicesx/a", headers=headers).status_code in (404, 405)
    assert client.delete("/v1/devices/a%2Fb").status_code == 401  # as any: a token first
    assert _names(app) == ["phone", "a/b"]


@pytest.mark.parametrize("away", [False, True])
def test_its_direct_token_on_a_node_goes_too(make_app: Callable[..., FastAPI], tmp_path: Path, away: bool) -> None:
    hub = make_app()
    node = make_app(state_dir=tmp_path / "node", config_dir=tmp_path / "node-config")
    phone = _bearer(_store(hub, "phone"))
    node.state.hub.keys.settle()

    def ask(method: str, params: dict[str, Any]) -> Any:
        if method == "mint_token":  # as over its hub's link (`nodes/session.py`)
            return node.state.hub.api.mint_token(params["name"], NO_HUB)
        return node.state.hub.api.handle(method, params)

    nodes = hub.state.nodes
    nodes.claim("box")

    class Link(FakeLink):
        async def call(self, method: str, params: dict[str, Any], timeout: float) -> Any:
            return ask(method, params)

    hub.state.direct = DirectAccess(nodes, lambda _node, method, params: ask(method, params))
    hello = Hello(protocol=PROTOCOL, name="box", version="9", url="https://box.example")
    with _asked(hub) as client:
        for name in NAMES:
            _store(hub, name)
            link = Link()
            asyncio.run(nodes.attach("box", link, hello))  # type: ignore[arg-type]
            assert len(hub.state.direct.tokens(name, lambda: True)) == 1 and _names(node) == [token_name(name)]
            if away:
                nodes.detach("box", link)  # type: ignore[arg-type]
            assert client.delete(_path(name), headers=phone).status_code == 204, name
            if away:
                assert _names(node) == [token_name(name)] and nodes.repo.revocations("box") == (token_name(name),)
                asyncio.run(nodes.attach("box", Link(), hello))  # type: ignore[arg-type]
            assert _names(node) == [] and nodes.repo.revocations("box") == (), name


REFUSED = {
    "": "a device name needs a visible character",
    " \t\n": "a device name needs a visible character",
    ".": 'a device name cannot be "." or ".."',
    " .. ": 'a device name cannot be "." or ".."',
    "a\nb": "a device name holds no control characters or line breaks",
    "a\tb": "a device name holds no control characters or line breaks",
    "a\x00b": "a device name holds no control characters or line breaks",
    "a\u2028b": "a device name holds no control characters or line breaks",
    "direct:phone": 'a device name cannot begin with "direct:"',
    " direct:": 'a device name cannot begin with "direct:"',
}


def test_a_name_no_device_may_have_is_refused_and_the_code_still_works(app: FastAPI, client: TestClient) -> None:
    phone = _bearer(_store(app, "phone"))
    code = client.post("/v1/pair/codes", headers=phone).json()["code"]
    for name, why in REFUSED.items():
        answer = client.post("/v1/pair/claim", json={"code": code, "device_name": name or " "})
        assert answer.status_code == 400 and answer.json() == {"detail": why}, name
        assert _names(app) == ["phone"], name
    kept = client.post("/v1/pair/claim", json={"code": code, "device_name": " my/phone "})  # the same code, a slash
    assert kept.status_code == 200 and kept.json()["device_name"] == "my/phone", kept.text


def test_a_pairing_request_takes_no_name_the_claim_refuses(app: FastAPI, client: TestClient) -> None:
    """Else it would be allowed, and refused only as the waiting device claims its codes."""
    phone = _bearer(_store(app, "phone"))
    for name in [".", "..", "direct:phone", "\u200bdirect:phone", " .\u200b"]:
        assert client.post("/v1/pair/requests", json={"device_name": name}).status_code == 422, name
    made = client.post("/v1/pair/requests", json={"device_name": "a/b"}).json()
    renamed = {"id": made["id"], "device_name": "direct:phone", "targets": []}
    assert client.post("/v1/pair/requests/allow", headers=phone, json=renamed).status_code == 422
    assert client.post("/v1/pair/requests/allow", headers=phone, json=renamed | {"device_name": "c/d"}).is_success
