"""The command's socket itself: where it is, whose it is, and who may listen on it. Folders of the
test's own."""

import asyncio
import os
import shutil
import socket
import stat
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import uvicorn

from muxtower.command import listener, places
from muxtower.command.link import NoSocket, by_socket
from muxtower.command.listener import CommandSocket

ME = os.geteuid()


@pytest.fixture
def short(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A folder with a short path, and in it what stands for /tmp."""
    folder = Path(tempfile.mkdtemp(dir="/tmp", prefix="mxt")).resolve()  # noqa: S108
    (folder / "tmp").mkdir()
    monkeypatch.setattr(places, "TMP", folder / "tmp")
    yield folder
    shutil.rmtree(folder)


@pytest.fixture
def opened(short: Path) -> Iterator[Callable[[Path], CommandSocket]]:
    made: list[CommandSocket] = []

    def open_one(state: Path) -> CommandSocket:
        made.append(CommandSocket(state))
        made[-1].open()
        return made[-1]

    yield open_one
    for one in made:
        one.close()


def at(command: CommandSocket) -> Path:
    assert command.place is not None
    return command.place.socket


def mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def test_only_its_user_gets_to_it(short: Path, opened: Callable[[Path], CommandSocket]) -> None:
    (short / "s" / "run").mkdir(parents=True)
    (short / "s" / "run").chmod(0o755)  # made by something else: closed, as it is ours
    command = opened(short / "s")
    assert at(command) == short / "s" / "run" / "command.sock"
    assert (mode(at(command).parent), mode(at(command))) == (0o700, 0o600)
    by_socket(short / "s", 1).close()
    command.close()
    assert not (short / "s" / "run" / "command.sock").exists()


def test_a_place_that_is_not_ours_or_open_to_others_is_not_used(short: Path) -> None:
    folder, link, wide = short / "own", short / "link", short / "wide"
    folder.mkdir(mode=0o700)
    link.symlink_to(folder)
    wide.mkdir()
    wide.chmod(0o750)
    (folder / "file").write_text("")
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(folder / "sock"))
    (folder / "sock").chmod(0o660)
    places.private_folder(folder, [ME])
    for path, allowed, why in (
        (link, [ME], "no folder"), (wide, [ME], "open to other users"), (folder, [ME + 1], "another user"),
        (short / "none", [ME], "No such file"),
    ):  # fmt: skip
        with pytest.raises(places.Unusable, match=why):
            places.private_folder(path, allowed)
    for name, why in (("file", "no socket"), ("sock", "open to other users")):
        with pytest.raises(places.Unusable, match=why):
            places.private_socket(folder / name, [ME])


def test_another_users_daemon_is_not_talked_to(
    short: Path, opened: Callable[[Path], CommandSocket], monkeypatch: pytest.MonkeyPatch
) -> None:
    opened(short / "s")
    monkeypatch.setattr("muxtower.command.link.owners", lambda state_dir: [ME + 1])
    with pytest.raises(NoSocket, match="belongs to another user"):
        by_socket(short / "s", 1)


def test_root_talks_to_the_daemon_of_the_state_folders_owner(short: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert places.owners(short) == [ME]
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    assert places.owners(short) == list(dict.fromkeys([ME, 0]))
    assert places.owners(short / "none") == [0]
    found = [str(p.socket.parent.name) for p in places.places(short, places.owners(short))]
    assert found == ["run", *(f"muxtower-{uid}" for uid in dict.fromkeys([ME, 0]))]


def test_a_long_state_folder_has_its_socket_in_tmp(short: Path, opened: Callable[[Path], CommandSocket]) -> None:
    state = short / ("long" * 25)
    command = opened(state)
    assert at(command).parent == short / "tmp" / f"muxtower-{ME}" and mode(at(command).parent) == 0o700
    (short / "other").symlink_to(state)  # one folder, written another way
    by_socket(short / "other", 1).close()
    assert at(opened(short / "s")).parent == short / "s" / "run"
    fits = short / ("x" * (places.LONGEST - len(str(short)) - len("//run/command.sock")))
    assert len(str(at(opened(fits)))) == places.LONGEST


def test_a_first_place_that_cannot_hold_it_leaves_the_second(
    short: Path, opened: Callable[[Path], CommandSocket], caplog: pytest.LogCaptureFixture
) -> None:
    (short / "s" / "run").mkdir(parents=True, mode=0o700)
    (short / "s" / "run" / "command.sock").write_text("somebody's")
    command = opened(short / "s")
    assert at(command).parent.parent == short / "tmp" and "is in the way" in caplog.text
    by_socket(short / "s", 1).close()
    command.close()
    assert (short / "s" / "run" / "command.sock").read_text() == "somebody's"


def test_a_socket_nobody_listens_on_is_replaced_and_anothers_is_left(
    short: Path, opened: Callable[[Path], CommandSocket], caplog: pytest.LogCaptureFixture
) -> None:
    path = short / "s" / "run" / "command.sock"
    path.parent.mkdir(parents=True, mode=0o700)
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(path))
        sock.listen(1)
        assert opened(short / "s").place is None and "another daemon answers" in caplog.text
    assert path.exists()  # as a killed daemon leaves it
    first = opened(short / "s")
    assert at(first) == path
    ours = path.lstat().st_ino
    second = opened(short / "s")
    assert second.place is None and "another daemon holds" in caplog.text
    assert not list((short / "tmp").iterdir())  # nor in the second place
    second.close()
    assert path.lstat().st_ino == ours
    by_socket(short / "s", 1).close()


def test_what_took_its_place_is_not_removed(short: Path, opened: Callable[[Path], CommandSocket]) -> None:
    command = opened(short / "s")
    path = at(command)
    path.rename(path.with_name("kept"))  # its inode stays in use: no new file can get it
    path.write_text("another's")
    command.close()
    command.close()
    assert path.read_text() == "another's"


def test_a_uvicorn_that_is_not_as_expected_leaves_no_socket(
    short: Path,
    opened: Callable[[Path], CommandSocket],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    command = opened(short / "s")
    path = at(command)

    class Other:
        def __init__(self, app: Any, **_: Any) -> None: ...

        def load(self) -> None: ...

    monkeypatch.setattr(listener.uvicorn, "Config", Other)
    running = SimpleNamespace(loaded_app=None, access_log=False)
    asyncio.run(command.accept(running, None, None))
    assert not path.exists() and f"this uvicorn ({uvicorn.__version__}) is not as expected" in caplog.text
