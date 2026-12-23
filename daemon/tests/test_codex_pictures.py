"""Pictures for a Codex thread: saved on this machine, then named to the app-server by their paths, ahead of the
words. A source that takes none refuses a message with one whole, before anything is sent, and says it takes none."""

import base64
import dataclasses
import stat
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from muxtower import builders
from muxtower.app import create_app
from muxtower.attachments.models import FILENAME_HEADER
from muxtower.config import load_settings
from muxtower.errors import Unavailable
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.merged import merged
from muxtower.sessions.models import Session
from muxtower.sessions.monitor import Monitor
from muxtower.sources.codex.ports import Message
from muxtower.sources.codex.shared import SharedCodexSource
from muxtower.terminal import service as terminal_service
from muxtower.terminal.images import ImageDrop
from muxtower.terminal.models import ImageInput
from tests import screens
from tests.fakes import FakePane, FakeTmux
from tests.test_codex_shared import TUI, FakeShared
from tests.test_codex_source import THREAD, FakeAppServer
from tests.test_codex_source import _client as headless_client
from tests.test_linking import FakeProcesses

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
PNG2 = PNG + b"\1"
IMAGE, OTHER = ({"media_type": "image/png", "data": base64.b64encode(p).decode()} for p in (PNG, PNG2))
REFUSED = "this session can't take pictures yet: nothing was sent"
TEXT_ONLY = "this session takes no pictures or files yet, only text"


class TextOnly(SharedCodexSource):
    """A source whose messages carry text only."""

    @staticmethod
    def _plain(session: Session) -> Session:
        return session.model_copy(update={"capabilities": session.capabilities.model_copy(update={"images": False})})

    def views(self) -> list[Session]:
        return [self._plain(s) for s in super().views()]

    def get(self, session_id: str) -> Session:
        return self._plain(super().get(session_id))


class Pane:
    """A tmux pane beside a shared app-server; `thread`: the thread its Codex is, if any."""

    def __init__(self, tmp_path: Path, command: str = "codex", thread: str | None = None, screen: str = "",
                 source: type[SharedCodexSource] = SharedCodexSource) -> None:  # fmt: skip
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
        self.images = tmp_path / "s" / "images"
        self.source = source(self.server, ImageDrop(self.images))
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


def saved(sent: list[tuple[str, dict[str, Any]]]) -> list[bytes]:
    """The pictures the last request named, read as the app-server would: each a private file."""
    paths = [Path(item["path"]) for item in sent[-1][1]["input"] if item["type"] == "localImage"]
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in paths)
    return [p.read_bytes() for p in paths]


def kinds(sent: list[tuple[str, dict[str, Any]]]) -> list[str]:
    return [item["type"] for item in sent[-1][1]["input"]]


def test_pictures_for_a_pane_joined_to_its_thread_go_to_the_thread_ahead_of_the_words(tmp_path: Path) -> None:
    joined = Pane(tmp_path, thread=TUI)
    calls = joined.server.calls
    assert joined.view()["remote_id"] == TUI and joined.view()["capabilities"]["images"] is True
    assert joined.send(text="what are these?", images=[IMAGE, OTHER]).status_code == 204
    assert calls[-1][0] == "turn/start" and kinds(calls) == ["localImage", "localImage", "text"]
    assert saved(calls) == [PNG, PNG2] and calls[-1][1]["input"][-1] == {"type": "text", "text": "what are these?"}
    assert all(p.is_relative_to(joined.images) for p in (Path(i["path"]) for i in calls[-1][1]["input"][:2]))

    assert joined.send(text=" ", images=[IMAGE]).status_code == 204  # a picture alone: no empty words with it
    assert kinds(calls) == ["localImage"] and saved(calls) == [PNG]
    assert joined.send(text="go on").status_code == 204
    assert calls[-1] == ("turn/start", {"threadId": TUI, "input": [{"type": "text", "text": "go on"}]})
    assert len(calls) == 3 and joined.pane.sent == []


def test_a_picture_for_a_working_thread_joins_its_turn(tmp_path: Path) -> None:
    joined = Pane(tmp_path, thread=TUI)
    joined.source.apply(Message("turn/started", {"threadId": TUI, "turn": {"id": "t1"}}))
    assert joined.send(text="", images=[IMAGE]).status_code == 204
    ((method, params),) = joined.server.calls
    assert (method, params["expectedTurnId"]) == ("turn/steer", "t1")
    assert kinds(joined.server.calls) == ["localImage"] and saved(joined.server.calls) == [PNG]


def test_a_thread_with_no_pane_takes_pictures_but_no_files(tmp_path: Path) -> None:
    server = FakeAppServer()
    client, _, auth = headless_client(tmp_path / "headless", server)
    body = {"runtime": "codex", "cwd": str(tmp_path), "headless": True}
    assert client.post("/v1/sessions", headers=auth, json=body).status_code == 201
    shared = Pane(tmp_path / "shared")
    server.calls.clear()
    for http, headers, thread, calls in (
        (client, auth, THREAD, server.calls),
        (shared.client, {}, TUI, shared.server.calls),
    ):
        assert http.get(f"/v1/sessions/{thread}", headers=headers).json()["capabilities"]["images"] is True
        assert [r.json()["detail"] for r in files(http, headers, thread)] == ["this session takes pictures only"] * 2
        sent = {"text": "what is this?", "enter": True, "images": [IMAGE]}
        assert http.post(f"/v1/sessions/{thread}/input", headers=headers, json=sent).status_code == 204
        assert len(calls) == 1 and kinds(calls) == ["localImage", "text"] and saved(calls) == [PNG]


