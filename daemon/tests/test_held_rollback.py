"""A rollback sees only an owner-held message. Its own failed send must not replace an older uncertain one."""

import json
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict, NotFound
from muxtower.terminal.models import SendInput
from tests.fakes import FakeTmux
from tests.test_first_message import Started
from tests.test_held_pictures import ONE, TWO, _linked, pic
from tests.test_linked_answers import Server, linked_app, server  # noqa: F401 - fixtures


@pytest.mark.parametrize("send_newer", [True, False])
def test_a_rollback_can_leave_two_uncertain_messages(
    linked_app: FastAPI,  # noqa: F811
    tmux: FakeTmux,
    tmp_path: Path,
    server: Server,  # noqa: F811
    make_app: Callable[..., FastAPI],
    send_newer: bool,
) -> None:
    newer_id = uuid4().hex
    sid, folder = _linked(linked_app, tmux, tmp_path)
    directory = linked_app.state.directory
    server.failing = "/session/ses_a/prompt_async"
    directory.deliver_held()
    older = directory.get(sid).unsent
    server.failing = None
    server.sent.clear()
    directory._takes_message = lambda sid: True
    store = directory.held_store
    with store.db.connect() as conn:
        [row] = conn.execute("SELECT * FROM held_inputs WHERE id = ?", (older.id,)).fetchall()
        assert (row["automatic"], row["kind"], row["by_itself"]) == (0, None, None)
        body = SendInput.model_validate_json(row["body"])
        assert not body.images and len(body.attachments) == 1
        with pytest.raises(Conflict, match="no file 'pictures:"):
            directory.send_input(sid, body)  # the old reader's manual Send
        assert server.posts() == []
        # It rewrites all rows after an unrelated change. The other message fails on that daemon.
        conn.execute("DELETE FROM held_inputs")
        conn.execute(
            "INSERT INTO held_inputs (session_id, position, id, body, automatic) VALUES (?, 0, ?, ?, 0)",
            (sid, older.id, body.model_dump_json()),
        )
        newer = SendInput.model_validate({"text": "third", "images": [pic(TWO)]})
        conn.execute(
            "INSERT INTO held_input_sessions (session_id, login, unsent_id, unsent_at, unsent_body)"
            " VALUES (?, 0, ?, '2026-01-02T00:00:00+00:00', ?)",
            (sid, newer_id, newer.model_dump_json()),
        )

    for _ in range(2):
        directory = make_app().state.directory
        directory.local.linker = linked_app.state.sessions.linker
        directory._takes_message = lambda sid: True
        directory.deliver_held()
        assert directory.held(sid) == 0 and directory.get(sid).unsent.id == newer_id
        assert directory.get(sid).unsent.linked_retry is True
        with pytest.raises(NotFound):
            directory.resolve_unsent(sid, older.id, send=True)
        directory._keep_held(sid)  # the legacy copy is filed, both retries now use markers
        assert [u.id for u, _ in store.load()[sid].retries] == [newer_id, older.id]
        assert sorted(p.read_bytes() for p in folder.iterdir()) == [ONE, TWO]
        assert not server.posts()

    directory._takes_message = lambda sid: False
    with pytest.raises(Conflict):
        directory.resolve_unsent(sid, newer_id, send=True)
    assert not server.posts() and directory.get(sid).unsent.id == newer_id
    directory._takes_message = lambda sid: True
    directory.resolve_unsent(sid, newer_id, send=send_newer)
    assert directory.get(sid).unsent == older
    assert [p.read_bytes() for p in folder.iterdir()] == [ONE]
    with pytest.raises(NotFound):
        directory.resolve_unsent(sid, newer_id, send=True)
    directory.resolve_unsent(sid, older.id, send=not send_newer)
    [(_, sent)] = server.posts()
    assert pic(TWO if send_newer else ONE)["data"] in json.dumps(sent)
    assert directory.get(sid).unsent is None and sid not in store.load()
    assert list(folder.iterdir()) == []


def test_a_rollback_does_not_send_a_following_message_ahead_of_the_first(app: FastAPI, tmux: FakeTmux) -> None:
    session = Started(app, tmux, images=[pic(ONE)])
    directory = app.state.directory
    assert directory.send_or_hold(session.id, SendInput(text="next", enter=True))
    with directory.held_store.db.connect() as conn:
        rows = conn.execute("SELECT automatic, kind, by_itself FROM held_inputs ORDER BY position")
        assert [tuple(row) for row in rows] == [(0, "first_owner", 1), (0, None, 1)]
    assert all(item.deliver_after for _, item in directory.held_store.load()[session.id].items)


