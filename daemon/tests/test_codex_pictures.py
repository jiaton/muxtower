"""Pictures for a Codex thread: no app-server input of ours carries one, so a message with one is refused whole,
before anything is sent, and the session says it takes none."""

import base64
import dataclasses
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from muxtower.app import create_app
from muxtower.attachments.models import FILENAME_HEADER
from muxtower.config import load_settings
from muxtower.errors import Conflict
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.merged import merged
from muxtower.sessions.monitor import Monitor
from muxtower.sources.codex.shared import SharedCodexSource
from muxtower.terminal import service as terminal_service
from muxtower.terminal.models import ImageInput
from tests import screens
from tests.fakes import FakePane, FakeTmux
from tests.test_codex_shared import TUI, FakeShared
from tests.test_codex_source import THREAD, FakeAppServer
from tests.test_codex_source import _client as headless_client
from tests.test_linking import FakeProcesses

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
IMAGE = {"media_type": "image/png", "data": base64.b64encode(PNG).decode()}
REFUSED = "this session can't take pictures yet: nothing was sent"
TEXT_ONLY = "this session takes no pictures or files yet, only text"


class Pane:
    """A tmux pane beside a shared app-server; `thread`: the thread its Codex is, if any."""

    def __init__(self, tmp_path: Path, command: str = "codex", thread: str | None = None, screen: str = "") -> None:
        tmux = FakeTmux()
        self.pane: FakePane = tmux.add_pane("default", "work", command)
        self.pane.info = dataclasses.replace(self.pane.info, pid=4242)
        if screen:
            self.pane.screen = screen
        self.server = FakeShared()
        settings = load_settings(
            config_file=tmp_path / "none.toml", env={},
            overrides={"state_dir": tmp_path / "s", "config_dir": tmp_path / "c", "serve_ui": False},
        )  # fmt: skip
        self.source = SharedCodexSource(self.server)
        app = create_app(settings, tmux=tmux, run_loops=False, sources=[self.source])
        _, token = app.state.tokens.create("phone")
        self.client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
        self.source._connect()
        self.source.refresh()
        Monitor(app.state.sessions, FakeProcesses({4242: thread} if thread else {})).tick()
        self.server.calls.clear()

    def view(self) -> dict[str, Any]:
        found: dict[str, Any] = next(s for s in self.client.get("/v1/sessions").json() if s["source"] == "adopted")
        return found

    def send(self, **body: Any) -> Any:
        return self.client.post(f"/v1/sessions/{self.view()['id']}/input", json={"enter": True, **body})


@pytest.mark.parametrize("text", ["what is this?", ""])
def test_a_picture_for_a_pane_joined_to_its_thread_is_refused_with_nothing_sent(tmp_path: Path, text: str) -> None:
    joined = Pane(tmp_path, thread=TUI)
    view = joined.view()
    assert view["remote_id"] == TUI
    res = joined.send(text=text, images=[IMAGE])
    assert (res.status_code, res.json()["detail"]) == (409, REFUSED)
    assert joined.server.calls == [] and joined.pane.sent == []
    assert view["capabilities"]["images"] is False  # so the app offers none

    assert joined.send(text="go on").status_code == 204  # words alone go as ever
    assert joined.server.calls == [("turn/start", {"threadId": TUI, "input": [{"type": "text", "text": "go on"}]})]


def test_a_picture_is_refused_at_once_not_held_behind_a_dialog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    joined = Pane(tmp_path, thread=TUI, screen=screens.CODEX_COMMAND)
    monkeypatch.setattr(Runtime, "holds_input", lambda self, rule: True)
    res = joined.send(text="what is this?", images=[IMAGE])
    assert (res.status_code, res.json()["detail"]) == (409, REFUSED)
    assert joined.view()["held_inputs"] == [] and joined.server.calls == [] and joined.pane.sent == []


@pytest.mark.parametrize("command", ["codex", "claude"])
def test_a_pane_that_is_no_thread_takes_pictures_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    monkeypatch.setattr(terminal_service, "PASTE_SECONDS", 0)
    alone = Pane(tmp_path, command)
    assert alone.view()["remote_id"] is None and alone.view()["capabilities"]["images"] is True
    assert alone.send(text="what is this?", images=[IMAGE]).status_code == 204
    assert [kind for kind, _ in alone.pane.sent] == ["paste", "text", "key"] and alone.server.calls == []


def test_a_merged_pane_takes_pictures_as_what_its_messages_go_to_does(tmp_path: Path) -> None:
    joined = Pane(tmp_path, thread=TUI)
    remote = joined.source.get(TUI)
    local = joined.client.app.state.sessions.list()[0]  # type: ignore[attr-defined]
    assert local.capabilities.images and local.capabilities.linked_thread and not remote.capabilities.images

    def images(linked_thread: bool, remote_takes: bool) -> bool:
        pane = local.capabilities.model_copy(update={"linked_thread": linked_thread})
        there = remote.capabilities.model_copy(update={"images": remote_takes})
        return merged(
            local.model_copy(update={"capabilities": pane}), remote.model_copy(update={"capabilities": there})
        ).capabilities.images

    assert not images(linked_thread=True, remote_takes=False)
    assert images(linked_thread=True, remote_takes=True)  # the day its source takes them, the pane does
    assert images(linked_thread=False, remote_takes=False)  # typed into the pane (Remote Control): the pane's own


def test_a_headless_or_unpaned_thread_takes_no_pictures_either(tmp_path: Path) -> None:
    server = FakeAppServer()
    client, source, auth = headless_client(tmp_path / "headless", server)
    body = {"runtime": "codex", "cwd": str(tmp_path), "headless": True}
    assert client.post("/v1/sessions", headers=auth, json=body).status_code == 201
    shared = Pane(tmp_path / "shared")
    server.calls.clear()
    for http, headers, thread in ((client, auth, THREAD), (shared.client, {}, TUI)):
        assert http.get(f"/v1/sessions/{thread}", headers=headers).json()["capabilities"]["images"] is False
        sent = {"text": "", "enter": True, "images": [IMAGE]}
        res = http.post(f"/v1/sessions/{thread}/input", headers=headers, json=sent)
        assert (res.status_code, res.json()["detail"]) == (409, REFUSED)
    # The source itself never drops one, whoever calls it (a pane that joined its thread a moment ago)
    with pytest.raises(Conflict):
        source.send_text(THREAD, "what is this?", [ImageInput.model_validate(IMAGE)])
    assert server.calls == [] and shared.server.calls == []


def test_a_file_for_a_thread_with_no_pane_is_refused_as_neither_taken(tmp_path: Path) -> None:
    server = FakeAppServer()
    client, _, auth = headless_client(tmp_path / "headless", server)
    body = {"runtime": "codex", "cwd": str(tmp_path), "headless": True}
    assert client.post("/v1/sessions", headers=auth, json=body).status_code == 201
    shared = Pane(tmp_path / "shared")
    server.calls.clear()
    for http, headers, thread in ((client, auth, THREAD), (shared.client, {}, TUI)):
        named = {**headers, FILENAME_HEADER: "shot.png", "Content-Type": "image/png"}  # a picture, sent as a file
        uploaded = http.post(f"/v1/sessions/{thread}/attachments", content=PNG, headers=named)
        sent = {"text": "read it", "enter": True, "attachments": ["0123abcd"]}
        messaged = http.post(f"/v1/sessions/{thread}/input", headers=headers, json=sent)
        for res in (uploaded, messaged):
            assert (res.status_code, res.json()["detail"]) == (409, TEXT_ONLY)
    assert server.calls == [] and shared.server.calls == []
