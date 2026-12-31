"""Reading a file an agent linked in its reply (`linked_reading.py`), on the machine it is on. Only a regular file, only
read, and what is checked and shown is what was opened: the file is opened first, then its real path is read back from
the open file, and must lead to that same file again.

A download is held to one file (`tag`: its device and inode), not to one state of it: a log being written opens like
any other. Each piece opens the file again; none stays open between pieces."""

import codecs
import os
import stat
import sys
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

from muxtower.errors import Conflict, Gone, Invalid, NotMedia, Unavailable
from muxtower.infra.mac_folders import blocked_here
from muxtower.sessions.etag import data_tag
from muxtower.sessions.file_links import LinkedPath, showable
from muxtower.sessions.media import HEAD_BYTES, sniff

TEXT_BYTES = 1024 * 1024  # shown as text up to this; larger: a download
MARKDOWN_BYTES = 200 * 1024  # drawn as Markdown up to this; larger: shown as plain text
MARKDOWN_ENDINGS = (".md", ".markdown")
AT_ONCE = 4  # disk operations on linked files at once, each a piece at most: a disk that hangs holds no more threads
WAIT_SECONDS = 2.0  # for one of those places
SYSTEM = ("/proc", "/sys", "/dev")  # their files can pass as regular ones

CHANGED = "The file changed while it was read"
BUSY = "Too many files are being read at the moment, try again"


class LinkedFileKind(StrEnum):
    TEXT = "text"
    MARKDOWN = "markdown"
    IMAGE = "image"
    VIDEO = "video"
    OTHER = "other"


class LinkedFile(BaseModel):
    path: str = Field(description="where it really is on the session's machine, every link followed")
    name: str = Field(description="its real name: the last part of `path`")
    size: int = Field(ge=0)
    max_size: int = Field(ge=0, description="the largest that machine sends (`[attachments] max_mb` there)")
    kind: LinkedFileKind = Field(description="told by its content; `other`: only to download")
    media_type: str | None = Field(default=None, description="an image's or a video's, told by its content; else null")
    tag: str = Field(
        description="which file it is, to send back with /content: another one put in its place is refused"
    )


@dataclass(frozen=True)
class LinkAsk:
    """A link of the reply `seq`, as the app has it: the machine the session runs on looks for it there."""

    seq: int
    link: str


class LinkedReader(Protocol):
    """Who opens linked files for a session here (`linked_reading.py`), every check made again for each piece."""

    def linked_file(self, session_id: str, ask: LinkAsk) -> LinkedFile: ...
    def read_linked(self, session_id: str, ask: LinkAsk, tag: str, offset: int, length: int) -> bytes: ...


_places = threading.BoundedSemaphore(AT_ONCE)


@contextmanager
def _place() -> Iterator[None]:
    if not _places.acquire(timeout=WAIT_SECONDS):
        raise Unavailable(BUSY)
    try:
        yield
    finally:
        _places.release()


class _Missing(Exception):
    """No file has this name."""


@dataclass(frozen=True)
class _Opened:
    fd: int
    info: os.stat_result
    path: str

    @property
    def tag(self) -> str:
        return data_tag(f"{self.info.st_dev}:{self.info.st_ino}".encode())


def _real_path(fd: int) -> str:
    """Where the open file is now, as the system says."""
    if sys.platform == "darwin":
        import fcntl

        return os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0])
    return os.readlink(f"/proc/self/fd/{fd}")


def _checked(fd: int) -> _Opened:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        raise NotMedia("Not a regular file")
    try:
        path = _real_path(fd)
        again = os.stat(path)
    except (OSError, ValueError):
        raise Conflict(CHANGED) from None
    # Not by its words: Linux writes "(deleted)" after a path, and a file may be named so.
    if (again.st_dev, again.st_ino) != (info.st_dev, info.st_ino):
        raise Conflict(CHANGED)
    if any(path == top or path.startswith(f"{top}/") for top in SYSTEM):
        raise Invalid("A file of the system itself is not opened")
    if not showable(path):
        raise Invalid("Its real name has characters that cannot be shown safely")
    return _Opened(fd, info, path)


