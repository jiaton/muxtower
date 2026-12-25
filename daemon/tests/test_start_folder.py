"""A new session in a folder that is missing (`sessions/start_folder.py`): asked about first, created only when the
owner said so, only under home or the default folder, last before the agent starts."""

import asyncio
import json
import os
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.errors import Conflict, ConflictCode, Invalid
from muxtower.nodes.api import NodeApi
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import PROTOCOL, Hello, error_of, failure
from muxtower.nodes.source import NodeOutdated
from muxtower.sessions.models import CreateSession
from muxtower.sessions.start_folder import StartFolder
from tests.fakes import FakeTmux
from tests.test_teams import _tool


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    return folder


def _start(client: TestClient, auth: dict[str, str], cwd: str | None, **more: Any) -> httpx.Response:
    return client.post("/v1/sessions", json={"runtime": "claude", "cwd": cwd, **more}, headers=auth)


def _audited(app: FastAPI, action: str) -> list[str | None]:
    with app.state.audit.db.connect() as conn:
        return [r["detail"] for r in conn.execute("SELECT detail FROM audit_log WHERE action = ?", (action,))]


def test_a_missing_folder_is_asked_about_then_created_and_started_in(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, home: Path
) -> None:
    refused = _start(client, auth, "~/code/new/app")
    assert refused.status_code == 409
    assert refused.json() == {"detail": f"the folder {home}/code/new/app does not exist", "code": "directory_missing"}
    assert list(home.iterdir()) == [] and tmux.panes == {}
    assert _audited(app, "create_folder") == []

    started = _start(client, auth, "~/code/new/app", create_cwd=True)
    assert started.status_code == 201, started.json()
    assert started.json()["cwd"] == f"{home}/code/new/app" and (home / "code/new/app").is_dir()
    assert _audited(app, "create_folder") == ["cwd=~/code/new/app"]


def test_a_folder_that_is_there_needs_no_question(client: TestClient, auth: dict[str, str], home: Path) -> None:
    (home / "code").mkdir()
    (home / "code/kept.txt").write_text("kept")
    assert _start(client, auth, "~/code").status_code == 201
    assert _start(client, auth, "~/code", create_cwd=True).status_code == 201
    assert (home / "code/kept.txt").read_text() == "kept"


