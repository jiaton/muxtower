"""Versions compared as releases, and an installer's word that its index does not list one."""

import re

VERSION = re.compile(r"^(\d+(?:\.\d+)*)(?:\.?(a|b|rc|dev)(\d*))?$")


def _key(version: str) -> tuple[tuple[int, ...], int, int] | None:
    found = VERSION.match(version)
    if found is None:
        return None
    release = tuple(int(n) for n in found[1].split("."))
    release += (0,) * (3 - len(release))
    return release, ("dev", "a", "b", "rc", None).index(found[2]), int(found[3] or 0)


def newer(version: str | None, than: str | None) -> bool:
    """Whether `version` is a later release than `than` (PEP 440's plain forms; anything else: no)."""
    a, b = _key(version or ""), _key(than or "")
    return a is not None and b is not None and a > b


NOT_ON_INDEX = (
    "no matching distribution found for ",  # pip (pipx passes on pip's words)
    "could not find a version that satisfies the requirement ",  # pip
    "no version of ",  # uv
)


def not_on_index(output: str, version: str) -> bool:
    """Whether an install failed because the index does not list muxtower `version` (yet), as pip says it (pipx
    passes on pip's words) or uv does; never any other failure, nor another version's (0.1.34 is not 0.1.341).
    Plain text, case-folded: no pattern is built from it (`matching.py`)."""
    text = output.casefold()
    for phrase in NOT_ON_INDEX:
        said = f"{phrase}muxtower=={version}".casefold()
        start = text.find(said)
        while start >= 0:
            after = text[start + len(said) : start + len(said) + 1]
            if not (after.isdigit() or after == "." or after.isalpha()):
                return True
            start = text.find(said, start + 1)
    return False