@contextmanager
def _open(path: Path) -> Iterator[_Opened]:
    """The regular file at `path`, links followed. Looked at before it is opened: opening some things acts on them."""
    try:
        before = os.stat(path)
        if stat.S_ISDIR(before.st_mode):
            raise NotMedia("That is a folder")
        if not stat.S_ISREG(before.st_mode):
            raise NotMedia("Not a regular file")
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC)
    except (FileNotFoundError, NotADirectoryError):
        raise _Missing from None
    except PermissionError:
        if blocked_here(str(path)):
            raise Invalid("macOS does not let muxtower read this folder") from None
        raise Invalid("muxtower may not read this file") from None
    except OSError as exc:
        raise Invalid(f"The file cannot be read ({type(exc).__name__})") from None
    try:
        yield _checked(fd)
    finally:
        os.close(fd)


@contextmanager
def _first(named: LinkedPath, folders: Sequence[str], home: Path) -> Iterator[_Opened]:
    """The first there is: the exact name in each folder, then the name without a line number in each."""
    tried = [p for name in (named.path, named.without_line) if name for p in _where(name, folders, home)]
    for path in tried:
        try:
            with _open(path) as opened:
                yield opened
                return
        except _Missing:
            continue
    looked = " or ".join(folders) if _relative(named.path) else None
    raise Gone(f"File no longer there (looked in {looked})" if looked else "File no longer there")


def _relative(name: str) -> bool:
    return not name.startswith(("/", "~/"))


def _where(name: str, folders: Sequence[str], home: Path) -> list[Path]:
    if name.startswith("~/"):
        return [home / name[2:].lstrip("/")]
    if name.startswith("/"):
        return [Path(name)]
    if not folders:
        raise Conflict("The session's folder is not known")
    return [Path(folder).expanduser() / name for folder in folders]


def _kind(name: str, size: int, fd: int) -> tuple[LinkedFileKind, str | None]:
    media_type = sniff(os.pread(fd, HEAD_BYTES, 0))
    if media_type is not None:
        return LinkedFileKind(media_type.partition("/")[0]), media_type
    if size > TEXT_BYTES:
        return LinkedFileKind.OTHER, None
    data = os.pread(fd, TEXT_BYTES, 0)
    try:
        # Not its end: a file being written may stop within a character.
        codecs.getincrementaldecoder("utf-8")().decode(data)
    except UnicodeDecodeError:
        return LinkedFileKind.OTHER, None
    if b"\0" in data:
        return LinkedFileKind.OTHER, None
    if name.lower().endswith(MARKDOWN_ENDINGS) and size <= MARKDOWN_BYTES:
        return LinkedFileKind.MARKDOWN, None
    return LinkedFileKind.TEXT, None


def file_info(named: LinkedPath, folders: Sequence[str], home: Path, max_size: int) -> LinkedFile:
    """Blocking. What the file is. One larger than `max_size` is told, and nothing in it read."""
    with _place(), _first(named, folders, home) as opened:
        size, name = opened.info.st_size, os.path.basename(opened.path)
        kind, media_type = (LinkedFileKind.OTHER, None) if size > max_size else _kind(name, size, opened.fd)
        return LinkedFile(
            path=opened.path, name=name, size=size, max_size=max_size, kind=kind, media_type=media_type, tag=opened.tag
        )


def read_piece(
    named: LinkedPath, folders: Sequence[str], home: Path, max_size: int, tag: str, offset: int, length: int
) -> bytes:
    """Blocking. Up to `length` bytes from `offset` of the file `tag` names; Conflict when another is there now."""
    if offset < 0 or length < 0 or offset + length > max_size:
        raise Invalid("outside what is sent of a file")
    with _place(), _first(named, folders, home) as opened:
        if opened.tag != tag:
            raise Conflict(CHANGED)
        return os.pread(opened.fd, length, offset)
