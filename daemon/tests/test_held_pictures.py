"""The pictures of held messages are files of their own (`sessions/held_pictures.py`): there until the message went or
was let go, however long that is, and a message never goes without them, whichever way it is sent. Made-up pictures."""

import base64
import dataclasses
import errno
import json
import os
import shutil
import sqlite3
import stat
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.sessions import directory as directory_module
from muxtower.sessions.held import HeldInput
from muxtower.terminal.models import SendInput
from tests import screens
from tests.fakes import FakePane, FakeTmux
from tests.test_codex_pictures import Pane, saved
from tests.test_codex_shared import TUI
from tests.test_first_message import EMPTY_BOX, WORDS, Started
from tests.test_linked_answers import Server, _up, linked_app, server  # noqa: F401 - two are fixtures
from tests.test_linked_state import created, status

ONE, TWO = b"\x89PNG\r\n\x1a\nfirst made-up picture", b"\x89PNG\r\n\x1a\nsecond made-up picture"


def pic(content: bytes) -> dict[str, str]:
    return {"media_type": "image/png", "data": base64.b64encode(content).decode()}


class Room:
    """A session at a dialog, driven over the API; AUTO: what is held goes by itself after it, PLAN: it waits."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, dialog: str = screens.PERMISSION, name: str = "work") -> None:
        self.tmux, self.pane = tmux, tmux.add_pane("default", name, "claude")
        self.pane.screen = dialog
        self.name = name
        self.on(app)

    def on(self, app: FastAPI) -> None:
        """Its daemon: `app`, also after a restart."""
        self.app = app
        _, token = app.state.tokens.create(f"phone-{uuid4().hex[:6]}")
        self.client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
        app.state.monitor.tick()
        self.id = next(s["id"] for s in self.client.get("/v1/sessions").json() if s["tmux_session"] == self.name)

    @property
    def folder(self) -> Path:
        found: Path = self.app.state.settings.state_dir / "held"
        return found

    def files(self) -> list[bytes]:
        return sorted(p.read_bytes() for p in self.folder.iterdir()) if self.folder.exists() else []

    def says(self, text: str, *pictures: bytes, **more: Any) -> Any:
        body = {"text": text, "enter": True, "images": [pic(p) for p in pictures], **more}
        return self.client.post(f"/v1/sessions/{self.id}/input", json=body)

    def hold(self, text: str, *pictures: bytes) -> None:
        said = self.says(text, *pictures)
        assert said.status_code == 202, said.text

    def shows(self, screen: str = screens.IDLE_BOX) -> None:
        self.pane.screen = screen
        self.app.state.monitor.tick()

    def held(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = self.client.get(f"/v1/sessions/{self.id}").json()["held_inputs"]
        return found

    def texts(self) -> list[str | None]:
        return [h["text"] for h in self.held()]

    def act(self, what: str, at: int = 0) -> Any:
        url = f"/v1/sessions/{self.id}/held-inputs/{self.held()[at]['id']}"
        return self.client.delete(url) if what == "cancel" else self.client.post(f"{url}/{what}")

    def rows(self) -> list[Any]:
        with self.app.state.directory.held_store.db.connect() as conn:
            return list(conn.execute("SELECT * FROM held_inputs ORDER BY session_id, position"))


def arrived(pane: FakePane) -> list[bytes | str]:
    """What was put into the pane, a picture as what its file holds."""
    return [Path(what).read_bytes() if kind == "paste" and Path(what).is_file() else what
            for kind, what in pane.sent if kind in ("paste", "text")]  # fmt: skip


@pytest.fixture
def room(app: FastAPI, tmux: FakeTmux) -> Room:
    return Room(app, tmux)


# --- kept, and for how long ----------------------------------------------------------------------------------------


def test_a_picture_is_one_private_file_and_not_in_the_row(room: Room) -> None:
    room.hold("look", ONE)
    [file] = room.folder.iterdir()
    assert file.read_bytes() == ONE and stat.S_IMODE(file.stat().st_mode) == 0o600
    assert stat.S_IMODE(room.folder.stat().st_mode) == 0o700
    [row] = room.rows()
    assert pic(ONE)["data"] not in row["body"] and file.name in row["body"]


def test_it_outlasts_a_restart_and_days_and_goes_once_its_message_went(
    make_app: Callable[..., FastAPI], tmux: FakeTmux
) -> None:
    room = Room(make_app(), tmux)
    room.hold("look", ONE, TWO)
    long_ago = time.time() - 10 * 86_400
    for file in room.folder.iterdir():
        os.utime(file, (long_ago, long_ago))
    other = Room(room.app, tmux, screens.IDLE_BOX, "other")
    assert other.says("prunes what is old", ONE).status_code == 204
    room.on(make_app())
    assert room.files() == [ONE, TWO]
    room.shows()
    assert arrived(room.pane) == [ONE, TWO, "look"]
    assert room.held() == [] and room.files() == [] and room.rows() == []


@pytest.mark.parametrize("way", ["cancel", "archive", "gone"])
def test_it_goes_with_a_message_that_is_let_go(room: Room, way: str) -> None:
    room.hold("look", ONE)
    assert room.files() == [ONE]
    if way == "cancel":
        assert room.act("cancel").status_code == 204
    elif way == "archive":
        assert room.client.post(f"/v1/sessions/{room.id}/archive").status_code == 204
    else:
        room.app.state.directory.forget_input(room.id)
    assert room.files() == [] and room.rows() == []


def test_a_picture_in_two_messages_stays_for_the_second(app: FastAPI, tmux: FakeTmux) -> None:
    first, second = Room(app, tmux), Room(app, tmux, name="other")
    first.hold("one", ONE, ONE)
    second.hold("two", ONE)
    assert first.files() == [ONE]
    first.shows()
    assert arrived(first.pane) == [ONE, ONE, "one"] and second.files() == [ONE]
    second.shows()
    assert arrived(second.pane) == [ONE, "two"] and second.files() == []


def test_its_file_stays_while_a_row_that_could_not_be_written_still_names_it(
    room: Room, monkeypatch: pytest.MonkeyPatch
) -> None:
    room.hold("look", ONE)
    store = room.app.state.directory.held_store

    def locked(*_: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patched:
        patched.setattr(store, "save", locked)
        assert room.act("cancel").status_code == 204
    assert len(room.rows()) == 1 and room.files() == [ONE]  # a restart now would read it back whole
    room.hold("next")
    assert room.files() == []


def test_a_message_held_again_as_its_send_failed_keeps_its_picture(
    room: Room, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    room.hold("look", ONE)

    def fails(*_: object, **__: object) -> None:
        raise RuntimeError("made up")

    with monkeypatch.context() as patched:
        patched.setattr(room.app.state.directory, "send_input", fails)
        room.shows()
    assert [h["delivery"] for h in room.held()] == ["owner"] and room.files() == [ONE]
    assert room.act("send").status_code == 204
    assert arrived(room.pane) == [ONE, "look"] and room.files() == []


# --- never without them --------------------------------------------------------------------------------------------


def _lose(folder: Path, how: str) -> None:
    [file] = folder.iterdir()
    if how == "folder gone":
        shutil.rmtree(folder)
        return
    file.unlink()
    if how == "damaged":
        file.write_bytes(TWO)
    elif how == "a link":
        elsewhere = folder.parent / "elsewhere.png"
        elsewhere.write_bytes(ONE)
        file.symlink_to(elsewhere)
    elif how == "a folder":
        file.mkdir()


LOST = ["missing", "damaged", "a link", "a folder", "folder gone"]


@pytest.mark.parametrize("how", LOST)
def test_by_itself_it_does_not_go_and_waits_for_the_owner_and_the_next_one_goes(room: Room, how: str) -> None:
    room.hold("look", ONE)
    room.hold("behind it")
    _lose(room.folder, how)
    room.shows()
    room.shows()
    assert arrived(room.pane) == ["behind it"]
    [held] = room.held()
    assert (held["text"], held["delivery"], held["picture_trouble"]) == ("look", "owner", "missing")
    refused = room.act("send")
    assert refused.status_code == 409 and "send it again" in refused.json()["detail"]
    assert room.texts() == ["look"] and arrived(room.pane) == ["behind it"]


@pytest.mark.parametrize("act", ["send", "type-now"])
@pytest.mark.parametrize("how", LOST)
def test_the_owner_is_refused_and_it_stays_in_its_place(app: FastAPI, tmux: FakeTmux, act: str, how: str) -> None:
    room = Room(app, tmux, screens.PLAN)
    room.hold("before")
    room.hold("look", ONE)
    room.hold("after")
    _lose(room.folder, how)
    if act == "send":
        room.shows()
        room.shows()
    before = [(h["id"], h["delivery"]) for h in room.held()]
    assert room.act(act, 1).status_code == 409
    assert [(h["id"], h["delivery"]) for h in room.held()] == before and room.pane.sent == []
    assert [h["picture_trouble"] for h in room.held()] == [None, "missing", None]
    assert [row["position"] for row in room.rows()] == [0, 1, 2]


@pytest.mark.parametrize("by_owner", [False, True])
def test_a_first_message_does_not_go(app: FastAPI, tmux: FakeTmux, by_owner: bool) -> None:
    s = Started(app, tmux)
    folder = app.state.settings.state_dir / "held"
    _lose(folder, "missing")
    if by_owner:
        s.pane.screen = screens.IDLE_BOX
        [held] = s.held()
        said = s.client.post(f"/v1/sessions/{s.id}/held-inputs/{held['id']}/type-now", headers=s.auth)
        assert said.status_code == 409 and "send it again" in said.json()["detail"]
        assert s.held()[0]["delivery"] == "auto"
    else:
        s.ready(ticks=4)
        assert s.held()[0]["delivery"] == "owner"
    [held] = s.held()
    assert (held["text"], held["kind"], held["picture_trouble"]) == (WORDS, "first", "missing")
    assert s.pane.sent == []


def _linked(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> tuple[str, Path]:
    """A linked pane with "second" and "third" held, "second" with a picture, and the folder of its file."""
    session_id, link = _up(app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"))
    directory = app.state.directory
    body = SendInput.model_validate({"text": "second", "images": [pic(ONE)]})
    assert directory.send_or_hold(session_id, body)
    assert directory.send_or_hold(session_id, SendInput(text="third"))
    link.on_event(status("ses_a", "idle"))
    [(key, held), _] = directory.held_store.load()[session_id].items
    assert held.body.pictures == directory._held[session_id][key].body.pictures and held.body.pictures
    return session_id, app.state.settings.state_dir / "held"


def test_a_linked_pane_gets_it_whole_or_not_at_all(
    linked_app: FastAPI,  # noqa: F811
    tmux: FakeTmux,
    tmp_path: Path,
    server: Server,  # noqa: F811
) -> None:
    session_id, folder = _linked(linked_app, tmux, tmp_path)
    directory = linked_app.state.directory
    kept = shutil.copytree(folder, tmp_path / "aside")
    _lose(folder, "missing")
    directory._takes_message = lambda sid: False
    directory.deliver_held()
    directory._takes_message = lambda sid: True
    directory.deliver_held()
    assert server.posts() == []
    assert [h.picture_trouble for h in directory.held_views(session_id)] == ["missing", None]
    shutil.copytree(kept, folder, dirs_exist_ok=True)  # there again
    [first, _] = directory.held_views(session_id)
    directory.send_held(session_id, first.id)
    [(_, body)] = server.posts()
    assert pic(ONE)["data"] in json.dumps(body) and "second" in json.dumps(body)
    assert list(folder.iterdir()) == []


def test_an_unsent_one_keeps_its_picture_and_does_not_go_without(
    linked_app: FastAPI,  # noqa: F811
    tmux: FakeTmux,
    tmp_path: Path,
    server: Server,  # noqa: F811
    make_app: Callable[..., FastAPI],
) -> None:
    session_id, folder = _linked(linked_app, tmux, tmp_path)
    directory = linked_app.state.directory
    server.failing = "/session/ses_a/prompt_async"
    directory.deliver_held()
    server.failing = None
    server.sent.clear()
    unsent = directory.get(session_id).unsent
    assert unsent is not None and len(list(folder.iterdir())) == 1
    kept = shutil.copytree(folder, tmp_path / "aside")
    _lose(folder, "missing")
    with pytest.raises(Exception, match="send it again"):
        directory.resolve_unsent(session_id, unsent.id, send=True)
    assert server.posts() == [] and directory.get(session_id).unsent.id == unsent.id
    shutil.copytree(kept, folder, dirs_exist_ok=True)
    assert directory.held_store.load()[session_id].retries[0][1].pictures == (next(folder.iterdir()).name,)
    directory._takes_message = lambda sid: True
    directory._held.pop(session_id)  # nothing before it
    directory.resolve_unsent(session_id, unsent.id, send=True)
    assert pic(ONE)["data"] in json.dumps(server.posts()[-1][1])
    assert directory.get(session_id).unsent is None and list(folder.iterdir()) == []


@pytest.mark.parametrize("lost", [False, True])
def test_a_codex_thread_gets_it_whole_or_not_at_all(tmp_path: Path, lost: bool) -> None:
    joined = Pane(tmp_path, thread=TUI, screen=EMPTY_BOX["codex"])
    app: Any = joined.client.app
    directory, session_id = app.state.directory, joined.view()["id"]
    message = directory.held_message(SendInput.model_validate({"text": "look", "enter": True, "images": [pic(ONE)]}))
    directory._held[session_id] = {"h": HeldInput(message, False)}
    if lost:
        _lose(tmp_path / "s" / "held", "missing")
        with pytest.raises(Exception, match="send it again"):
            directory.send_held(session_id, "h")
        assert joined.server.calls == [] and joined.pane.sent == [] and directory.held(session_id) == 1
    else:
        directory.send_held(session_id, "h")
        assert saved(joined.server.calls) == [ONE] and list((tmp_path / "s" / "held").iterdir()) == []


def test_only_one_that_is_gone_is_given_up_one_that_cannot_be_read_now_is_tried_again(
    room: Room, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    room.hold("look", ONE)
    room.hold("behind it")
    real, reads = os.open, []

    def no_more(path: Any, *args: Any, **kwargs: Any) -> int:
        if Path(path).parent == room.folder:
            reads.append(path)
            raise OSError(errno.EMFILE, "Too many open files")
        return real(path, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(os, "open", no_more)
        for _ in range(3):
            room.shows()
        assert len(reads) == 3 and room.pane.sent == []
        assert [(h["text"], h["delivery"], h["picture_trouble"]) for h in room.held()] == [
            ("look", "auto", None), ("behind it", "auto", None),
        ]  # fmt: skip
        assert caplog.text.count("cannot be read") == 1
        patched.setattr(directory_module, "UNREADABLE_SECONDS", 0.0)
        room.shows()
        assert [h["picture_trouble"] for h in room.held()] == ["unreadable", None]
        refused = room.act("send")
        assert refused.status_code == 503 and "cannot be read" in refused.json()["detail"]
        assert room.texts() == ["look", "behind it"]
    room.shows()
    assert arrived(room.pane) == [ONE, "look", "behind it"] and room.files() == []


def test_it_is_read_only_as_its_message_is_about_to_go(room: Room, monkeypatch: pytest.MonkeyPatch) -> None:
    room.hold("look", ONE)
    pictures, reads = room.app.state.directory.held_pictures, []
    real = pictures.read
    monkeypatch.setattr(pictures, "read", lambda names: reads.append(names) or real(names))
    for _ in range(3):
        room.app.state.monitor.tick()
        room.held()
    assert reads == []
    room.shows()
    assert len(reads) == 1


# --- what cannot be kept is not held -------------------------------------------------------------------------------


def _full(*_: object, **__: object) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def test_one_whose_picture_cannot_be_written_is_refused_and_nothing_of_it_kept(
    room: Room, monkeypatch: pytest.MonkeyPatch
) -> None:
    room.hold("before", ONE)
    for step in ("fsync", "replace"):
        with monkeypatch.context() as patched:
            patched.setattr(os, step, _full)
            refused = room.says("look", ONE, TWO)
        assert refused.status_code == 503 and "No space left" in refused.json()["detail"]
        assert room.texts() == ["before"] and room.files() == [ONE]


def test_past_the_limit_a_new_one_is_refused_and_what_is_held_goes_on(
    room: Room, monkeypatch: pytest.MonkeyPatch
) -> None:
    from muxtower.sessions import held_pictures

    room.hold("look", ONE)
    monkeypatch.setattr(held_pictures, "MAX_BYTES", len(ONE) + len(TWO) - 1)
    refused = room.says("more", TWO)
    assert refused.status_code == 413 and "send or cancel" in refused.json()["detail"]
    assert room.texts() == ["look"] and room.files() == [ONE]
    room.hold("the same picture takes no more room", ONE)
    monkeypatch.setattr(held_pictures, "MAX_BYTES", 1)
    room.app.state.directory.send_input, real = _full, room.app.state.directory.send_input
    room.shows()  # put back, over the limit or not
    room.app.state.directory.send_input = real
    assert room.texts()[0] == "look" and room.files() == [ONE]


def test_a_session_whose_first_picture_cannot_be_kept_is_not_started(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = app.state.tokens.create("phone")
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    body = {"runtime": "claude-code", "cwd": "/tmp", "prompt": WORDS, "images": [pic(ONE)]}  # noqa: S108
    folder = app.state.settings.state_dir / "held"
    with monkeypatch.context() as patched:
        patched.setattr(os, "fsync", _full)
        assert client.post("/v1/sessions", json=body).status_code == 503
    assert tmux.panes == {} and client.get("/v1/sessions").json() == []
    with monkeypatch.context() as patched:  # and one that does not start leaves none
        patched.setattr(app.state.sessions, "create", _full)
        with pytest.raises(OSError, match="No space"):
            client.post("/v1/sessions", json=body)
    assert list(folder.iterdir()) == []


def test_a_write_that_hangs_holds_up_no_other_session(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    slow, locks = Room(app, tmux), len(app.state.directory._input_locks)
    other = next(
        r for n in range(20) if hash((r := Room(app, tmux, name=f"other{n}")).id) % locks != hash(slow.id) % locks
    )
    hung, go_on, real = threading.Event(), threading.Event(), os.fsync

    def fsync(fd: int) -> None:
        if threading.current_thread() is writing:
            hung.set()
            assert go_on.wait(10)
        real(fd)

    monkeypatch.setattr(os, "fsync", fsync)
    writing = threading.Thread(target=app.state.directory.send_or_hold, args=(
        slow.id, SendInput.model_validate({"text": "slow", "enter": True, "images": [pic(ONE)]}),
    ))  # fmt: skip
    writing.start()
    try:
        assert hung.wait(5)
        other.hold("quick", ONE)  # the same picture too
        other.shows()
        assert arrived(other.pane) == [ONE, "quick"]
        assert slow.held() == []
    finally:
        go_on.set()
        writing.join(5)
    assert slow.texts() == ["slow"] and slow.files() == [ONE]


# --- at start ------------------------------------------------------------------------------------------------------


def test_what_a_crash_left_goes_at_the_next_start_and_nothing_else(
    make_app: Callable[..., FastAPI], tmux: FakeTmux
) -> None:
    room = Room(make_app(), tmux)
    room.hold("look", ONE)
    [file] = room.folder.iterdir()
    stray = room.folder / f"{'a' * 64}.png"  # written, its row not yet; or its row gone, not yet deleted
    part = room.folder / f".{'b' * 64}.png.0123abcd.part"
    notes = room.folder / "notes.txt"  # not muxtower's
    for made in (stray, part, notes):
        made.write_bytes(TWO)
    room.on(make_app())
    assert sorted(room.folder.iterdir()) == sorted([file, notes])


@pytest.mark.parametrize("why", ["a row that cannot be read", "a locked database"])
def test_when_not_every_row_was_read_no_file_goes(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    from muxtower.sessions.held_repository import SqliteHeldInputs

    room = Room(make_app(), tmux)
    room.hold("look", ONE)
    if why == "a locked database":

        def locked(_self: object) -> None:
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(SqliteHeldInputs, "load", locked)
    else:
        with room.app.state.directory.held_store.db.connect() as conn:
            conn.execute("UPDATE held_inputs SET body = '{ half'")
    with pytest.raises(Exception, match=r"locked|JSON"):
        make_app()
    assert room.files() == [ONE]


def test_a_session_that_could_not_be_deleted_at_start_keeps_its_files(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    from muxtower.sessions.held_repository import SqliteHeldInputs

    room = Room(make_app(), tmux)
    room.hold("look", ONE)
    with room.app.state.directory.held_store.db.connect() as conn:
        conn.execute("UPDATE held_inputs SET session_id = 'gone'")
    with monkeypatch.context() as patched:
        patched.setattr(SqliteHeldInputs, "save", _full)
        make_app()
    assert room.files() == [ONE]
    make_app()
    assert room.files() == []


def test_one_missing_already_at_start_is_said_at_once(make_app: Callable[..., FastAPI], tmux: FakeTmux) -> None:
    room = Room(make_app(), tmux)
    room.hold("look", ONE)
    _lose(room.folder, "missing")
    room.on(make_app())
    assert [h["picture_trouble"] for h in room.held()] == ["missing"]


# --- rows of other versions ----------------------------------------------------------------------------------------


def _as_before(room: Room, *pictures: bytes) -> None:
    """Its rows as a daemon from before the files writes them: whole messages, each with these pictures."""
    with room.app.state.directory.held_store.db.connect() as conn:
        for row in conn.execute("SELECT session_id, position, body FROM held_inputs").fetchall():
            body = SendInput.model_validate_json(row["body"]).model_dump()
            body = SendInput.model_validate({**body, "images": [pic(p) for p in pictures]}).model_dump_json()
            conn.execute(
                "UPDATE held_inputs SET body = ? WHERE session_id = ? AND position = ?",
                (body, row["session_id"], row["position"]),
            )


def test_an_older_row_goes_whole_and_is_put_into_files_as_it_is_next_written(
    make_app: Callable[..., FastAPI], tmux: FakeTmux
) -> None:
    room = Room(make_app(), tmux)
    room.hold("one")
    _as_before(room, ONE, TWO)
    before = [tuple(row) for row in room.rows()]
    room.on(make_app())
    assert [tuple(row) for row in room.rows()] == before and room.files() == []  # an update put back finds them
    room.hold("two")
    assert room.files() == [ONE, TWO] and pic(ONE)["data"] not in room.rows()[0]["body"]
    room.shows()
    assert arrived(room.pane) == [ONE, TWO, "one", "two"] and room.files() == []


def test_an_older_row_that_cannot_be_put_into_files_keeps_its_copy_and_stops_no_other(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    from muxtower.sessions import held_pictures

    room = Room(make_app(), tmux)
    room.hold("one")
    _as_before(room, ONE)
    room.on(make_app())
    monkeypatch.setattr(held_pictures, "MAX_BYTES", 0)  # only for new ones
    with monkeypatch.context() as patched:
        patched.setattr(os, "fsync", _full)
        room.hold("two")
    assert [pic(ONE)["data"] in row["body"] for row in room.rows()] == [True, False] and room.files() == []
    room.on(make_app())
    assert room.texts() == ["one", "two"]
    room.hold("three")
    assert room.files() == [ONE]
    room.shows()
    assert arrived(room.pane) == [ONE, "one", "two", "three"]


@pytest.mark.parametrize("first", [False, True])
def test_an_older_daemon_sends_none_of_it_and_its_rows_come_back_whole(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, first: bool
) -> None:
    app = make_app()
    if first:
        started = Started(app, tmux, images=[pic(ONE)])
        folder, session_id = app.state.settings.state_dir / "held", started.id
    else:
        room = Room(app, tmux)
        room.hold("look", ONE)
        folder, session_id = room.folder, room.id
    db = app.state.directory.held_store.db
    with db.connect() as conn:
        [row] = conn.execute("SELECT * FROM held_inputs").fetchall()
        body = SendInput.model_validate_json(row["body"])  # as every older one reads it
        assert body.images == [] and [a.split(":")[0] for a in body.attachments] == ["pictures"]
        assert (row["automatic"], row["kind"]) == (0, "first_owner" if first else None)  # it waits for the owner there
        conn.execute("DELETE FROM held_inputs")  # written again by it, whole
        conn.execute(
            "INSERT INTO held_inputs (session_id, position, id, body, automatic, kind) VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, 0, row["id"], body.model_dump_json(), row["automatic"], row["kind"]),
        )
    with pytest.raises(Exception, match="no file 'pictures:"):  # what its send looks up first
        app.state.directory.terminal.attachments.paths(session_id, body.attachments)
    again = make_app()
    [view] = again.state.directory.held_views(session_id)
    assert (view.delivery, view.picture_trouble) == ("owner", None) and len(list(folder.iterdir())) == 1
    [pane] = tmux.panes.values()
    pane.screen = screens.IDLE_BOX
    again.state.monitor.tick()
    again.state.monitor.tick()
    assert pane.sent == []
    again.state.directory.send_held(session_id, view.id)
    assert arrived(pane)[0] == ONE and list(folder.iterdir()) == []


@pytest.mark.parametrize("name", ["../muxtower.db", "/etc/hostname", "", "a" * 64 + ".png/../x", "A" * 64 + ".png"])
def test_a_row_s_name_leads_nowhere_else(make_app: Callable[..., FastAPI], tmux: FakeTmux, name: str) -> None:
    room = Room(make_app(), tmux)
    room.hold("look")
    with room.app.state.directory.held_store.db.connect() as conn:
        body = json.dumps({"text": "look", "enter": True, "attachments": [f"pictures:{name}"]})
        conn.execute("UPDATE held_inputs SET body = ?", (body,))
    room.on(make_app())
    room.shows()
    assert room.pane.sent == [] and [h["picture_trouble"] for h in room.held()] == ["missing"]
    assert room.act("cancel").status_code == 204
    assert (room.folder.parent / "muxtower.db").exists()


def test_a_client_cannot_name_a_held_picture(room: Room) -> None:
    room.hold("look", ONE)
    [file] = room.folder.iterdir()
    refused = room.says("mine", attachments=[f"pictures:{file.name}"])
    assert refused.status_code == 409 and room.texts() == ["look"]


def test_files_uploaded_for_it_go_with_it_too(room: Room) -> None:
    from muxtower.attachments.models import FILENAME_HEADER

    url = f"/v1/sessions/{room.id}/attachments"
    made = room.client.post(url, content=b"made-up notes", headers={FILENAME_HEADER: "notes.txt"})
    assert made.is_success, made.text
    assert room.says("look", ONE, attachments=[made.json()["id"]]).status_code == 202
    assert len(SendInput.model_validate_json(room.rows()[0]["body"]).attachments) == 1
    [(_, item)] = room.app.state.directory.held_store.load()[room.id].items
    assert item.body.attachments == (made.json()["id"],) and len(item.body.pictures) == 1
    room.shows()
    assert arrived(room.pane)[0] == ONE and arrived(room.pane)[-1] == "look" and len(arrived(room.pane)) == 3


def test_nothing_of_a_message_is_left_out_as_it_is_held() -> None:
    from muxtower.sessions.held import HeldMessage

    held = {field.name for field in dataclasses.fields(HeldMessage)}
    # its pictures by name; a key is never held; whose word it is to type unseen holds for that moment only
    assert set(SendInput.model_fields) - {"images", "key", "box_unseen_ok"} == held - {"pictures", "copies"}


def test_an_upload_id_is_never_read_back_as_a_picture(room: Room) -> None:
    room.hold("before", ONE)
    [file] = room.folder.iterdir()
    ids = [file.name, "12345678,87654321", "a:b", ""]
    assert room.says("look", TWO, attachments=ids).status_code == 202
    _, (_, item) = room.app.state.directory.held_store.load()[room.id].items
    assert item.body.attachments == tuple(ids)
    assert len(item.body.pictures) == 1 and file.name not in item.body.pictures


def test_an_empty_state_after_a_failed_write_removes_the_old_row_and_picture(
    room: Room, monkeypatch: pytest.MonkeyPatch
) -> None:
    room.hold("look", ONE)
    directory = room.app.state.directory
    with monkeypatch.context() as patched:
        patched.setattr(directory.held_store, "save", _full)
        assert room.act("cancel").status_code == 204
    assert len(room.rows()) == 1 and room.files() == [ONE]
    directory.forget_input(room.id)
    assert room.rows() == [] and room.files() == []
