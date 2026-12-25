"""Git that does not answer in a session's folder (a disk that hangs, a window macOS waits on) holds nothing else up,
and is not taken for "no repository" (`teams/checkout.py`). A made-up `git` on PATH stands in for it."""

import asyncio
import os
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from muxtower.errors import Unavailable
from muxtower.infra import bounded
from muxtower.infra.bus import EventBus
from muxtower.nodes.api import NodeApi
from muxtower.sessions.models import CreateSession
from muxtower.teams import checkout as module
from muxtower.teams import placing
from muxtower.teams.checkout import CheckoutCache, checkout
from muxtower.teams.placing import place_new, unplaced
from muxtower.teams.ports import Checkout
from muxtower.teams.remote_places import HERE, RemotePlaces

SHOP = Checkout("acme/shop", "git remote", "/srv/shop", "main", "/srv/shop", "acme/shop")
UNREAD = Checkout("shop", "folder", known=False)


class HangingGit:
    """A `git` that, in a folder with "held" in its path, ignores SIGTERM and says nothing while `holds`; elsewhere,
    and once let go, every folder is in acme/shop. Each start is a line of `log`."""

    def __init__(self, tmp_path: Path) -> None:
        self.holding, self.log = tmp_path / "holding", tmp_path / "log"
        self.holding.touch()
        (tmp_path / "bin").mkdir()
        self.command = tmp_path / "bin" / "git"
        self.answer("https://example.com/acme/shop.git")

    def answer(self, url: str, held_when: str = "*held*") -> None:
        self.command.write_text(
            "#!/bin/sh\ntrap '' TERM\n"
            f'echo "$$ $*" >> {self.log}\n'
            f'case "$*" in {held_when}) [ -e {self.holding} ] && exec sleep 30;; esac\n'
            f'case "$*" in *rev-parse*) printf "/srv/shop\\n/srv/shop/.git\\nmain\\n";; *) echo {url};; esac\n'
        )
        self.command.chmod(0o755)

    def let_go(self) -> None:
        self.holding.unlink()

    def started(self) -> list[int]:
        return [int(line.split()[0]) for line in self.log.read_text().splitlines()] if self.log.exists() else []


