"""An old daemon can recover under the same session id or leave arbitrary upload ids in its own rows."""

import json
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict
from muxtower.sessions import held_pictures
from muxtower.terminal.models import SendInput
from muxtower.terminal.ports import PaneRef
from tests import screens
from tests.fakes import FakeTmux
from tests.test_first_message import Started
from tests.test_held_pictures import ONE, TWO, Room, arrived, pic
from tests.test_linked_answers import Server, _up, linked_app, server  # noqa: F401 - fixtures
from tests.test_linked_state import created, status
from tests.test_recovery import SOCKET, _restart


def test_recovery_during_rollback_keeps_the_first_and_its_followers_waiting(
    make_app: Callable[..., FastAPI], tmux: FakeTmux
) -> None:
    app = make_app()
    session = Started(app, tmux, images=[pic(ONE)])
    sid = session.id
    assert app.state.directory.send_or_hold(sid, SendInput(text="next", enter=True))
    store = app.state.directory.held_store
    with store.db.connect() as conn:
        before = [tuple(row) for row in conn.execute("SELECT * FROM held_inputs")]
    # As the old daemon sees them, both are owner-only already. Its interruption writes neither row.
    old = make_app()
    for item in old.state.directory._held[sid].values():
        item.deliver_after = False
    _restart(tmux)
    old.state.monitor.tick()
    assert old.state.sessions.repo.get(sid).interrupted_at is not None
    tmux.servers[SOCKET] = "7:77"
    [started] = old.state.recovery.recover([sid])
    assert started.id == sid
    with store.db.connect() as conn:
        assert [tuple(row) for row in conn.execute("SELECT * FROM held_inputs")] == before
    again = make_app()
    [pane] = tmux.panes.values()
    pane.screen = screens.IDLE_BOX
    for _ in range(3):
        again.state.monitor.tick()
    assert not pane.sent
    assert [h.delivery for h in again.state.directory.held_views(sid)] == ["owner", "owner"]


@pytest.mark.parametrize("raw", ["pictures:v", "pictures:v1:{bad", "bound", "mixed"])
def test_the_legacy_unsent_slot_never_interprets_a_marker_even_for_its_own_id(
    raw: str, make_app: Callable[..., FastAPI], tmux: FakeTmux
) -> None:
    room = Room(make_app(), tmux)
    room.hold("look", ONE)
    [row] = room.rows()
    key = uuid4().hex
    [entry] = json.loads(row["body"])["attachments"]
    bound = entry.replace(row["id"], key)
    ids = [bound, "12345678"] if raw == "mixed" else [bound if raw == "bound" else raw]
    body = SendInput.model_validate({"text": "retry", "images": [pic(TWO)], "attachments": ids})
    store = room.app.state.directory.held_store
    with store.db.connect() as conn:
        conn.execute(
            "INSERT INTO held_input_sessions (session_id, login, unsent_id, unsent_at, unsent_body)"
            " VALUES (?, 0, ?, '2026-01-02T00:00:00+00:00', ?)",
            (room.id, key, body.model_dump_json()),
        )
    room.on(make_app())
    room.hold("unrelated")
    assert room.files() == [ONE, TWO]
    state = store.load()[room.id]
    [(retry, message)] = state.retries
    assert retry.id == key and message.attachments == tuple(ids) and message.unresolved
    # A further retry must not make the first one's opaque ids poison the whole save.
    state.retries.append((retry.model_copy(update={"id": uuid4().hex}), message))
    store.save(room.id, state)
    room.on(make_app())
    directory = room.app.state.directory
    with pytest.raises(Conflict, match="send it again"):
        directory.resolve_unsent(room.id, key, send=True)
    assert room.pane.sent == [] and len(store.load()[room.id].retries) == 2
    directory.resolve_unsent(room.id, key, send=False)
    assert room.files() == [ONE, TWO]
    directory.resolve_unsent(room.id, state.retries[1][0].id, send=False)
    assert room.files() == [ONE] and room.texts() == ["look", "unrelated"]


