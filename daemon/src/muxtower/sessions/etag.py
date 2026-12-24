"""A picture's `ETag`: whether the one a browser keeps is still the file's, so an unchanged one is not sent again.
Opaque: a hash, so it says nothing of the machine the file is on."""

import hashlib
import os
import re

FRESH = "private, no-cache"  # kept by the browser, asked about each time: the file may be overwritten in place
_OURS = re.compile(r"[0-9a-f]{32}")


def file_tag(info: os.stat_result) -> str:
    """Changes when the file does: written again (its times), or another put in its place (its inode)."""
    return data_tag(f"{info.st_dev}:{info.st_ino}:{info.st_mtime_ns}:{info.st_ctime_ns}:{info.st_size}".encode())


def data_tag(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:32]


def peer_tag(said: object) -> str | None:
    """A tag a node sent, if it is one: it goes into a header. None from a node that sends none."""
    return said if isinstance(said, str) and _OURS.fullmatch(said) else None


def names(header: str | None, tag: str) -> bool:
    """Whether an `If-None-Match` names `tag` (a proxy that compressed the answer marks it `W/`)."""
    asked = [t.strip().removeprefix("W/") for t in (header or "").split(",")]
    return f'"{tag}"' in asked
