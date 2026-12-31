"""How a picture a conversation shows is read: told by its content on both routes, and read on the session's own
machine, live or archived (`sessions/images.py`, `sessions/media_reading.py`, `nodes/media.py`). Made-up files."""

import base64
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.app import create_app
from muxtower.config import load_settings
from muxtower.errors import Conflict, ConflictCode, Invalid, NotFound, NotMedia, TooLarge
from muxtower.nodes.media import node_stat
from muxtower.nodes.protocol import PROTOCOL
from muxtower.nodes.source import NodeSource
from muxtower.sessions import images, media
from muxtower.sessions.images import read_image, read_shown
from muxtower.sessions.media import IMAGE_TYPES, VIDEO_TYPES
from muxtower.sessions.media_reading import MediaAsk
from muxtower.sessions.models import ConversationItem, ConversationItemKind, SessionSource
from muxtower.sources.remote_control.service import RemoteControlSource
from tests.fakes import FakeTmux
from tests.media_fakes import MP4, PNG, phone, said, session_app, text
from tests.rc_fakes import FakeRemoteControl, assistant
from tests.rc_fakes import session as remote
from tests.test_notify_text import session

JPEG = b"\xff\xd8\xff\xe0" + b"made-up photo" * 4
AVIF = b"\x00\x00\x00\x18ftypavif" + b"\x00" * 32
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'
THERE = PNG + b" as it is on the node"
ROUTES = ("image", "media")


# --- by its content --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "content", [b"just some notes", SVG, b"", AVIF, MP4[:64]], ids=["text", "svg", "empty", "avif", "mp4"]
)
def test_an_image_file_is_told_by_its_content(tmp_path: Path, content: bytes) -> None:
    file = tmp_path / "shot.png"
    file.write_bytes(content)
    with pytest.raises(NotMedia):
        read_image(str(file))


def test_an_image_has_the_type_of_its_content_and_links_are_followed(tmp_path: Path) -> None:
    photo, notes = tmp_path / "photo.jpg", tmp_path / "notes.txt"
    photo.write_bytes(JPEG)
    notes.write_text("just some notes")
    for name, target in (("photo.png", photo), ("notes.png", notes)):
        (tmp_path / name).symlink_to(target)
    assert (read_image(str(tmp_path / "photo.png")).media_type, read_image(str(photo)).data) == ("image/jpeg", JPEG)
    with pytest.raises(NotMedia):
        read_image(str(tmp_path / "notes.png"))


