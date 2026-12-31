"""Which files the links of an agent's reply name (`linked_reading.py`). Pure: nothing here looks at a disk.

A link is judged raw, in this order: its scheme, then cut at its first `#`, and only then its `%XX` decoded, once. So
`a%23b.txt` is the file `a#b.txt`, and no link means one thing when it is found and another when it is opened. The app
draws its links by the same rules (`app/src/lib/file-link.ts`); `daemon/tests/file_links.json` is tested on both."""

import re
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING
from urllib.parse import unquote_to_bytes

if TYPE_CHECKING:
    from markdown_it import MarkdownIt

LINK_CHARS = 4096  # of one link; longer: no file's
REPLY_CHARS = 50_000  # of a reply read for its links; a longer one's are not looked for
SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")
# `doc.md:12` is no scheme `doc.md`: only digits after the colon, and a dot before it (`tel:123` has none).
LINE_AFTER_NAME = re.compile(r"[A-Za-z][A-Za-z0-9+-]*\.[A-Za-z0-9+.-]*:[0-9]+(?::[0-9]+|-[0-9]+)?")
LINE = re.compile(r":[0-9]+(?::[0-9]+|-[0-9]+)?$")
# Control characters, line breaks, and those that turn the direction of the text: a path with one could be shown as
# another.
DECEIVING = re.compile("[\\x00-\\x1f\\x7f-\\x9f\\u061c\\u200e\\u200f\\u2028-\\u202e\\u2066-\\u2069]")


@dataclass(frozen=True)
class LinkedPath:
    path: str  # as named: absolute, from `~/`, or relative to the session's folder
    without_line: str | None = None  # without its line number, tried only when no file has the exact name


def showable(path: str) -> bool:
    """Whether a path is shown as what it is, and can be sent as text."""
    try:
        path.encode()
    except UnicodeEncodeError:  # a name on disk that is not UTF-8
        return False
    return DECEIVING.search(path) is None


def path_of(link: str) -> LinkedPath | None:
    """The file a link names; None: it names none (a web address, another scheme, another machine, an anchor)."""
    if len(link) > LINK_CHARS:
        return None
    raw = link.partition("#")[0]
    if raw[:8].lower() == "file:///":
        raw = raw[7:]
    elif raw.startswith("//") or (SCHEME.match(raw) and not LINE_AFTER_NAME.fullmatch(raw)):
        return None
    try:
        path = unquote_to_bytes(raw).decode()
    except UnicodeError:
        return None
    if not path or not showable(path):
        return None
    cut = LINE.sub("", path)
    return LinkedPath(path, cut if cut != path and cut and not cut.endswith("/") else None)


@cache
def _parser() -> "MarkdownIt":
    from markdown_it import MarkdownIt  # at the first link opened: not in every daemon's start

    parser = MarkdownIt("commonmark").enable(["table", "strikethrough"])
    # This parser's alone: every address as written, `file:` too, for `path_of` to judge. Nothing is rendered.
    parser.validateLink = lambda url: True  # type: ignore[method-assign]
    parser.normalizeLink = lambda url: url  # type: ignore[method-assign]
    return parser


def links_in(reply: str) -> list[str]:
    """The addresses of the links in a reply, parsed as the Markdown it is: none in code, in a quote (someone else's
    words), of a picture, or in raw HTML."""
    if len(reply) > REPLY_CHARS:
        return []
    found: list[str] = []
    quotes = 0
    for token in _parser().parse(reply):
        if token.type == "blockquote_open":
            quotes += 1
        elif token.type == "blockquote_close":
            quotes -= 1
        elif not quotes and token.type == "inline":
            found += [str(c.attrs.get("href", "")) for c in token.children or [] if c.type == "link_open"]
    return found


def linked_path(reply: str, link: str) -> LinkedPath | None:
    """The file `link` names, taken from the same link in the reply, never from `link` itself; None: the reply links
    no such file. The same: both name one path once decoded (the app's Markdown writes some characters as `%XX`)."""
    asked = path_of(link)
    if asked is None:
        return None
    return next((path for found in links_in(reply) if (path := path_of(found)) == asked), None)