def test_a_picture_that_cannot_be_saved_sends_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    joined = Pane(tmp_path, thread=TUI)
    save = ImageDrop.save

    def full(drop: ImageDrop, image: ImageInput) -> Path:
        if image.data == OTHER["data"]:
            raise OSError(28, "No space left on device")
        return save(drop, image)

    monkeypatch.setattr(ImageDrop, "save", full)
    res = joined.send(text="what are these?", images=[IMAGE, OTHER])  # the second one fails
    assert (res.status_code, res.json()["detail"]) == (503, "the picture could not be saved: nothing was sent")
    with pytest.raises(Unavailable):
        joined.source.send_text(TUI, "", [ImageInput.model_validate(OTHER)])
    bad = {"media_type": "image/png", "data": "not base64!"}
    assert joined.send(text="and this?", images=[bad]).status_code == 400
    assert joined.server.calls == [] and joined.pane.sent == []


def test_a_picture_is_named_by_its_whole_path_when_the_state_folder_is_a_relative_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    joined = Pane(tmp_path, thread=TUI)
    monkeypatch.chdir(tmp_path)
    joined.source.pictures = ImageDrop(Path("state/images"))
    joined.source.send_text(TUI, "", [ImageInput.model_validate(IMAGE)])
    (picture,) = joined.server.calls[-1][1]["input"]
    assert Path(picture["path"]).parent == tmp_path / "state" / "images" and saved(joined.server.calls) == [PNG]


def test_the_daemon_gives_both_sources_the_folder_a_pane_s_pictures_go_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(builders.shutil, "which", lambda _: "/usr/bin/codex")
    state = tmp_path / "state"
    settings = load_settings(
        config_file=tmp_path / "none.toml", env={},
        overrides={"state_dir": state, "codex.headless": True, "codex.shared": True},
    )  # fmt: skip
    found = [builders.build_codex(settings), builders.build_codex_shared(settings, tmp_path)]
    assert [s.pictures.directory for s in found if s and isinstance(s.pictures, ImageDrop)] == [state / "images"] * 2


def files(http: TestClient, headers: dict[str, str], thread: str) -> list[Any]:
    """The answers to a file for this thread: its upload, and a message that names one."""
    named = {**headers, FILENAME_HEADER: "shot.png", "Content-Type": "image/png"}  # a picture, sent as a file
    sent = {"text": "read it", "enter": True, "attachments": ["0123abcd"]}
    found = [http.post(f"/v1/sessions/{thread}/attachments", content=PNG, headers=named),
             http.post(f"/v1/sessions/{thread}/input", headers=headers, json=sent)]  # fmt: skip
    assert [r.status_code for r in found] == [409, 409]
    return found


@pytest.mark.parametrize("held", [False, True])
def test_a_source_that_takes_no_pictures_refuses_them_at_once_with_nothing_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, held: bool
) -> None:
    joined = Pane(tmp_path, thread=TUI, screen=screens.CODEX_COMMAND if held else "", source=TextOnly)
    if held:  # a dialog that holds messages: refused now, not once it closes
        monkeypatch.setattr(Runtime, "holds_input", lambda self, rule, **_: True)
    assert joined.view()["capabilities"]["images"] is False  # so the app offers none
    for text in ("what is this?", ""):
        res = joined.send(text=text, images=[IMAGE])
        assert (res.status_code, res.json()["detail"]) == (409, REFUSED)
    assert joined.view()["held_inputs"] == [] and joined.server.calls == [] and joined.pane.sent == []


def test_a_thread_with_no_pane_that_takes_neither_says_so(tmp_path: Path) -> None:
    shared = Pane(tmp_path, source=TextOnly)
    assert [r.json()["detail"] for r in files(shared.client, {}, TUI)] == [TEXT_ONLY] * 2
    res = shared.client.post(f"/v1/sessions/{TUI}/input", json={"text": "", "images": [IMAGE]})
    assert (res.status_code, res.json()["detail"]) == (409, REFUSED) and shared.server.calls == []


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
    assert local.capabilities.images and local.capabilities.linked_thread and remote.capabilities.images

    def images(linked_thread: bool, remote_takes: bool) -> bool:
        pane = local.capabilities.model_copy(update={"linked_thread": linked_thread})
        there = remote.capabilities.model_copy(update={"images": remote_takes})
        return merged(
            local.model_copy(update={"capabilities": pane}), remote.model_copy(update={"capabilities": there})
        ).capabilities.images

    assert not images(linked_thread=True, remote_takes=False)
    assert images(linked_thread=True, remote_takes=True)
    assert images(linked_thread=False, remote_takes=False)  # typed into the pane (Remote Control): the pane's own
