"""Run the CLI against the same synthetic MCP endpoint as a managed session. Never open a socket."""

import http.client
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.cli.main import main
from muxtower.errors import Conflict
from muxtower.hooks.ports import HOOK_TOKEN_ENV, MCP_TOKEN_ENV
from muxtower.infra.db import Database
from muxtower.playbook.service import PlaybookStore, PutPlaybook
from muxtower.playbook.tools import GET, WRITE
from muxtower.sessions.launch_marks import SESSION_ENV
from muxtower.sessions.models import CreateSession
from tests.command_client import command_client
from tests.fakes import FakeTmux, mcp_bearer

PROJECT = "projects/acme/web"
EDIT = {"scope": PROJECT, "text": "check\n", "base_version": 0, "mode": "add"}


class Hub:
    def __init__(self, app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
        self.state = app.state
        self.client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 1234))
        made = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path)))
        self.sid = made.id
        self.token = mcp_bearer(next(p for p in tmux.panes.values() if p.info.session_name == made.tmux_session))
        self.headers = {"Authorization": f"Bearer {self.token}"}
        self.store: PlaybookStore = app.state.playbook

    def call(self, name: str, args: dict[str, Any], error: str = "") -> Any:
        packet = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
        reply = self.client.post("/v1/mcp", headers=self.headers, json=packet).json()
        if error:
            assert ("error" in reply or reply["result"]["isError"]) and error in str(reply)
            return None
        assert not reply["result"]["isError"], reply
        return json.loads(reply["result"]["content"][0]["text"])


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Hub:
    return Hub(app, tmux, tmp_path)