@pytest.mark.parametrize("failure", ["scan", "stat", "cleanup", "vanished"])
def test_a_partial_scan_never_grants_space_for_more_or_prevents_a_send(
    failure: str, make_app: Callable[..., FastAPI], tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    room = Room(make_app(), tmux)
    room.hold("look", ONE)
    [file] = room.folder.iterdir()
    orphan = room.folder / ("a" * 64 + ".png")
    orphan.write_bytes(TWO)
    scan, unlink = os.scandir, os.unlink
    stat_failed = False

    def denied(*, follow_symlinks: bool) -> None:
        nonlocal stat_failed
        stat_failed = True
        raise PermissionError("stat")

    class PartialScan:
        def __init__(self) -> None:
            self.entries = scan(room.folder)

        def __enter__(self) -> "PartialScan":
            return self

        def __exit__(self, *_: object) -> None:
            self.entries.close()

        def __iter__(self) -> Iterator[os.DirEntry[str] | SimpleNamespace]:
            for entry in self.entries:
                if entry.path == str(file):
                    yield SimpleNamespace(name=entry.name, path=entry.path, stat=denied)
                else:
                    yield entry

    def scanning(path: Any = ".") -> Any:
        if path != room.folder:
            return scan(path)
        if failure == "scan":
            raise PermissionError("scan")
        return PartialScan()

    def deleting(path: Any, *args: Any, **kwargs: Any) -> None:
        if path == str(orphan):
            if failure == "vanished":
                unlink(path)
                raise FileNotFoundError
            raise PermissionError("cleanup")
        unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        if failure in ("scan", "stat"):
            patch.setattr(os, "scandir", scanning)
        else:
            patch.setattr(os, "unlink", deleting)
        room.on(make_app())
    assert stat_failed == (failure == "stat")
    monkeypatch.setattr(held_pictures, "MAX_BYTES", len(ONE))
    assert room.says("extra", TWO).status_code == (413 if failure == "vanished" else 503)
    assert room.held()[0]["picture_trouble"] is None
    room.shows()
    assert arrived(room.pane) == [ONE, "look"] and not file.exists()


@pytest.mark.parametrize("pane", ["same", "another", "unknown"])
def test_a_stored_linked_picture_goes_by_itself_only_in_its_original_pane(
    linked_app: FastAPI,  # noqa: F811
    server: Server,  # noqa: F811
    tmux: FakeTmux,
    tmp_path: Path,
    make_app: Callable[..., FastAPI],
    pane: str,
) -> None:
    sid, link = _up(linked_app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"))
    original = linked_app.state.directory
    assert original.send_or_hold(sid, SendInput.model_validate({"text": "look", "images": [pic(ONE)]}))
    with original.held_store.db.connect() as conn:
        [row] = conn.execute("SELECT * FROM held_inputs WHERE session_id = ?", (sid,)).fetchall()
        assert (row["automatic"], row["kind"], row["by_itself"]) == (0, None, 1)
        assert row["held_run"] and not SendInput.model_validate_json(row["body"]).images
    link.on_event(status("ses_a", "idle"))
    original._takes_message = lambda sid: True
    with pytest.raises(Conflict, match="no file 'pictures:"):
        original.send_input(sid, SendInput.model_validate_json(row["body"]))
    assert not server.posts()
    record = original.local.repo.get(sid)
    if pane == "another":
        replacement = tmux.add_pane(record.pane.socket, record.tmux_session, "linked")
        record.pane = PaneRef(record.pane.socket, replacement.info.pane_id)
    elif pane == "unknown":
        record.server_id = None
    original.local.repo.upsert(record)
    directory = make_app().state.directory
    directory.local.linker = linked_app.state.sessions.linker
    directory._takes_message = lambda sid: True
    directory.deliver_held()
    directory.deliver_held()
    if pane == "same":
        [(_, sent)] = server.posts()
        assert pic(ONE)["data"] in json.dumps(sent) and sid not in directory.held_store.load()
    else:
        assert not server.posts()
        [view] = directory.held_views(sid)
        assert view.delivery == "owner" and view.id == row["id"]
        assert all(not p.sent for p in tmux.panes.values())
