"""How wide text is on a terminal."""

import unicodedata
from functools import lru_cache


def cells(text: str) -> int:
    """How many terminal cells `text` takes: a wide (East Asian) character two."""
    return len(text) if text.isascii() else sum(map(_cells_of, text))


@lru_cache(maxsize=4096)  # every line of every screen is measured, each second
def _cells_of(char: str) -> int:
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def cut(text: str, width: int) -> str:
    """`text` up to `width` cells; a wide character that would go past them is left out."""
    if text.isascii():
        return text[:width]
    for at, char in enumerate(text):
        width -= _cells_of(char)
        if width < 0:
            return text[:at]
    return text


def wide(*chars: str) -> bool:
    """Every one of `chars` is a wide (East Asian) character."""
    return all(len(c) == 1 and _cells_of(c) == 2 for c in chars)
