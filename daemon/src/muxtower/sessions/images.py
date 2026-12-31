"""The images and videos a conversation shows: files an agent looked at or sent the owner (Claude Code's Read and
SendUserFile, Codex's view_image), and paths to image and video files in what the agent and the owner wrote
(`sessions/media.py` serves them). A client shows them under the item; the daemon hands out only those
(`SessionDirectory.image`, `.media_info`), so no other file of the machine can be read through it. Another tool's
input is not among them (a shell command's paths, a file written): it names files it works on, not pictures to
look at."""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import unquote

from muxtower.errors import Conflict, ConflictCode, Invalid, NotFound, NotMedia, TooLarge
from muxtower.sessions.media import HEAD_BYTES, sniff

MEDIA_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
}  # fmt: skip
VIDEO_SUFFIXES = (".mp4", ".webm")
MAX_BYTES = 10 * 1024 * 1024  # a screenshot is far less; a node sends it base64 in one frame (16 MB)
FILES_ELSEWHERE = "its files are on the machine the session runs on, which is not this one"
IMAGE_TOOLS = frozenset({"Read", "SendUserFile", "view_image"})
_EXT = r"(?:png|jpe?g|gif|webp|avif|mp4|webm)"
# A path ending in an image or video extension: absolute, from the home folder (~/), or relative with a folder in
# it (./a.png, out/a.png), set off from a name around it (Chinese text right before or after it, or punctuation,
# does). No spaces, quotes, brackets or colons inside, so a URL is never one. Found in steps (`_paths`), each linear:
# as one pattern it read on to the end of a long word (base64) from every place in it a path could start.
_RUN = re.compile(r"[^\s\"'`()<>\[\]{}|,;*?:]+")
_START = re.compile(r"(?<![A-Za-z0-9_/.~:@%-])(?:(~/|\.{1,2}/|/)|[A-Za-z0-9_.~/])", re.IGNORECASE)
_ENDING = re.compile(rf"\.{_EXT}(?![A-Za-z0-9_.-])", re.IGNORECASE)
# Markdown's image: ![alt](path) or ![alt](<path>), where a bare name is a path too.
_MARKDOWN = re.compile(rf"!\[[^\[\]\n]*\]\(\s*<?([^()\s<>]+\.{_EXT})>?(?:\s+\"[^\"]*\")?\s*\)", re.IGNORECASE)

# A file address, file:///srv/a%20b.png (no host: it is this machine's), up to where a path above would end.
_FILE = re.compile(
    rf"(?<![A-Za-z0-9+.-])file://(/[^\s\"'`()<>\[\]{{}}|,;*?:]+\.{_EXT})(?![A-Za-z0-9_.-])", re.IGNORECASE
)


def _addressed(text: str) -> Iterator[tuple[int, str]]:
    """The path of each file address in the text, as the file is named (%20 a space), and where it starts."""
    for m in _FILE.finditer(text):
        path = unquote(m[1])
        if path.isprintable() and ":" not in path:
            yield m.start(), path


def _paths(text: str) -> Iterator[tuple[int, str]]:
    """Each path in the text and where it starts."""
    for run in _RUN.finditer(text):
        endings = [(m.start(), m.end()) for m in _ENDING.finditer(text, run.start(), run.end())]
        at, i = run.start(), 0  # only ever forward, in the text and in its endings
        while i < len(endings) and (start := _START.search(text, at, endings[-1][0])):
            while endings[i][0] <= start.start():
                i += 1
            # A name of at least one character before the ending, after "/", "./", "../" or "~/" when it can be.
            named = i
            while start[1] and named < len(endings) and endings[named][0] <= start.end(1):
                named += 1
            i = named if named < len(endings) else i
            at = endings[i][1]
            i += 1
            yield start.start(), text[start.start() : at]


def shown_media(kind: str, tool_name: str | None, text: str | None) -> list[str]:
    """The image and video paths an item shows, as written, in the order it names them, each once: from what the
    owner and the agent wrote, and the files an image tool looked at or sent. Never another tool's input."""
    if not text or (kind == "tool" and tool_name not in IMAGE_TOOLS) or kind not in ("tool", "prompt", "reply"):
        return []
    found: list[tuple[int, str]] = []
    if kind != "tool" and "file:///" in text.lower():
        found += _addressed(text)
        text = _FILE.sub(lambda m: " " * len(m[0]), text)  # no part of it is a path of its own
    found += [(m.start(1), m.group(1)) for m in _MARKDOWN.finditer(text) if ":" not in m.group(1)]
    found += [(start, path) for start, path in _paths(text) if "/" in path]
    return list(dict.fromkeys(path for _, path in sorted(found)))


def is_video(path: str) -> bool:
    return path.lower().endswith(VIDEO_SUFFIXES)


def shown_images(kind: str, tool_name: str | None, text: str | None) -> list[str]:
    """The absolute image paths an item shows (older apps: `ConversationItem.images`)."""
    return [
        p for p in shown_media(kind, tool_name, text) if p.startswith("/") and p.lower().endswith(tuple(MEDIA_TYPES))
    ]


@dataclass(frozen=True)
class ImageFile:
    media_type: str
    data: bytes


def typed(data: bytes) -> ImageFile:
    """An image file's bytes with their type, which the content says (`media.sniff`), read here or sent by a node."""
    if len(data) > MAX_BYTES:
        raise TooLarge(f"larger than {MAX_BYTES // (1024 * 1024)} MB")
    media_type = sniff(data[:HEAD_BYTES])
    if media_type is None or media_type not in MEDIA_TYPES.values():
        raise NotMedia("not an image")
    return ImageFile(media_type, data)


def read_image(path: str) -> ImageFile:
    file = Path(path)
    if file.suffix.lower() not in MEDIA_TYPES or not file.is_absolute():
        raise Invalid("not an image file's path")
    try:
        if not file.is_file():
            raise NotFound("no such image")
        with file.open("rb") as opened:
            data = opened.read(MAX_BYTES + 1)  # one more than is taken: a file still growing is told too
    except OSError as exc:
        raise NotFound("the image cannot be read") from exc
    return typed(data)


class Shows(Protocol):
    images: list[str]


def read_shown(path: str, items: Iterable[Shows], here: bool) -> ImageFile:
    """`path`, if one of the conversation's items shows it and its session's files are on this machine (`here`)."""
    if not any(path in item.images for item in items):
        raise NotFound("the conversation shows no such image")
    if not here:
        raise Conflict(FILES_ELSEWHERE, code=ConflictCode.FILES_ELSEWHERE)
    return read_image(path)
