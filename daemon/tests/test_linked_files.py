"""Opening a file a reply links (`sessions/linked_files.py`): only a regular one, shown by where it really is, and held
to one file while its pieces are read; and the steps a hub asks of a node (`nodes/linked_file.py`)."""

import base64
import os
import socket
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from muxtower.errors import Conflict, Gone, Invalid, NotMedia, Unavailable
from muxtower.nodes.linked_file import linked_file_step, node_read, node_stat
from muxtower.nodes.shared import READ_BYTES
from muxtower.sessions import linked_files
from muxtower.sessions.file_links import path_of
from muxtower.sessions.linked_files import LinkAsk, LinkedFile, file_info, read_piece
from tests.media_fakes import MP4, PNG

LIMIT = 4 * 1024 * 1024


def info(link: str, *folders: Path, home: Path = Path("/nonexistent"), limit: int = LIMIT) -> LinkedFile:
    named = path_of(link)
    assert named is not None
    return file_info(named, [str(f) for f in folders], home, limit)


def piece(link: str, tag: str, offset: int = 0, length: int = 100, limit: int = LIMIT) -> bytes:
    named = path_of(link)
    assert named is not None
    return read_piece(named, [], Path("/nonexistent"), limit, tag, offset, length)


def put(path: Path, data: bytes | str = "words") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode() if isinstance(data, str) else data)
    return path


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(linked_files, "WAIT_SECONDS", 0.05)


def test_where_a_link_is_looked_for(tmp_path: Path) -> None:
    now, start, home = tmp_path / "now", tmp_path / "start", tmp_path / "home"
    put(now / "both.txt"), put(start / "both.txt"), put(start / "only.txt"), put(home / "h.txt"), put(tmp_path / "up")
    assert info("both.txt", now, start).path == str(now / "both.txt")
    assert info("only.txt", now, start).path == str(start / "only.txt")
    assert info("../up", now).path == str(tmp_path / "up")
    assert info("~/h.txt", now, home=home).path == str(home / "h.txt")
    assert info(f"file://{now}/both.txt").name == "both.txt"
    with pytest.raises(Gone, match=f"looked in {now} or {start}"):
        info("none.txt", now, start)
    with pytest.raises(Conflict, match="folder is not known"):
        info("both.txt")


def test_a_line_number_is_dropped_only_when_no_file_has_the_exact_name(tmp_path: Path) -> None:
    now, start = tmp_path / "now", tmp_path / "start"
    put(now / "a.py"), put(start / "a.py:12")
    assert info("a.py:12", now, start).path == str(start / "a.py:12")  # the exact name, in both folders, first
    assert info("a.py:13", now, start).path == str(now / "a.py")


def test_a_file_that_may_not_be_read_is_not_replaced_by_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    put(tmp_path / "a.py"), put(tmp_path / "a.py:12")
    real = os.open

    def refused(path: Any, *args: Any, **kwargs: Any) -> int:
        if str(path).endswith(":12"):
            raise PermissionError
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", refused)
    with pytest.raises(Invalid, match="may not read"):
        info("a.py:12", tmp_path)
    monkeypatch.setattr(linked_files, "blocked_here", lambda _: True)
    with pytest.raises(Invalid, match="macOS"):
        info("a.py:12", tmp_path)


def test_a_link_on_the_way_or_at_the_end_is_followed_and_the_real_path_told(tmp_path: Path) -> None:
    real = put(tmp_path / "real" / "b.txt")
    (tmp_path / "folder").symlink_to(tmp_path / "real")
    (tmp_path / "a.txt").symlink_to(real)
    for link in (f"{tmp_path}/a.txt", f"{tmp_path}/folder/b.txt"):
        found = info(link)
        assert (found.path, found.name) == (str(real), "b.txt")


def test_only_regular_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    os.mkfifo(tmp_path / "pipe")
    monkeypatch.chdir(tmp_path)
    with socket.socket(socket.AF_UNIX) as at:
        at.bind("sock")  # by its short name: macOS takes no socket path over 103 bytes
    for name in ("pipe", "sock"):
        with pytest.raises(NotMedia, match="Not a regular file"):
            info(name, tmp_path)
    with pytest.raises(NotMedia, match="folder"):
        info(str(tmp_path))
    with pytest.raises(NotMedia):
        info("/dev/null")