@pytest.fixture
def git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[HangingGit]:
    fake = HangingGit(tmp_path)
    monkeypatch.setenv("PATH", f"{fake.command.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(bounded, "SECONDS", 1.0)
    monkeypatch.setattr(bounded, "_stuck", {})
    yield fake


def _until(true: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not true():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def test_git_that_hangs_is_killed_and_nothing_is_known(git: HangingGit) -> None:
    assert checkout("/srv/held/shop") == UNREAD
    (pid,) = git.started()
    with pytest.raises(ProcessLookupError):  # gone, and reaped
        os.kill(pid, 0)
    git.let_go()
    assert checkout("/srv/held/shop") == SHOP


def test_no_repository_is_an_answer(tmp_path: Path) -> None:
    assert checkout(str(tmp_path / "gone")) == Checkout("gone", "folder", gone=True)
    assert checkout(str(tmp_path)) == Checkout(tmp_path.name, "folder")
    assert checkout("/srv/a\0b").known


def test_a_remote_that_is_not_told_leaves_all_unknown(git: HangingGit) -> None:
    """Else the repository's folder name would be kept as its project."""
    git.answer("https://example.com/acme/shop.git", held_when="*remote.origin.url*")
    assert checkout("/srv/shop") == UNREAD


def _unkillable(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """Killing a git does nothing, as for one that waits on a dead disk. Returns what ends those left."""
    kill = subprocess.Popen.kill
    monkeypatch.setattr(subprocess.Popen, "kill", lambda _: None)

    def end() -> None:
        for process in [p for stuck in list(bounded._stuck.values()) for p in stuck]:
            kill(process)
        _until(lambda: not bounded._stuck)

    return end


def test_a_git_no_kill_ends_is_left_and_none_is_added(git: HangingGit, monkeypatch: pytest.MonkeyPatch) -> None:
    end = _unkillable(monkeypatch)
    began = time.monotonic()
    assert checkout("/srv/held/shop") == UNREAD
    assert time.monotonic() - began < 10  # it sleeps for 30 s: not waited for
    assert checkout("/srv/held/shop") == UNREAD
    assert len(git.started()) == 1
    assert checkout("/srv/shop") == SHOP  # other folders are read
    git.let_go()
    end()  # reaped by itself
    assert checkout("/srv/held/shop") == SHOP


@pytest.mark.parametrize(("said", "known"), [
    ("fatal: cannot change to '/srv/shop': Permission denied", False),
    ("fatal: unable to access '.git/config': Operation not permitted", False),
    ("fatal: detected something else in '/srv/Permission denied' there", True),
    ("fatal: not a git repository (or any of the parent directories): .git", True),
])  # fmt: skip
def test_a_folder_git_is_not_let_into_is_not_known(git: HangingGit, said: str, known: bool) -> None:
    git.command.write_text(f'#!/bin/sh\n[ "$LC_ALL" = C ] && echo "{said}" >&2\nexit 128\n')
    assert checkout("/srv/shop") == Checkout("shop", "folder", known=known)


@pytest.mark.skipif(os.geteuid() == 0, reason="root is let in everywhere")
def test_real_git_says_it_was_not_let_in(tmp_path: Path) -> None:
    folder = tmp_path / "shut"
    folder.mkdir(mode=0)
    try:
        assert not checkout(str(folder)).known
    finally:
        folder.chmod(0o755)


@pytest.mark.parametrize("folder", ["", "shop", "~/shop", "."])
def test_a_folder_not_given_in_full_never_reaches_git(git: HangingGit, folder: str) -> None:
    found = checkout(folder)
    assert (found.source, found.repo, found.known, git.started()) == ("folder", None, True, [])


class Reads:
    """A made-up read per folder: its answer now, or held until `release`."""

    def __init__(self) -> None:
        self.answer = SHOP
        self.held: set[str] = set()
        self.release = threading.Event()
        self.begun: list[str] = []
        self.now = self.most = 0
        self._lock = threading.Lock()

    def __call__(self, cwd: str) -> Checkout:
        with self._lock:
            self.begun.append(cwd)
            self.now += 1
            self.most = max(self.most, self.now)
        if cwd in self.held:
            self.release.wait(20)
        with self._lock:
            self.now -= 1
        return self.answer


def test_one_read_per_folder_at_a_time() -> None:
    reads = Reads()
    reads.held = {"/srv/shop"}
    cache = CheckoutCache(reads)
    found: list[Checkout] = []
    asking = [threading.Thread(target=lambda: found.append(cache.get("/srv/shop"))) for _ in range(8)]
    for thread in asking:
        thread.start()
    _until(lambda: bool(reads.begun))
    reads.release.set()
    for thread in asking:
        thread.join(10)
    assert (found, reads.begun) == ([SHOP] * 8, ["/srv/shop"])


def test_a_list_waits_a_second_in_all_and_only_once() -> None:
    reads = Reads()
    folders = [f"/srv/{i}" for i in range(12)]
    reads.held = set(folders)
    cache = CheckoutCache(reads)
    told = threading.Event()
    cache.changed = told.set

    def one_list() -> tuple[float, set[bool]]:
        began = time.monotonic()
        with cache.listing():
            known = {cache.listed(folder).known for folder in folders}
        return time.monotonic() - began, known

    took, known = one_list()
    assert module.LIST_SECONDS <= took < 2 * module.LIST_SECONDS and known == {False}
    took, known = one_list()
    assert took < module.LIST_SECONDS / 2 and known == {False}  # none is waited for again
    _until(lambda: len(reads.begun) == module.AT_ONCE)  # the first list only just asked for the others
    assert not told.is_set()
    reads.release.set()
    assert told.wait(10)  # what was listed without its answer is listed anew
    _until(lambda: one_list()[1] == {True})
    assert sorted(reads.begun) == sorted(folders) and reads.most <= module.AT_ONCE


def test_a_list_gives_the_last_answer_while_a_new_one_is_read() -> None:
    reads = Reads()
    cache = CheckoutCache(reads, seconds=0.0)
    changes: list[Checkout] = []
    cache.changed = lambda: changes.append(cache._known["/srv/shop"].found)
    assert cache.get("/srv/shop") == SHOP
    reads.held = {"/srv/shop"}
    began = time.monotonic()
    assert cache.listed("/srv/shop") == SHOP
    assert time.monotonic() - began < module.LIST_SECONDS / 2
    assert changes == []
    moved = reads.answer = replace(SHOP, branch="next")
    reads.release.set()
    _until(lambda: changes == [moved])


def test_a_branch_outlives_a_git_that_stops_answering(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "RETRY_SECONDS", 0.0)
    reads = Reads()
    cache = CheckoutCache(reads, seconds=0.0)
    told: list[None] = []
    cache.changed = lambda: told.append(None)
    assert cache.get("/srv/shop") == SHOP
    reads.answer = UNREAD
    assert cache.get("/srv/shop") == SHOP
    reads.held = {"/srv/shop"}  # from now on it is waited for by nobody
    began = time.monotonic()
    assert cache.get("/srv/shop") == cache.listed("/srv/shop") == SHOP
    assert time.monotonic() - began < 1 and not told
    reads.release.set()


def test_a_folder_that_fails_is_asked_later_and_later(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    clock = type("Clock", (), {"monotonic": staticmethod(lambda: now[0])})
    monkeypatch.setattr(module, "time", clock)
    reads = Reads()
    reads.answer = UNREAD
    cache = CheckoutCache(reads)
    waits = []
    for n in range(1, 9):
        cache.get("/srv/shop")
        _until(lambda n=n: "/srv/shop" not in cache._reading and cache._known["/srv/shop"].failures == n)  # type: ignore[misc]
        waits.append(cache._known["/srv/shop"].due - now[0])
        now[0] += waits[-1] - 1
        cache.get("/srv/shop")
        assert len(reads.begun) == n  # not yet
        now[0] += 1
    assert waits == [30, 60, 120, 240, 480, 600, 600, 600]


def test_a_read_that_breaks_is_not_known_and_keeps_none_out(caplog: pytest.LogCaptureFixture) -> None:
    def read(_: str) -> Checkout:
        raise RuntimeError("made up")

    cache = CheckoutCache(read)
    assert not cache.get("/srv/shop").known
    assert cache._reading == {} and "made up" in caplog.text


def test_a_first_look_git_does_not_answer_keeps_no_project(
    make_app: Callable[..., FastAPI], git: HangingGit, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "RETRY_SECONDS", 0.0)
    app = make_app()
    teams = app.state.teams
    folder = tmp_path / "held" / "notes"
    folder.mkdir(parents=True)
    session = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(folder), name="a"))
    assert place_new(teams) == 0 and unplaced(teams)
    member = teams.find(session.id)
    assert (member.project, member.project_source, member.checkout) == ("notes", "folder", None)
    assert _project(app, session.id) == (None, False, None)
    assert teams.derived(app.state.directory.get(session.id)) is None  # not known, never guessed
    git.let_go()
    _until(lambda: place_new(teams) == 1)
    assert not unplaced(teams)
    assert _project(app, session.id) == ("acme/shop", True, "git remote")


def _project(app: FastAPI, session_id: str) -> tuple[str | None, bool, str | None]:
    kept = app.state.teams.kept(session_id)
    return (kept.project, kept.project_auto, kept.project_source) if kept else (None, False, None)


def test_a_session_started_in_a_project_while_git_hangs(
    make_app: Callable[..., FastAPI], git: HangingGit, tmp_path: Path
) -> None:
    """Its folder may work out that very project: it is not set on purpose then, nor is a folder's name kept."""
    app = make_app()
    teams = app.state.teams

    def start(*parts: str) -> str:
        folder = tmp_path.joinpath(*parts)
        folder.mkdir(parents=True, exist_ok=True)
        return str(app.state.sessions.create(CreateSession(runtime="claude", cwd=str(folder), name="a")).id)

    teams.find(start("work"))  # git answers there: acme/shop
    same, own, other = start("held", "a"), start("held", "notes"), start("held", "b")
    assert teams.join(same, "acme/shop").project == "acme/shop"
    assert _project(app, same) == ("acme/shop", True, "git remote")
    assert teams.join(own, "notes").project == "notes"
    assert _project(app, own) == (None, False, None)
    assert teams.join(other, "Launch").project == "Launch"
    assert _project(app, other) == ("Launch", False, None)


def test_a_node_says_that_git_did_not_answer(app: FastAPI, git: HangingGit, monkeypatch: pytest.MonkeyPatch) -> None:
    """None would be "in no repository", which the hub keeps."""
    monkeypatch.setattr(module, "RETRY_SECONDS", 0.0)
    api = NodeApi.__new__(NodeApi)
    api.directory = app.state.directory
    with pytest.raises(Unavailable):
        api.place("/srv/held/shop")
    git.let_go()

    def answered() -> bool:
        try:
            return api.place("/srv/held/shop") == {"project": "acme/shop", "source": "git remote"}
        except Unavailable:
            return False

    _until(answered)


async def test_the_hub_asks_its_own_git_again(app: FastAPI, git: HangingGit) -> None:
    places = RemotePlaces(app.state.teams, app.state.nodes)
    key = (HERE, "/srv/held/shop")
    await places._ask(key)
    assert key in places._missed and key not in places._known


async def test_lists_and_health_answer_while_git_hangs(
    app: FastAPI, auth: dict[str, str], git: HangingGit, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not even a kill ends it, in any of six folders, with more lists asked for than there are threads."""
    end = _unkillable(monkeypatch)
    for i in range(6):
        folder = tmp_path / "held" / str(i)
        folder.mkdir(parents=True)
        app.state.sessions.create(CreateSession(runtime="claude", cwd=str(folder), name=f"s{i}"))
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1", timeout=30) as client:
        async with asyncio.timeout(10):  # each git sleeps for 30 s
            began = time.monotonic()
            lists = [client.get("/v1/sessions", headers=auth) for _ in range(50)]
            answers = await asyncio.gather(*lists, client.get("/v1/health"))
            took = time.monotonic() - began
    assert {a.status_code for a in answers} == {200}
    assert len(answers[0].json()) == 6
    assert took < 5, took  # one wait of a second, not one per folder or list
    _until(lambda: not app.state.teams.checkouts._reading)
    assert len(git.started()) == 6
    end()


async def test_a_session_not_placed_is_tried_again_without_a_change(
    make_app: Callable[..., FastAPI], git: HangingGit, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "RETRY_SECONDS", 0.0)
    monkeypatch.setattr(placing, "RETRY_SECONDS", 0.1)
    app = make_app()
    folder = tmp_path / "held" / "notes"
    folder.mkdir(parents=True)
    session = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(folder), name="a"))
    loop = asyncio.create_task(placing.run_loop(app.state.teams, EventBus()))  # nothing is published on it
    try:
        await asyncio.sleep(1.5)
        assert _project(app, session.id) == (None, False, None)
        git.let_go()
        async with asyncio.timeout(10):
            while _project(app, session.id)[0] is None:
                await asyncio.sleep(0.05)
    finally:
        loop.cancel()
    assert _project(app, session.id) == ("acme/shop", True, "git remote")
