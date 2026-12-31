"""How many lines a transcript has before a byte, so that a part read from its end is numbered by its true lines.

A file is counted through once, then on (or back) from the byte it was last counted to. A long one not in the
system's cache takes seconds (600 MB: under a second from the cache, 12 s from a slow disk), so whoever holds a lock
others wait for counts ahead, before taking it.
"""

import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import BinaryIO

from muxtower.infra.file_version import FileVersion

PIECE = 256 * 1024  # bytes read at a time
FILES_KEPT = 1000  # counts remembered (a bound: then forgotten, and counted again)


@dataclass
class _Counted:
    version: FileVersion | None = None  # the file as it was when counted
    offset: int = 0
    lines: int = 0  # line ends before `offset`
    lock: threading.Lock = field(default_factory=threading.Lock)


def _line_ends(f: BinaryIO, start: int, end: int) -> int:
    f.seek(start)
    found, left = 0, end - start
    while left > 0 and (piece := f.read(min(PIECE, left))):
        found += piece.count(b"\n")
        left -= len(piece)
    return found


class LineCounts:
    def __init__(self) -> None:
        self._files: dict[str, _Counted] = {}
        self._lock = threading.Lock()

    def before(self, path: str, offset: int, opener: Callable[[str], BinaryIO]) -> int:
        """Blocking: the line ends before the byte `offset`. Raises OSError when the file cannot be read."""
        if offset <= 0:
            return 0
        with self._lock:
            if path not in self._files and len(self._files) >= FILES_KEPT:
                self._files.clear()
            kept = self._files.setdefault(path, _Counted())
        with kept.lock, opener(path) as f:  # asked twice at once: counted once
            now = FileVersion.of(path, os.fstat(f.fileno()))
            if kept.version is None or not kept.version.continues(now):  # another file, or rewritten
                kept.offset = kept.lines = 0
            if offset >= kept.offset:
                kept.lines += _line_ends(f, kept.offset, offset)
            else:
                kept.lines -= _line_ends(f, offset, kept.offset)
            kept.version, kept.offset = now, offset
            return kept.lines

    def forget(self, path: str) -> None:
        with self._lock:
            self._files.pop(path, None)