def test_a_pipe_put_in_a_file_s_place_does_not_hang(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = put(tmp_path / "a.txt")
    real = os.open

    def swapped(*args: Any, **kwargs: Any) -> int:
        path.unlink()
        os.mkfifo(path)
        return real(*args, **kwargs)

    monkeypatch.setattr(os, "open", swapped)
    with pytest.raises(NotMedia, match="Not a regular file"):
        info(str(path))


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS has no /proc")
def test_the_system_s_own_files_are_refused(tmp_path: Path) -> None:
    (tmp_path / "s").symlink_to("/proc/self/status")
    for link in ("/proc/self/status", f"{tmp_path}/s"):
        with pytest.raises(Invalid, match="system itself"):
            info(link)


def test_a_real_name_that_could_deceive_is_refused(tmp_path: Path) -> None:
    turned = put(tmp_path / "a\u202etxt.exe")
    (tmp_path / "plain.txt").symlink_to(turned)
    with pytest.raises(Invalid, match="cannot be shown safely"):
        info("plain.txt", tmp_path)


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS's file system makes no file whose name is no text (UTF-8)")
def test_a_real_name_that_is_no_text_is_refused(tmp_path: Path) -> None:
    raw = os.fsencode(tmp_path) + b"/\xff.txt"
    with open(raw, "wb"):
        pass
    os.symlink(raw, tmp_path / "raw.txt")
    with pytest.raises(Invalid, match="cannot be shown safely"):
        info("raw.txt", tmp_path)


def test_what_is_told_is_what_was_opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Replaced or deleted between the open and the look at its real path."""
    path, other = put(tmp_path / "a.txt", "asked for"), put(tmp_path / "b.txt", "another")
    real = os.open

    def replaced(*args: Any, **kwargs: Any) -> int:
        fd = real(*args, **kwargs)
        change()
        return fd

    monkeypatch.setattr(os, "open", replaced)
    change: Callable[[], Any] = lambda: os.replace(other, path)  # noqa: E731
    with pytest.raises(Conflict, match="changed"):
        info(str(path))
    put(tmp_path / "a.txt (deleted)", "a third")  # what Linux then says the open file's path is
    change = path.unlink
    with pytest.raises(Conflict, match="changed"):
        info(str(path))


def test_a_file_really_named_deleted_opens(tmp_path: Path) -> None:
    put(tmp_path / "a.txt (deleted)")
    assert info("a.txt%20(deleted)", tmp_path).name == "a.txt (deleted)"


@pytest.mark.parametrize(
    ("name", "data", "kind", "media_type"),
    [
        ("a.py", b"print()", "text", None),
        ("empty", b"", "text", None),
        ("page.html", b"<script>1</script>", "text", None),
        ("a.svg", b"<svg/>", "text", None),
        ("a.MD", b"# a", "markdown", None),
        ("long.md", b"a" * (200 * 1024 + 1), "text", None),
        ("half.log", "字".encode()[:-1], "text", None),  # being written: it ends within a character
        ("nul.txt", b"a\0b", "other", None),
        ("latin.txt", b"caf\xe9 au lait", "other", None),
        ("big.log", b"a" * (1024 * 1024 + 1), "other", None),
        ("a.pdf", b"%PDF-1.7\n\xff\xfe", "other", None),
        ("picture.txt", PNG, "image", "image/png"),
        ("clip", MP4, "video", "video/mp4"),
    ],
)
def test_its_kind_is_told_by_its_content(
    tmp_path: Path, name: str, data: bytes, kind: str, media_type: str | None
) -> None:
    put(tmp_path / name, data)
    found = info(name, tmp_path)
    assert (found.kind, found.media_type, found.size) == (kind, media_type, len(data))


def test_one_too_large_is_told_and_never_read(tmp_path: Path) -> None:
    path = put(tmp_path / "a.txt", "a" * 101)
    found = info(str(path), limit=100)
    assert (found.size, found.max_size, found.kind) == (101, 100, "other")
    with pytest.raises(Invalid):
        piece(str(path), found.tag, 50, 51, limit=100)


def test_a_file_that_grows_is_the_same_and_one_put_in_its_place_is_not(tmp_path: Path) -> None:
    path = put(tmp_path / "a.log", "one")
    tag = info(str(path)).tag
    with path.open("a") as log:
        log.write(" two")
    assert info(str(path)).tag == tag and piece(str(path), tag) == b"one two"
    path.write_text("o")  # shorter: what there is
    assert piece(str(path), tag, 1) == b""
    os.replace(put(tmp_path / "other", "another"), path)
    with pytest.raises(Conflict, match="changed"):
        piece(str(path), tag)


def test_a_disk_that_hangs_holds_four_places_and_no_more(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = put(tmp_path / "a.txt")
    real, going, all_in = os.stat, threading.Event(), threading.Semaphore(0)

    def hangs(at: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if str(at) == str(path):  # the look before the open
            all_in.release()
            assert going.wait(20)
        return real(at, *args, **kwargs)

    monkeypatch.setattr(os, "stat", hangs)
    stuck = [threading.Thread(target=info, args=(str(path),)) for _ in range(4)]
    for thread in stuck:
        thread.start()
    try:
        for _ in stuck:
            assert all_in.acquire(timeout=10)
        with pytest.raises(Unavailable, match="try again"):
            info(str(path))
    finally:
        going.set()
        for thread in stuck:
            thread.join()
    assert info(str(path)).size == 5


# --- the link between a hub and its node ------------------------------------------------------------------------------


class Reader:
    """A node's session whose replies link one file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.lengths: list[int] = []

    def linked_file(self, session_id: str, ask: LinkAsk) -> LinkedFile:
        assert (session_id, ask) == ("s1", LinkAsk(7, "a.bin"))
        return info(str(self.path))

    def read_linked(self, session_id: str, ask: LinkAsk, tag: str, offset: int, length: int) -> bytes:
        self.lengths.append(length)
        return piece(str(self.path), tag, offset, length)


def test_a_file_crosses_the_link_in_pieces(tmp_path: Path) -> None:
    data = os.urandom(READ_BYTES + 10)
    reader, ask = Reader(put(tmp_path / "a.bin", data)), LinkAsk(7, "a.bin")

    def step(params: dict[str, Any]) -> Any:
        return linked_file_step(reader, "s1", params)

    found = node_stat(step, ask)
    assert found == info(str(reader.path))
    first = node_read(step, ask, found.tag, 0, 10**9)
    assert first + node_read(step, ask, found.tag, len(first), len(data) - len(first)) == data
    assert reader.lengths == [READ_BYTES, 10]
    linked_file_step(reader, "s1", {"step": "read", "seq": 7, "link": "a.bin", "tag": found.tag, "offset": 0,
                                    "length": READ_BYTES * 2})  # fmt: skip
    assert reader.lengths[-1] == READ_BYTES  # an older or false hub gets no larger frame


@pytest.mark.parametrize(
    "params",
    [
        {"step": "stat", "path": "/etc/hostname"},
        {"step": "stat", "seq": "7", "link": "a.bin"},
        {"step": "stat", "seq": True, "link": "a.bin"},
        {"step": "read", "seq": 7, "link": "a.bin", "offset": 0, "length": 1},
        {"step": "write", "seq": 7, "link": "a.bin"},
    ],
)
def test_a_node_takes_no_step_but_these(tmp_path: Path, params: dict[str, Any]) -> None:
    with pytest.raises(Invalid):
        linked_file_step(Reader(put(tmp_path / "a.bin")), "s1", params)


@pytest.mark.parametrize(
    "false",
    [
        {"tag": "x\r\nSet-Cookie: a"},
        {"size": -1},
        {"kind": "page"},
        {"kind": "image", "media_type": "text/html"},
        {"kind": "text", "media_type": "text/html"},
        {"path": "a.bin"},
        {"path": "/srv/\u202ea.bin", "name": "\u202ea.bin"},
        {"name": "b.bin"},
        {"path": "/srv/", "name": ""},
    ],
)
def test_a_node_s_false_answer_is_refused(tmp_path: Path, false: dict[str, Any]) -> None:
    true = info(str(put(tmp_path / "a.bin"))).model_dump(mode="json")
    with pytest.raises(Conflict, match="no sense"):
        node_stat(lambda _: {**true, **false}, LinkAsk(7, "a.bin"))


@pytest.mark.parametrize("answer", [None, {}, {"data": 3}, {"data": "?"}, {"data": base64.b64encode(b"ab").decode()}])
def test_a_node_s_false_piece_is_refused(answer: Any) -> None:
    with pytest.raises(Conflict, match="no sense"):
        node_read(lambda _: answer, LinkAsk(7, "a.bin"), "0" * 32, 0, 1)
