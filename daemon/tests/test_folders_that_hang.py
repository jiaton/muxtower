"""A folder that does not answer (a drive that is gone, a window macOS waits on) holds up neither the Archived list, nor
a start from it, nor an agent's hook: `CheckoutCache.gone`, `infra/where.py`, `writes/tracker.py`."""

import asyncio
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict, Invalid
from muxtower.hooks.events import SESSION_HEADER
from muxtower.infra import bounded
from muxtower.infra import where as where_module
from muxtower.infra.where import where
from muxtower.sessions.models import CreateSession
from muxtower.teams import checkout as module
from muxtower.teams.checkout import CheckoutCache
from muxtower.teams.ports import Checkout
from muxtower.writes.tracker import WriteTracker

SHOP = Checkout("shop", "git root", "/srv/shop", "main", "/srv/shop")
GONE = Checkout("shop", "folder", gone=True)
UNREAD = Checkout("shop", "folder", known=False)


def _until(true: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not true():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def test_gone_is_as_listed_or_as_it_is_now() -> None:
    answers = {"/srv/shop": SHOP}
    cache = CheckoutCache(lambda cwd: answers[cwd])
    told: list[None] = []
    cache.changed = lambda: told.append(None)
    assert not cache.gone("/srv/shop")
    answers["/srv/shop"] = GONE
    assert not cache.gone("/srv/shop")  # as last read
    assert cache.gone("/srv/shop", True)
    _until(lambda: len(told) == 1)
    assert cache.gone("/srv/shop")
    assert cache.gone("") and cache.gone("shop")  # no folder at all


def test_not_known_is_not_gone() -> None:
    cache = CheckoutCache(lambda _: UNREAD)
    assert not cache.gone("/srv/shop") and not cache.gone("/srv/shop", True)


def test_many_answers_after_a_list_are_told_together() -> None:
    cache = CheckoutCache(lambda _: time.sleep(0.02) or SHOP)
    told: list[None] = []
    cache.changed = lambda: told.append(None)
    with cache.listing():
        cache._listing.until = 0.0  # its second is over
        assert not any(cache.listed(f"/srv/{i}").known for i in range(40))
    _until(lambda: not cache._reading)
    _until(lambda: 1 <= len(told) <= 3 and not cache._untold)


def _archived(app: FastAPI, folder: Path) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    made = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(folder), name="api"))
    record = app.state.sessions.repo.get(made.id)
    record.agent_id = "0f0e0d0c-0000-4000-8000-00000000abcd"
    app.state.sessions.repo.upsert(record)
    app.state.archiver.archive(made.id)
    return str(made.id)


@pytest.fixture
def transcript(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "claude"
    (home / "projects" / "-w").mkdir(parents=True)
    (home / "sessions").mkdir()
    (home / "projects" / "-w" / "0f0e0d0c-0000-4000-8000-00000000abcd.jsonl").write_text(
        '{"type": "user", "message": {"role": "user", "content": "hi"}}\n'
    )
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))


@pytest.mark.usefixtures("transcript")
def test_an_archived_session_is_offered_while_its_folder_does_not_answer(app: FastAPI, tmp_path: Path) -> None:
    sid = _archived(app, tmp_path / "shop")
    checkouts = app.state.teams.checkouts
    checkouts._known.clear()
    checkouts.read = lambda _: UNREAD

    def listed() -> object:
        return next(s for s in app.state.directory.list() if s.id == sid).resume_blocked

    assert listed() is None
    assert app.state.recovery.resume(sid).id == sid  # the start says, not this


@pytest.mark.usefixtures("transcript")
def test_a_start_looks_whether_the_folder_is_gone_now(app: FastAPI, tmp_path: Path) -> None:
    sid = _archived(app, tmp_path / "shop")
    assert next(s for s in app.state.directory.list() if s.id == sid).resume_blocked is None
    (tmp_path / "shop").rmdir()
    with pytest.raises(Conflict, match="is gone"):
        app.state.recovery.resume(sid)
    with pytest.raises(Invalid, match="not a directory"):
        app.state.recovery.resume(sid, str(tmp_path / "nor-this"))


def test_where_follows_links_and_finds_the_nearest_folder(tmp_path: Path) -> None:
    (tmp_path / "shop").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "shop")
    real = tmp_path.resolve() / "shop"
    link = tmp_path / "link"
    assert where([str(link / "a.py"), str(link / "new" / "er" / "a.py")]) == [
        (str(real / "a.py"), str(real)),
        (str(real / "new" / "er" / "a.py"), str(real)),
    ]