def test_an_image_over_the_limit_is_too_large(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(images, "MAX_BYTES", len(PNG))
    file = tmp_path / "shot.png"
    file.write_bytes(PNG)
    assert read_image(str(file)).data == PNG
    file.write_bytes(PNG + b"1")
    with pytest.raises(TooLarge):
        read_image(str(file))


def test_both_routes_answer_by_content_and_with_the_same_safe_headers(tmp_path: Path) -> None:
    files = {"photo.png": JPEG, "notes.png": b"just some notes", "logo.png": SVG}
    for name, content in files.items():
        (tmp_path / name).write_bytes(content)
    client = phone(session_app(tmp_path, said("assistant", text(" ".join(str(tmp_path / n) for n in files))), tmp_path))
    (listed,) = client.get("/v1/sessions").json()
    for route in ROUTES:
        url = f"/v1/sessions/{listed['id']}/{route}"
        got = client.get(url, params={"path": str(tmp_path / "photo.png")})
        assert (got.status_code, got.content, got.headers["content-type"]) == (200, JPEG, "image/jpeg")
        known = {"If-None-Match": got.headers["etag"]}
        for answer in (got, client.get(url, params={"path": str(tmp_path / "photo.png")}, headers=known)):
            assert answer.headers["content-security-policy"] == "sandbox; default-src 'none'"
            assert answer.headers["x-content-type-options"] == "nosniff"
        for name in ("notes.png", "logo.png"):
            assert client.get(url, params={"path": str(tmp_path / name)}).status_code == 415
        assert client.get(url, params={"path": str(tmp_path / "logo.svg")}).status_code == 404


def test_what_a_node_sends_is_told_by_its_content_here_too() -> None:
    def sent(media_type: str, data: bytes) -> NodeSource:
        source = NodeSource.__new__(NodeSource)
        source._call = Mock(  # type: ignore[method-assign]
            return_value={"media_type": media_type, "data": base64.b64encode(data).decode()}
        )
        return source

    assert sent("image/png", JPEG).image("mac~a1", "/srv/a.png").media_type == "image/jpeg"
    for media_type in ("image/png", "text/html"):
        with pytest.raises(NotMedia):
            sent(media_type, b"<p>notes</p>").image("mac~a1", "/srv/a.png")


def test_a_node_s_media_has_one_of_the_types_served() -> None:
    def stat(media_type: Any) -> str:
        nodes = Mock(media_step=Mock(return_value={"size": 3, "media_type": media_type}))
        return node_stat(nodes, "mac~a1", MediaAsk(path="a.png")).media_type

    served = IMAGE_TYPES | VIDEO_TYPES
    assert {stat(t) for t in served} == served
    for other in ("text/html", "image/svg+xml", "", None):
        with pytest.raises(NotMedia):
            stat(other)
    webm = b"\x1a\x45\xdf\xa3\x42\x82\x84webm"
    assert {media.sniff(h) for h in (PNG, JPEG, b"GIF89a", b"RIFF0000WEBP", AVIF, MP4, webm)} == served


# --- on the session's own machine ------------------------------------------------------------


def _hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: Callable[[str, dict[str, Any]], Any]) -> FastAPI:
    """A hub whose node "mac" is linked and answers `answer(method, params)`. Remote Control lists cse_1 here."""
    port = FakeRemoteControl()
    port.sessions = [remote("cse_1")]
    port.events["cse_1"] = [assistant(1, text(f"Here: {tmp_path / 'shot.png'}"))]
    source = RemoteControlSource(port, {"env_box": "build-box"})
    source.tick()
    overrides = {"state_dir": tmp_path / "s", "config_dir": tmp_path / "c", "serve_ui": False, "name": "hub"}
    settings = load_settings(config_file=tmp_path / "none.toml", env={}, overrides=overrides)
    app = create_app(settings, tmux=FakeTmux(), run_loops=False, remote_control=source)
    app.state.nodes.claim("mac")
    app.state.nodes.node("mac").link = SimpleNamespace(name="mac", closed=False, protocol_version=PROTOCOL)

    def called(self: NodeSource, link: Any, method: str, params: dict[str, Any], timeout: float) -> Any:
        return answer(method, params)

    monkeypatch.setattr(NodeSource, "_call_link", called)
    (tmp_path / "shot.png").write_bytes(PNG)
    return app


def _node_file(asked: list[str]) -> Callable[[str, dict[str, Any]], Any]:
    """A node that has the file for whichever session is asked about."""

    def answer(method: str, params: dict[str, Any]) -> Any:
        asked.append(params["session_id"])
        data = base64.b64encode(THERE).decode()
        if method == "image":
            return {"media_type": "image/png", "data": data}
        return {"size": len(THERE), "media_type": "image/png"} if params["step"] == "stat" else {"data": data}

    return answer


def _archived(app: FastAPI, session_id: str = "mac~a1", **over: Any) -> None:
    """Kept in the hub's archive, and in no list of the node."""
    view = session(id=session_id, **{"node": "mac", "machine": "mac", "on_host": True, **over})
    shows = ConversationItem(seq=1, kind=ConversationItemKind.REPLY, text="Here it is")
    app.state.archiver.archive_store.keep(view, None, [shows])


def _list_on_node(app: FastAPI, session_id: str) -> None:
    """The node lists it as running there."""
    live = session(id=session_id, on_host=True)
    live = live.model_copy(update={"capabilities": live.capabilities.model_copy(update={"conversation": True})})
    app.state.nodes.on_event("mac", "sessions", [live.model_dump(mode="json")])


