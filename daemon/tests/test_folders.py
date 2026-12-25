"""Folders offered as a path is typed (`folders/`): what matches, the bounds, and that a drive that hangs holds
neither the daemon nor a thread of it."""

import asyncio
import json
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.folders import child
from muxtower.folders.lister import COMMAND, FolderLister
from muxtower.infra import mac_folders
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import METHOD_SINCE, PROTOCOL, Hello
from muxtower.nodes.session import LinkSession

HANGS = (sys.executable, "-I", "-S", "-c", "import time; time.sleep(60)")


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "home"
    for name in ("code/shop/deep", "code/Shell", "code/api", "code/.cache", "Documents/plans"):
        (folder / name).mkdir(parents=True)
    (folder / "code/shopping-list").write_text("a file")
    monkeypatch.setenv("HOME", str(folder))
    return folder


def test_it_lists_one_level_of_folders_by_name(home: Path) -> None:
    code = f"{home}/code"
    assert child.matching("~/code/") == [f"{code}/api", f"{code}/Shell", f"{code}/shop"]
    assert child.matching("~/code/sh") == [f"{code}/Shell", f"{code}/shop"]  # any case, and no file
    assert child.matching(f"{code}/SHO") == [f"{code}/shop"]
    assert child.matching("~/code") == [code]
    assert child.matching("~") == [code, f"{home}/Documents"]
    assert child.matching("~/Documents/") == [f"{home}/Documents/plans"]  # as any other, macOS's too


GUARDED = ("Documents", "Desktop", "Downloads", "Library/Mobile Documents")


@pytest.fixture
def looked_at(home: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A made-up Mac's home, and every folder opened and path looked up in it, links followed."""
    for name in ("Desktop/art", "Downloads/zips", "Library/Mobile Documents/com~apple~CloudDocs/cloud", "Library/Logs"):
        (home / name).mkdir(parents=True)
    (home / "Documents/letter").write_text("a file")
    for link, target in {
        "docs": "Documents",
        "plans": f"{home}/documents/plans" if sys.platform == "darwin" else f"{home}/Documents/plans",
        "letter": "docs/letter",  # through another link
        "cloud": "code/../Library/Mobile Documents/com~apple~CloudDocs/cloud",
        "shop": "code/shop",
        "list": "code/shopping-list",
        "loop": "loop",
        "Documents/mine": "plans",
        "Documents/lost": "nowhere",
        "Documents/art": "../Desktop/art",
    }.items():
        (home / link).symlink_to(target)
    seen: list[str] = []
    scandir, readlink = os.scandir, os.readlink

    class Entry:
        def __init__(self, entry: os.DirEntry[str]) -> None:
            self.name, self.path, self.is_symlink, self._entry = entry.name, entry.path, entry.is_symlink, entry

        def is_dir(self) -> bool:
            if self._entry.is_symlink():
                seen.append(os.path.realpath(self.path))
            return self._entry.is_dir()

    class Entries:
        def __init__(self, path: str) -> None:
            seen.append(os.path.realpath(path))
            self._entries = scandir(path)

        def __enter__(self) -> Any:
            return (Entry(entry) for entry in self._entries)

        def __exit__(self, *_: object) -> None:
            self._entries.close()

    def read(path: str) -> str:
        seen.append(os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path)))
        return readlink(path)

    monkeypatch.setattr(child, "os", SimpleNamespace(**{**vars(os), "scandir": Entries, "readlink": read}))
    return seen


def _inside(home: Path, seen: list[str]) -> set[str]:
    """The guarded folders something was looked at in."""
    real = os.path.realpath(home)
    opened = {name for name in GUARDED if f"{real}/{name}" in seen}
    return opened | {name for name in GUARDED if any(path.startswith(f"{real}/{name}/") for path in seen)}