@pytest.mark.parametrize(
    "change",
    [
        {"pictures": []},
        {"pictures": ["../outside.png"]},
        {"pictures": ["a" * 64 + ".png"] * 5},
        {"attachments": [12]},
        {"uncertain_at": "2026-01-02T00:00:00"},
        {"uncertain_at": "2026-01-02T00:00:00+01:00"},
        {"extra": True},
    ],
)
def test_a_bad_marker_stops_cleanup_before_any_file_is_removed(
    change: dict[str, object], app: FastAPI, tmux: FakeTmux, make_app: Callable[..., FastAPI]
) -> None:
    session = Started(app, tmux, images=[pic(ONE)])
    with app.state.directory.held_store.db.connect() as conn:
        [row] = conn.execute("SELECT id, body FROM held_inputs WHERE session_id = ?", (session.id,)).fetchall()
        body = json.loads(row["body"])
        [entry] = body["attachments"]
        prefix = f"pictures:{row['id']}:v1:"
        marker = json.loads(entry.removeprefix(prefix))
        body["attachments"] = [prefix + json.dumps({**marker, **change})]
        conn.execute("UPDATE held_inputs SET body = ? WHERE session_id = ?", (json.dumps(body), session.id))
    with pytest.raises(ValueError):
        make_app()
    [file] = (app.state.settings.state_dir / "held").iterdir()
    assert file.read_bytes() == ONE


def test_two_failures_in_a_row_keep_both_retries_and_their_shared_picture(
    linked_app: FastAPI,  # noqa: F811
    tmux: FakeTmux,
    tmp_path: Path,
    server: Server,  # noqa: F811
) -> None:
    sid, folder = _linked(linked_app, tmux, tmp_path)
    directory = linked_app.state.directory
    _, second = directory._held[sid].values()
    second.body = directory.held_message(SendInput.model_validate({"text": "third", "images": [pic(ONE)]}))
    server.failing = "/session/ses_a/prompt_async"
    directory._takes_message = lambda sid: True
    directory.deliver_held()
    first = directory.get(sid).unsent
    directory.deliver_held()
    assert len(server.posts()) == 2 and directory.get(sid).unsent == first
    [(a, _), (b, _)] = directory.held_store.load()[sid].retries
    assert a.linked_retry is None and b.linked_retry is None
    assert first == a.model_copy(update={"linked_retry": True}) and b.id != a.id
    directory.resolve_unsent(sid, first.id, send=False)
    assert directory.get(sid).unsent == b.model_copy(update={"linked_retry": True})
    assert len(list(folder.iterdir())) == 1
    directory.forget_input(sid)
    assert not list(folder.iterdir()) and sid not in directory.held_store.load()
    assert len(server.posts()) == 2


@pytest.mark.parametrize("raw", ["pictures:v", "pictures:v1:{bad", "pictures:v2:anything", "another row", "mixed"])
def test_old_upload_ids_cannot_turn_into_markers_or_prevent_startup(
    raw: str, app: FastAPI, tmux: FakeTmux, make_app: Callable[..., FastAPI]
) -> None:
    from tests.test_held_pictures import Room, arrived

    room = Room(app, tmux)
    room.hold("before", ONE)
    room.hold("old")
    room.hold("after")
    first, old, _ = room.rows()
    if raw == "another row":
        [raw] = json.loads(first["body"])["attachments"]
    body = json.loads(old["body"])
    ids = [raw, "pictures:v1:invalid"] if raw == "mixed" else [raw]
    body["attachments"] = ids
    body["images"] = [pic(TWO)]
    with app.state.directory.held_store.db.connect() as conn:
        conn.execute("UPDATE held_inputs SET body = ? WHERE id = ?", (json.dumps(body), old["id"]))
    room.on(make_app())
    assert room.texts() == ["before", "old", "after"] and room.files() == [ONE]
    room.shows()
    room.shows()
    assert arrived(room.pane) == [ONE, "before", "after"]
    assert room.files() == [TWO] and room.texts() == ["old"]
    assert room.act("send").status_code == 409
    room.on(make_app())
    [(_, held)] = room.app.state.directory.held_store.load()[room.id].items
    assert held.body.attachments == tuple(ids) and held.body.unresolved
    assert room.act("cancel").status_code == 204 and room.files() == []


def test_a_future_marker_keeps_its_files(app: FastAPI, tmux: FakeTmux, make_app: Callable[..., FastAPI]) -> None:
    from tests.test_held_pictures import Room

    room = Room(app, tmux)
    room.hold("look", ONE)
    with app.state.directory.held_store.db.connect() as conn:
        conn.execute("UPDATE held_inputs SET body = replace(body, ':v1:', ':v2:')")
    with pytest.raises(ValueError, match="unknown or misplaced"):
        make_app()
    assert room.files() == [ONE] and len(room.rows()) == 1