@pytest.mark.parametrize("create", [False, True])
def test_only_a_full_path_under_home_or_the_default_folder_can_be_created(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, create: bool
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (home / "away").symlink_to(outside)
    (home / "gone").symlink_to(home / "nowhere")
    (home / "notes").write_text("a file")
    monkeypatch.chdir(home)
    for asked in (
        "new",  # relative, though the daemon runs in home here
        "~nobody-by-this-name/new",
        str(outside / "new"),
        f"{home}-beside/new",  # home's name is only its beginning
        "~/../outside/new",
        "~/away/new",  # a link out of home
        "~/gone",
        "~/gone/new",  # a link to nothing
        "~/notes",
        "~/notes/new",
        "~/a\0b",
    ):
        with pytest.raises(Invalid, match="not a directory"):
            StartFolder(asked, "~", create=create)
    assert list(outside.iterdir()) == [] and not (home / "nowhere").exists() and not (home / "new").exists()

    allowed = [StartFolder(str(outside / "new"), str(outside), create=True)]  # the default folder's
    (home / "within").symlink_to(home)
    allowed.append(StartFolder("~/within/new", "~", create=True))  # a link that stays in home
    for folder in allowed:
        assert not os.path.exists(folder.path)
        folder.create()
        assert os.path.isdir(folder.path)


def test_a_missing_default_folder_is_asked_about_too(home: Path, tmp_path: Path) -> None:
    default = str(tmp_path / "work")
    with pytest.raises(Conflict) as refused:
        StartFolder(None, default)
    assert refused.value.response.code is ConflictCode.DIRECTORY_MISSING
    StartFolder(None, default, create=True).create()
    assert os.path.isdir(default)


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write anywhere")
def test_without_the_right_to_write_there_it_says_so_and_asks_nothing(home: Path) -> None:
    locked = home / "locked"
    locked.mkdir(mode=0o500)
    with pytest.raises(Invalid, match=f"may not create it in {locked}"):
        StartFolder("~/locked/new", "~")


def test_what_came_in_the_way_since_is_refused_as_it_is_created(home: Path, tmp_path: Path) -> None:
    folder = StartFolder("~/code/new", "~", create=True)
    (home / "code").symlink_to(tmp_path)
    with pytest.raises(Invalid):
        folder.create()
    assert not (tmp_path / "new").exists()


def test_a_folder_the_system_refuses_is_said(home: Path) -> None:
    with pytest.raises(Conflict, match="could not create the folder .*too long"):
        StartFolder("~/" + "a" * 300, "~", create=True).create()


def test_a_start_refused_for_another_reason_leaves_no_folder(
    make_app: Callable[..., FastAPI], home: Path, tmp_path: Path, tmux: FakeTmux
) -> None:
    account = tmp_path / "signed-out"
    account.mkdir()
    app = make_app(accounts=[{"id": "work", "runtime": "codex", "config_dir": account, "label": "work"}])
    _, token = app.state.tokens.create("phone")
    client, auth = TestClient(app), {"Authorization": f"Bearer {token}"}
    login = _start(client, auth, "~/new", create_cwd=True, runtime="codex", account_id="work")
    assert login.status_code == 409 and login.json()["code"] == "agent_login_missing"
    assert _start(client, auth, "~/new", create_cwd=True, permission_mode="no-such").status_code == 400
    assert _start(client, auth, "~/new", create_cwd=True, effort="no-such").status_code == 400
    assert list(home.iterdir()) == [] and tmux.panes == {}


def test_a_headless_start_asks_and_creates_the_same_way(app: FastAPI, home: Path) -> None:
    launcher, seen = app.state.launcher, []

    def start(cwd: str, *_: object, **__: object) -> SimpleNamespace:
        seen.append((cwd, os.path.isdir(cwd)))
        raise Conflict("it did not start")

    launcher.starters["codex"] = SimpleNamespace(runtime="codex", takes_images=False, start=start)
    request = CreateSession(runtime="codex", cwd="~/new", headless=True)
    with pytest.raises(Conflict) as refused:
        launcher.create(request)
    assert refused.value.response.code is ConflictCode.DIRECTORY_MISSING and seen == []
    with pytest.raises(Invalid):
        launcher.create(request.model_copy(update={"create_cwd": True, "effort": "no-such"}))
    assert not (home / "new").exists()
    with pytest.raises(Conflict, match="it did not start"):
        launcher.create(request.model_copy(update={"create_cwd": True}))
    assert seen == [(f"{home}/new", True)] and (home / "new").is_dir()  # never deleted again


def test_neither_the_command_nor_an_agent_can_have_one_created(
    app: FastAPI, client: TestClient, auth: dict[str, str], home: Path
) -> None:
    cli = {"Authorization": f"Bearer {app.state.tokens.extra[CLI_TOKEN_NAME]}"}
    refused = _start(client, cli, "~/new", create_cwd=True)
    assert refused.status_code == 409 and "no new folder" in refused.json()["detail"]
    device = auth["Authorization"].removeprefix("Bearer ")
    said = _tool(client, device, "start_session", runtime="claude", cwd="~/new")
    assert said.startswith("ERROR") and "does not exist" in said
    assert _tool(client, device, "start_session", runtime="claude", cwd="~/new", create_cwd=True).startswith("ERROR")
    assert list(home.iterdir()) == []


@pytest.mark.parametrize("knows", [True, False])
def test_a_node_creates_it_and_an_older_one_is_named(
    tmp_path: Path, home: Path, make_app: Callable[..., FastAPI], knows: bool
) -> None:
    hub_app = make_app(state_dir=tmp_path / "hub")
    node_app = make_app(state_dir=tmp_path / "node")
    state = node_app.state
    node_api = NodeApi(
        state.directory, state.launcher, state.archiver, state.placements, state.audit, state.monitor.processes
    )
    hub, asked = hub_app.state.nodes, []
    name, _ = hub.claim("build-box")

    async def run() -> None:
        async def send(frame: str) -> None:
            request = json.loads(frame)
            asked.append(request["params"]["request"])
            try:
                answer = {"result": await asyncio.to_thread(node_api.handle, request["method"], request["params"])}
            except Exception as exc:  # noqa: BLE001 - as the node's client answers
                answer = json.loads(failure(request["id"], exc))
            link.answered({"id": request["id"], **answer})

        async def hangup(_: int) -> None:
            pass

        link = NodeLink(name, send, hangup)
        runtimes = state.launcher.runtimes()
        hub.take(name, link, Hello(protocol=PROTOCOL, name=name, version="1", runtimes=runtimes, create_cwd=knows))
        create = hub_app.state.launcher.create
        request = CreateSession(runtime="claude-code", node=name, cwd="~/new")
        with pytest.raises(Conflict) as refused:
            await asyncio.to_thread(create, request)
        assert refused.value.response.code is ConflictCode.DIRECTORY_MISSING
        # An older node refuses a field it does not know.
        assert "create_cwd" not in asked[0] and "terminal_server" not in asked[0]
        said_yes = request.model_copy(update={"create_cwd": True})
        if knows:
            assert (await asyncio.to_thread(create, said_yes)).cwd == f"{home}/new"
            return
        with pytest.raises(NodeOutdated, match=f"Update the node {name}: .*creating a missing folder"):
            await asyncio.to_thread(create, said_yes)
        assert len(asked) == 1

    asyncio.run(run())
    assert (home / "new").is_dir() is knows
    assert _audited(node_app, "create_folder") == (["cwd=~/new"] if knows else [])


def test_a_hub_that_does_not_know_a_nodes_code_keeps_its_words() -> None:
    # What an older hub makes of `directory_missing`: a code it cannot read leaves the plain refusal.
    error = error_of(409, "the folder /home/dev/new does not exist", {"detail": "x", "code": "not_known_here"})
    assert isinstance(error, Conflict) and str(error) == "the folder /home/dev/new does not exist"
    assert error.response.code is None