@pytest.mark.parametrize(
    "typed", ["~", "~/", "~/D", "~/Documents", "~/documents", "~/Library/", "~/Library/Mobile Documents"]
)
def test_on_a_mac_the_guarded_folders_are_named_and_not_looked_into(
    home: Path, looked_at: list[str], typed: str
) -> None:
    found = child.matching(typed, GUARDED)
    if typed.startswith("~/Library"):
        assert f"{home}/Library/Mobile Documents" in found
    else:
        assert f"{home}/Documents" in found
    # A link's own name is all that is read of it; `docs` is one to Documents itself.
    assert _inside(home, looked_at) == set()


def test_on_a_mac_a_link_into_a_guarded_folder_is_offered_and_not_followed(home: Path, looked_at: list[str]) -> None:
    names = ["cloud", "code", "Desktop", "docs", "Documents", "Downloads", "letter", "Library", "plans", "shop"]
    assert child.matching("~/", GUARDED) == [f"{home}/{name}" for name in names]  # no file, no loop: those it can tell
    assert _inside(home, looked_at) == set()


@pytest.mark.parametrize(
    ("typed", "found", "inside"),
    [
        ("~/Documents/", ["art", "mine", "plans"], "Documents"),  # `art` leads into Desktop, `lost` nowhere
        ("~/Documents/pl", ["plans"], "Documents"),
        ("~/docs/", ["art", "mine", "plans"], "Documents"),  # typed into, by another name
        ("~/Desktop/", ["art"], "Desktop"),
        ("~/Downloads/", ["zips"], "Downloads"),
        ("~/Library/Mobile Documents/", ["com~apple~CloudDocs"], "Library/Mobile Documents"),
        ("~/Library/Mobile Documents/com~apple~CloudDocs/", ["cloud"], "Library/Mobile Documents"),
    ],
)
def test_on_a_mac_typing_into_a_guarded_folder_reads_it_alone(
    home: Path, looked_at: list[str], typed: str, found: list[str], inside: str
) -> None:
    parent = os.path.dirname(os.path.expanduser(typed))
    assert child.matching(typed, GUARDED) == [f"{parent}/{name}" for name in found]
    assert _inside(home, looked_at) == {inside}


def test_off_a_mac_a_link_is_followed_as_ever(home: Path, looked_at: list[str]) -> None:
    found = child.matching("~/")
    assert f"{home}/plans" in found and f"{home}/letter" not in found
    assert _inside(home, looked_at) == {"Documents", "Library/Mobile Documents"}


@pytest.mark.parametrize("mac", [True, False])
async def test_the_listing_is_told_the_guarded_folders_on_a_mac_only(
    home: Path, monkeypatch: pytest.MonkeyPatch, mac: bool
) -> None:
    (home / "Documents/letter").write_text("a file")
    (home / "letter").symlink_to("Documents/letter")
    monkeypatch.setattr(mac_folders.sys, "platform", "darwin" if mac else "linux")
    lister = FolderLister(seconds=20)
    assert tuple(lister._command) == (*COMMAND, *(GUARDED if mac else ()))
    assert await lister.list("~/l") == ([f"{home}/letter"] if mac else [])


def test_hidden_ones_only_once_a_dot_is_typed(home: Path) -> None:
    assert child.matching("~/code/.") == [f"{home}/code/.cache"]
    assert child.matching("~/code/.c") == [f"{home}/code/.cache"]


def test_links_and_names_that_cannot_be_typed(home: Path) -> None:
    odd = home / "odd"
    odd.mkdir()
    (odd / "linked").symlink_to(home / "code")
    (odd / "broken").symlink_to(home / "nowhere")
    (odd / "two words é").mkdir()
    (odd / "new\nline").mkdir()
    if sys.platform != "darwin":  # which takes no such name
        os.mkdir(os.fsencode(odd) + b"/bytes\xff")
    assert child.matching("~/odd/") == [f"{odd}/linked", f"{odd}/two words é"]


def test_an_accent_matches_however_either_side_writes_it(home: Path) -> None:
    composed, decomposed = "caf\u00e9", "cafe\u0301"  # as typed, and as macOS may keep it
    (home / "menus" / decomposed).mkdir(parents=True)
    kept = os.listdir(home / "menus")[0]
    for typed in (composed, decomposed, composed.upper()):
        assert child.matching(f"~/menus/{typed}") == [f"{home}/menus/{kept}"]