def _get(app: FastAPI, route: str, session_id: str, tmp_path: Path) -> Any:
    _, token = app.state.tokens.create(f"phone {len(app.state.tokens.list())}")
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    return client.get(f"/v1/sessions/{session_id}/{route}", params={"path": str(tmp_path / "shot.png")})


@pytest.mark.parametrize("route", ROUTES)
def test_an_archived_session_s_picture_is_read_on_its_node_listed_there_or_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    asked: list[str] = []
    app = _hub(tmp_path, monkeypatch, _node_file(asked))
    _archived(app)
    _archived(app, "cse_9", source=SessionSource.REMOTE_CONTROL)
    assert app.state.nodes.node("mac").sessions == {}
    for session_id, there in (("mac~a1", "a1"), ("cse_9", "cse_9")):
        asked.clear()
        got = _get(app, route, session_id, tmp_path)
        assert (got.status_code, got.content, set(asked)) == (200, THERE, {there})


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("away", ["offline", "removed"])
def test_an_archived_session_s_picture_waits_for_its_node(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str, away: str
) -> None:
    app = _hub(tmp_path, monkeypatch, _node_file([]))
    _archived(app)
    if away == "offline":
        app.state.nodes.node("mac").link = None
    else:
        app.state.nodes.nodes.pop("mac")
    got = _get(app, route, "mac~a1", tmp_path)
    assert got.status_code == 409 and got.json().get("code") is None


@pytest.mark.parametrize("route", ROUTES)
def test_an_archived_session_its_node_no_longer_has_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    app = _hub(tmp_path, monkeypatch, Mock(side_effect=NotFound("unknown session a1")))
    _archived(app)
    assert _get(app, route, "mac~a1", tmp_path).status_code == 410
    _list_on_node(app, "b2")
    assert _get(app, route, "mac~b2", tmp_path).status_code == 404  # a live one: its conversation shows no such file


def test_a_node_from_before_media_says_to_update_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = _hub(tmp_path, monkeypatch, Mock(side_effect=Invalid("unknown method 'media'")))
    _archived(app)
    got = _get(app, "media", "mac~a1", tmp_path)
    assert got.status_code == 404 and "update it" in got.json()["detail"]


@pytest.mark.parametrize("route", ROUTES)
def test_a_node_s_session_is_the_same_by_its_remote_control_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    asked: list[str] = []
    app = _hub(tmp_path, monkeypatch, _node_file(asked))
    _list_on_node(app, "a1")
    app.state.sessions.repo.note_remote_ids("mac~a1", ["cse_1"])
    assert app.state.directory.get("cse_1").id == "mac~a1"
    for session_id in ("mac~a1", "cse_1"):
        got = _get(app, route, session_id, tmp_path)
        assert (got.status_code, got.content) == (200, THERE)
    assert set(asked) == {"a1"}


@pytest.mark.parametrize("route", ROUTES)
def test_the_files_of_a_session_placed_on_another_machine_are_there(tmp_path: Path, route: str) -> None:
    (tmp_path / "shot.png").write_bytes(PNG)
    app = session_app(tmp_path, said("assistant", text(f"Here: {tmp_path / 'shot.png'}")), tmp_path)
    (listed,) = phone(app).get("/v1/sessions").json()
    directory = app.state.directory
    directory.marks.place(listed["id"], "build-box", str(tmp_path))
    got = _get(app, route, listed["id"], tmp_path)
    assert (got.status_code, got.json()["code"]) == (409, "files_elsewhere")
    directory.marks.place(listed["id"], directory.hub_name, str(tmp_path))
    assert _get(app, route, listed["id"], tmp_path).content == PNG


def test_the_files_of_a_session_that_runs_elsewhere_are_told_apart(tmp_path: Path) -> None:
    shown = [ConversationItem(seq=1, kind=ConversationItemKind.REPLY, text=str(tmp_path / "shot.png"))]
    with pytest.raises(Conflict) as told:
        read_shown(str(tmp_path / "shot.png"), shown, here=False)
    assert told.value.response.code == ConflictCode.FILES_ELSEWHERE