@pytest.mark.skipif(os.geteuid() == 0, reason="root is let in everywhere")
def test_where_is_not_told_of_a_folder_it_is_not_let_into(tmp_path: Path) -> None:
    (tmp_path / "shut" / "in").mkdir(parents=True)
    (tmp_path / "shut").chmod(0)
    try:
        with pytest.raises(bounded.Unread):
            where([str(tmp_path / "shut" / "in" / "a.py")])
    finally:
        (tmp_path / "shut").chmod(0o755)


def test_a_hook_waits_once_for_a_folder_that_hangs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hanging = tmp_path / "python"
    hanging.write_text(f"#!/bin/sh\necho >> {tmp_path}/log\nexec sleep 30\n")
    hanging.chmod(0o755)
    monkeypatch.setattr(where_module.sys, "executable", str(hanging))
    monkeypatch.setattr(bounded, "SECONDS", 0.5)
    writes = WriteTracker(lambda: 30, CheckoutCache(lambda _: SHOP))
    began = time.monotonic()
    for name in ("a.py", "b.py", "c.py"):
        writes.record("s", "Edit", {"file_path": f"/srv/shop/{name}"}, "/srv/shop")
    assert time.monotonic() - began < 5
    assert (tmp_path / "log").read_text() == "\n" and writes.writers() == []
    monkeypatch.undo()
    later = time.monotonic() + 60
    monkeypatch.setattr(module.time, "monotonic", lambda: later)
    writes.record("s", "Edit", {"file_path": "/srv/shop/a.py"}, "/srv/shop")
    assert writes.writers() == ["s"]  # asked again after a while


def test_the_agent_has_its_answer_before_its_write_is_looked_up(app: FastAPI, tmp_path: Path) -> None:
    order: list[str] = []
    app.state.writes.record = lambda *_: order.append("looked up") or True
    made = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="a"))
    token = next(iter(app.state.sessions.tmux.panes.values())).env["MUXTOWER_HOOK_TOKEN"]
    body = {"hook_event_name": "PostToolUse", "session_id": "x", "cwd": str(tmp_path),
            "tool_name": "Edit", "tool_input": {"file_path": "a.py"}}  # fmt: skip
    headers = [(b"authorization", f"Bearer {token}".encode()), (SESSION_HEADER.lower().encode(), made.id.encode()),
               (b"content-type", b"application/json"), (b"host", b"127.0.0.1")]  # fmt: skip
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": "/v1/hooks/claude-code", "raw_path": b"/v1/hooks/claude-code", "query_string": b"",
             "headers": headers, "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 80)}  # fmt: skip
    given = [{"type": "http.request", "body": json.dumps(body).encode(), "more_body": False}]

    async def receive() -> dict[str, object]:
        return given.pop() if given else await asyncio.sleep(10, {"type": "http.disconnect"})

    async def send(message: dict[str, object]) -> None:
        if message["type"] == "http.response.start":
            assert message["status"] == 200
        elif not message.get("more_body"):
            order.append("answered")

    asyncio.run(app(scope, receive, send))
    assert order == ["answered", "looked up"]


def test_hundreds_of_folders_are_read_by_a_few_threads() -> None:
    release, readers = threading.Event(), set[int]()

    def read(_: str) -> Checkout:
        readers.add(threading.get_ident())
        release.wait(20)
        return SHOP

    cache = CheckoutCache(read)
    before = threading.active_count()
    asked = threading.Thread(target=cache.get, args=("/srv/399",))  # somebody waits for this one: it is next
    try:
        with cache.listing():
            for i in range(400):
                cache.listed(f"/srv/{i}")
        assert threading.active_count() <= before + module.AT_ONCE
        _until(lambda: len(readers) == module.AT_ONCE)
        asked.start()
        _until(lambda: cache._queue[0] == "/srv/399")
    finally:
        release.set()
    asked.join(10)
    _until(lambda: not cache._reading and cache._readers == 0)
    assert len(cache._known) == 400


def test_two_that_do_not_end_in_one_folder_are_both_waited_for() -> None:
    first, second = (subprocess.Popen(["sleep", "30"], stdout=subprocess.PIPE) for _ in range(2))  # noqa: S603, S607
    bounded._stuck["/srv/shop"] = [first, second]
    try:
        for process, left in ((first, True), (second, False)):
            process.kill()
            bounded._reap("/srv/shop", process)
            assert ("/srv/shop" in bounded._stuck) is left
    finally:
        bounded._stuck.pop("/srv/shop", None)