def test_nothing_for_what_is_not_there_or_not_given_in_full(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(home)
    for typed in ("", "code", "./code/", "~/no/such/", "~/code/shopping-list/", "~/a\0b", "~nobody-by-this-name/"):
        assert child.matching(typed) == []


@pytest.mark.parametrize("refusal", [PermissionError(1, "Operation not permitted"), PermissionError(13, "denied")])
def test_a_folder_the_system_refuses_is_empty(
    home: Path, monkeypatch: pytest.MonkeyPatch, refusal: PermissionError
) -> None:
    def refused(_: str) -> None:
        raise refusal  # EPERM: macOS, for a folder it guards

    monkeypatch.setattr(child.os, "scandir", refused)
    assert child.matching("~/Documents/") == []


def test_it_reads_and_offers_only_so_many(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    many = home / "many"
    for n in range(40):
        (many / f"d{n:02}").mkdir(parents=True)
    assert child.matching("~/many/") == [f"{many}/d{n:02}" for n in range(30)]
    monkeypatch.setattr(child, "MAX_READ", 10)
    assert len(child.matching("~/many/")) == 10


async def test_the_listing_is_a_process_with_nothing_of_the_daemons(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert await FolderLister(seconds=20).list("~/code/sh") == [f"{home}/code/Shell", f"{home}/code/shop"]
    monkeypatch.setenv("MADE_UP_SECRET", "x")
    says = "import json, os, sys; json.dump([*os.environ, os.getcwd()], sys.stdout)"
    seen = await FolderLister((sys.executable, "-I", "-S", "-c", says), seconds=20).list("~/")
    assert "MADE_UP_SECRET" not in seen and "HOME" in seen and seen[-1] == "/"


@pytest.mark.parametrize("says", ["print('no json')", "raise SystemExit(1)"])
async def test_a_listing_that_fails_is_empty_and_the_next_one_runs(says: str) -> None:
    lister = FolderLister((sys.executable, "-I", "-S", "-c", says), seconds=20)
    assert await lister.list("/") == [] and await lister.list("/") == []
    assert await FolderLister(("/no/such/program",)).list("/") == []


async def test_one_that_hangs_is_killed_and_holds_neither_the_loop_nor_a_thread(home: Path) -> None:
    lister = FolderLister(HANGS, seconds=0.5)
    before, beats = set(threading.enumerate()), 0

    async def beat() -> None:
        nonlocal beats
        while True:
            await asyncio.sleep(0.01)
            beats += 1

    beating = asyncio.create_task(beat())
    start = time.monotonic()
    assert await asyncio.gather(*(lister.list("/") for _ in range(20))) == [[]] * 20  # one runs, the others wait
    assert time.monotonic() - start < 5
    assert beats > 5  # others were served meanwhile
    # asyncio may itself wait for a child in a thread, which ends a moment after the child does.
    new = [t.name for t in threading.enumerate() if t not in before and not t.name.startswith("asyncio-waitpid-")]
    assert new == []
    beating.cancel()
    await asyncio.gather(*lister._ending)
    lister._command, lister._seconds = FolderLister()._command, 20
    assert await lister.list("~/code/a") == [f"{home}/code/api"]  # and it works again


async def test_while_one_cannot_be_killed_nothing_more_is_started(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[asyncio.subprocess.Process] = []
    real = asyncio.create_subprocess_exec

    async def start(*args: Any, **kwargs: Any) -> asyncio.subprocess.Process:
        process = await real(*args, **kwargs)
        started.append(process)
        process.stop = process.kill  # type: ignore[attr-defined]
        process.kill = lambda: None  # type: ignore[method-assign] - held by its drive: a kill does nothing yet
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
    lister = FolderLister(HANGS, seconds=0.3)
    assert await lister.list("/") == []
    before = time.monotonic()
    assert [await lister.list("/") for _ in range(50)] == [[]] * 50
    assert time.monotonic() - before < 0.3 and len(started) == 1  # at once, none of them waited its turn
    started[0].stop()  # type: ignore[attr-defined] - the drive is back
    await asyncio.gather(*lister._ending)
    assert await lister.list("/") == [] and len(started) == 2
    started[1].stop()  # type: ignore[attr-defined]
    await asyncio.gather(*lister._ending)


async def test_one_whose_asker_went_away_is_ended_too() -> None:
    lister = FolderLister(HANGS, seconds=30)
    asking = asyncio.create_task(lister.list("/"))
    while not lister._turn.locked():
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.3)
    asking.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asking
    await asyncio.gather(*lister._ending)
    assert not lister._turn.locked() and not lister._overdue


def test_a_device_gets_them_and_the_command_does_not(
    app: FastAPI, client: TestClient, auth: dict[str, str], home: Path
) -> None:
    app.state.folders._seconds = 20
    asked = {"typed": "~/code/sh"}
    answer = client.post("/v1/folders", json=asked, headers=auth)
    assert answer.json() == {"folders": [f"{home}/code/Shell", f"{home}/code/shop"]}
    cli = {"Authorization": f"Bearer {app.state.tokens.extra[CLI_TOKEN_NAME]}"}
    assert client.post("/v1/folders", json=asked, headers=cli).status_code == 409
    assert client.post("/v1/folders", json=asked).status_code == 401
    assert client.post("/v1/folders", json={"typed": "/" * 5000}, headers=auth).status_code == 422
    assert client.post("/v1/folders", json={**asked, "node": "no-such"}, headers=auth).json() == {"folders": []}


@pytest.mark.parametrize("protocol", [PROTOCOL, METHOD_SINCE["list_folders"] - 1])
async def test_a_node_is_asked_for_its_own_and_an_older_one_is_not(
    app: FastAPI, auth: dict[str, str], protocol: int
) -> None:
    asked: list[dict[str, Any]] = []
    replies: list[dict[str, Any]] = [{"result": ["/Users/dev/code"]}, {"error": {"status": 502, "message": "gone"}}]

    async def send(frame: str) -> None:
        request = json.loads(frame)
        asked.append(request)
        link.answered({"id": request["id"], **replies[len(asked) - 1]})

    async def hangup(_: int) -> None:
        pass

    name, _ = app.state.nodes.claim("laptop")
    link = NodeLink(name, send, hangup)
    app.state.nodes.take(name, link, Hello(protocol=protocol, oldest=1, name=name, version="1"))
    knows = protocol == PROTOCOL
    params = {"typed": "~/co", "node": name}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://127.0.0.1") as client:
        first, second = [(await client.post("/v1/folders", json=params, headers=auth)).json() for _ in range(2)]
    assert first == {"folders": ["/Users/dev/code"] if knows else []}
    assert second == {"folders": []}  # it failed: nothing said
    assert [(a["method"], a["params"]) for a in asked] == ([("list_folders", {"typed": "~/co"})] * 2 if knows else [])


def test_what_is_typed_is_never_in_an_address(app: FastAPI, client: TestClient, auth: dict[str, str]) -> None:
    # An address is in the daemon's own access log, which an agent can read, and in a proxy's.
    assert client.get("/v1/folders", params={"typed": "~/"}, headers=auth).status_code == 405
    operation = app.openapi()["paths"]["/v1/folders"]
    assert list(operation) == ["post"] and not operation["post"].get("parameters")


async def test_a_node_answers_its_hub_without_a_worker_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []

    async def send(frame: str) -> None:
        sent.append(json.loads(frame))

    async def listed(typed: str) -> list[str]:
        return [typed + "de"]

    async def no_thread(*_: object) -> None:
        raise AssertionError("a worker thread was used")

    api = SimpleNamespace(folders=SimpleNamespace(list=listed))
    ws = SimpleNamespace(send=send, close=None)
    session = LinkSession(ws, api, None, None, lambda: None)  # type: ignore[arg-type]
    monkeypatch.setattr(asyncio, "to_thread", no_thread)
    await session.answer({"id": 7, "method": "list_folders", "params": {"typed": "~/co"}})
    assert sent == [{"id": 7, "result": ["~/code"]}]