def test_part_versions_history_and_revert(hub: Hub, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    hub.state.teams.set_project(hub.sid, "acme/web")
    events = []
    monkeypatch.setattr(hub.state.bus, "publish", lambda topic, payload: events.append(topic))
    assert hub.call(GET, {"scope": PROJECT})["version"] == 0
    wrote = hub.call(WRITE, EDIT | {"note": "first"})
    assert wrote["author"] == f"session {hub.sid}" and wrote["version"] == 1
    hub.call(WRITE, EDIT, "changed since")
    hub.call(WRITE, EDIT | {"base_version": 1, "text": ""})
    assert hub.store.projects() == []
    empty = hub.call(GET, {"scope": PROJECT})
    assert empty["text"] == "" and empty["version"] == 2
    hub.call(WRITE, EDIT, "changed since")
    assert events.count("playbook") == 2
    assert hub.state.audit.ever("mcp:write_playbook")
    reverted = hub.client.post(f"/v1/playbook/{PROJECT}/revert", headers=auth, json={"version": 1}).json()
    assert reverted["version"] == 3 and reverted["text"] == "check\n"
    hub.call(WRITE, EDIT | {"base_version": 2}, "changed since")
    assert [v.note for v in hub.store.versions(PROJECT)] == ["reverted to v1", None, "first"]


def test_scope_and_membership_checked_at_save(hub: Hub) -> None:
    hub.call(WRITE, EDIT, "registered project")
    hub.call(GET, {"scope": PROJECT}, "registered project")
    shared = hub.call(WRITE, EDIT | {"scope": "shared"})
    assert shared["author"] == f"session {hub.sid}"
    hub.call(WRITE, EDIT | {"scope": "shared", "mode": "replace"}, "Use add")
    hub.state.teams.set_project(hub.sid, "acme/web")
    hub.call(WRITE, EDIT | {"mode": "replace"})
    assert [p.scope for p in hub.store.effective("acme/web")] == [PROJECT]
    assert hub.call(GET, {"scope": "shared"}) == shared
    hub.state.teams.set_project(hub.sid, "acme/api", rename=True)
    hub.call(WRITE, EDIT, "registered project")
    assert hub.store.versions(PROJECT) == []
    assert hub.call(GET, {"scope": "projects/acme/api"})["version"] == 1
    hub.state.teams.set_project(hub.sid, "acme/other")
    hub.call(WRITE, EDIT | {"scope": "projects/acme/api", "base_version": 1}, "registered project")


def test_rename_while_edit_waits_for_transaction(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    """A session can move after authentication. Never recreate the old project from a stale membership."""
    hub.state.teams.set_project(hub.sid, "acme/web")
    db = hub.store.db
    transaction = db.transaction
    waiting, renamed = Event(), Event()

    def before_transaction() -> Any:
        if not waiting.is_set():
            waiting.set()
            assert renamed.wait(5)
        return transaction()

    monkeypatch.setattr(db, "transaction", before_transaction)
    with ThreadPoolExecutor(max_workers=1) as pool:
        edit = pool.submit(hub.call, WRITE, EDIT, "registered project")
        try:
            assert waiting.wait(5)
            hub.state.teams.set_project(hub.sid, "acme/api", rename=True)
        finally:
            renamed.set()
        edit.result(timeout=10)
    assert hub.store.versions(PROJECT) == []


def test_no_inferred_shared_or_version_or_author(hub: Hub) -> None:
    edit = EDIT | {"scope": "shared"}
    for key in ("base_version", "scope", "mode", "text"):
        hub.call(WRITE, {k: v for k, v in edit.items() if k != key}, "bad arguments")
    for base in (None, False, "0", "abcdef12", -1, 0.0):
        hub.call(WRITE, edit | {"base_version": base}, "bad arguments")
    for scope in ("", " shared", "projects/", "projects/ ", "projects/../shared", "projects//x", "project"):
        hub.call(WRITE, edit | {"scope": scope}, "bad arguments")
    for field in ("actor", "author", "session_id", "project", "owner"):
        hub.call(WRITE, edit | {field: "someone"}, "bad arguments")
    assert hub.store.versions("shared") == []


def test_cli_and_managed_credentials(
    hub: Hub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Connection:
        def __init__(self, host: str, port: int, timeout: float) -> None:
            assert host == "127.0.0.1"
            self.client = hub.client

        def request(self, method: str, path: str, body: bytes, headers: dict[str, str]) -> None:
            self.response = self.client.request(method, path, content=body, headers=headers)
            self.status = self.response.status_code

        def getresponse(self) -> Any:
            return self

        def read(self) -> bytes:
            return self.response.content

        def close(self) -> None:
            pass

    def by_socket(state_dir: Path, timeout: float) -> Connection:
        made = Connection("127.0.0.1", 0, timeout)
        made.client = command_client(hub.client.app)
        return made

    for key in (SESSION_ENV, HOOK_TOKEN_ENV, MCP_TOKEN_ENV):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("muxtower.command.link.by_socket", by_socket)
    monkeypatch.setattr("muxtower.cli.main.load_settings", lambda: hub.state.settings)
    monkeypatch.setattr(http.client, "HTTPConnection", Connection)

    def cli(*args: str, error: str = "") -> Any:
        with pytest.raises(SystemExit) as exited:
            main(["playbook", *args])
        out, err = capsys.readouterr()
        if error:
            assert exited.value.code and error in err and not out
            return None
        assert exited.value.code == 0, err
        return json.loads(out)

    path = tmp_path / "rules.md"
    path.write_bytes("Check ✓\r\n".encode())
    flags = ["--mode", "add", "--file", str(path), "--base-version", "0"]
    assert cli("get", PROJECT)["version"] == 0
    put = cli("put", PROJECT, *flags)
    assert put["author"] == CLI_TOKEN_NAME and put["text"] == "Check ✓\r\n"
    cli("put", PROJECT, *flags, error="changed since")
    cli("put", PROJECT, *flags[:-2], error="--base-version")
    monkeypatch.setenv(SESSION_ENV, hub.sid)
    cli("put", "shared", *flags, error="session credential")
    monkeypatch.setenv(MCP_TOKEN_ENV, hub.token + "invalid")
    cli("put", "shared", *flags, error="401")
    monkeypatch.setenv(MCP_TOKEN_ENV, hub.token)
    cli("put", PROJECT, *flags, error="registered project")
    assert cli("put", "shared", *flags)["author"] == f"session {hub.sid}"
    assert cli("get", "shared")["version"] == 1
    monkeypatch.delenv(SESSION_ENV)
    monkeypatch.delenv(MCP_TOKEN_ENV)
    assert cli("put", "shared", *flags[:-1], "1")["author"] == CLI_TOKEN_NAME
    hub.state.mcp.local_tools.pop(WRITE)
    cli("put", "shared", *flags[:-1], "2", error="unavailable")
    assert cli("get", "shared")["version"] == 2


def test_two_stores_serialize_creation_and_updates(hub: Hub) -> None:
    other = PlaybookStore(Database(hub.store.db.path))
    barrier = Barrier(2, timeout=5)

    def save(store: PlaybookStore, version: int) -> str:
        barrier.wait()
        try:
            store.put("shared", PutPlaybook(text="edit", base_version=version), "editor")
        except Conflict:
            return "conflict"
        return "saved"

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            for version in (0, 1):
                jobs = [pool.submit(save, store, version) for store in (hub.store, other)]
                assert sorted(job.result(timeout=10) for job in jobs) == ["conflict", "saved"]
        assert [v.version for v in other.versions("shared")] == [2, 1]
    finally:
        other.db.close()


def test_failed_history_write_rolls_back(hub: Hub) -> None:
    with hub.store.db.connect() as conn:
        conn.execute("CREATE TRIGGER refuse BEFORE INSERT ON playbook_versions BEGIN SELECT RAISE(ABORT, 'stop'); END")
    with pytest.raises(sqlite3.IntegrityError):
        hub.call(WRITE, EDIT | {"scope": "shared"})
    assert hub.store.part("shared").version == 0
    assert hub.store.versions("shared") == []
