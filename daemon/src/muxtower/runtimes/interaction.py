"""A live interaction area at the bottom of an agent's screen (`[interaction]` of a runtime file): a footer of key
hints ("↑/↓ to navigate · enter to select · esc to cancel"), or a cursor on a list of choices, that says the agent
waits on the owner even where no rule knows the dialog by name and its choices cannot all be read.

One footer predicate serves everything that asks "is this a footer?": the generic detection (`Runtime.classify`),
the input box that must not be found inside a dialog (`Runtime._box_span`, the `[submit]` box), and so the merge
with hooks that waits for the box to come back (`sessions/live.py`). A line is a footer when it holds key hints
only, each a hint pattern of its own, joined by "·", none of them `not_footer` and the line no `chrome`: the status
bar under an agent's input box ("⏵⏵ auto mode on (shift+tab to cycle)", "esc to interrupt") is never one, or the
box would never be found and every send would fail.

Only the bottom counts: a footer, then nothing below it but blank and `chrome` lines. A
reply quoting a footer sits above the input box (never read as a dialog: `Runtime.dialog_lines`), or above other
output; the agent's transcript view ends with its own status line, which is no chrome."""

import logging
from collections.abc import Callable
from typing import Annotated, Any

from pydantic import BaseModel, Field, model_validator

from muxtower.matching import TIMED_OUT
from muxtower.runtimes.cells import cells
from muxtower.runtimes.kinds import ATOMIC, MERGE_SET
from muxtower.runtimes.patterns import ScreenPattern

logger = logging.getLogger("muxtower.runtimes")

HINT_SEPARATOR = "·"
MAX_FOOTER_CHARS = 400  # a longer line is prose, not a footer: nothing is matched on it


class InteractionConfig(BaseModel):
    """What a live interaction area looks like. Empty `hints`: the runtime declares none, and nothing here applies."""

    # One key hint each, matched against the whole hint (a part of a footer line between "·"s, trimmed):
    # "enter to select", "↑/↓ to navigate", "ctrl+g to edit in nano".
    hints: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # Hints that are never a footer's, searched in each part: the status bar's ("esc to interrupt", "shift+tab
    # to cycle"), so a line of them alone is no footer.
    not_footer: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # Lines that may sit under a footer and leave it live, searched in the trimmed line: the status bar, a scroll
    # hint, a count of background tasks. Never a footer themselves.
    chrome: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # Lines a dialog of its own draws under its choices, searched in the trimmed line (a preview, a setting beside the
    # list), each with the rest of its paragraph. A list with anything else under it but blank lines, `chrome` and a
    # footer is one the dialog only quotes.
    under_choices: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # A hint not in `hints`, by its shape alone (keys, "to", words), and the hints that say whose footer it stands in:
    # under a list, a footer with one of those may hold hints not known yet, which are logged. Never under an input box,
    # where the status bar has hints of its own.
    new_hint: Annotated[str | None, ATOMIC] = None
    footer_signs: Annotated[list[str], MERGE_SET] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _counted_lines(cls, data: Any) -> Any:
        if isinstance(data, dict) and "bottom_lines" in data:  # from when it counted lines
            logger.info("interaction: bottom_lines does nothing: a footer has only blank lines and chrome under it")
            data = {key: value for key, value in data.items() if key != "bottom_lines"}
        return data


def _compiled(runtime: str, field: str, patterns: list[str]) -> list[ScreenPattern]:
    """Each pattern on its own: one that does not compile is dropped, logged, and the others kept."""
    out: list[ScreenPattern] = []
    for i, pattern in enumerate(patterns):
        try:
            out.append(ScreenPattern(f"{runtime}: interaction.{field}[{i}]", pattern))
        except ValueError as exc:
            logger.error("runtime %s: ignoring interaction.%s[%d]: %s", runtime, field, i, exc)
    return out


def _any(patterns: list[ScreenPattern], text: str, whole: bool = False) -> bool:
    for pattern in patterns:
        found = pattern.match(text) if whole else pattern.search(text)
        if found is not None and found is not TIMED_OUT and (not whole or found.end() == len(text)):
            return True
    return False


def _on_one_row(rows: list[str]) -> str:
    """Wrapped rows as one, indented as the first."""
    return rows[0].rstrip() + "".join(f" {row.strip()}" for row in rows[1:])


class Interaction:
    """A runtime's `[interaction]`, compiled."""

    def __init__(self, runtime: str, config: InteractionConfig) -> None:
        self.config = config
        self.hints = _compiled(runtime, "hints", config.hints)
        self.not_footer = _compiled(runtime, "not_footer", config.not_footer)
        self.chrome = _compiled(runtime, "chrome", config.chrome)
        self.under_choices = _compiled(runtime, "under_choices", config.under_choices)
        self.new_hint = _compiled(runtime, "new_hint", [config.new_hint] if config.new_hint else [])
        self.footer_signs = _compiled(runtime, "footer_signs", config.footer_signs)

    @property
    def declared(self) -> bool:
        return bool(self.hints)

    def is_chrome(self, line: str) -> bool:
        text = line.strip()
        return bool(text) and len(text) <= MAX_FOOTER_CHARS and _any(self.chrome, text)

    def without_own(self, lines: list[str]) -> list[str]:
        """`lines`, from under a list, without what a dialog of its own draws there: each `under_choices` line and the
        rest of its paragraph (it wraps in a narrow pane)."""
        kept: list[str] = []
        own = False
        for line in lines:
            own = bool(line.strip()) and (own or _any(self.under_choices, line.strip()))
            if not own:
                kept.append(line)
        return kept

    def is_footer(self, line: str) -> bool:
        """Key hints only, joined by "·": each part a whole hint, none `not_footer`, the line no chrome."""
        text = line.strip()
        if not self.hints or not text or len(text) > MAX_FOOTER_CHARS or self.is_chrome(text):
            return False
        parts = [part.strip() for part in text.split(HINT_SEPARATOR)]
        if any(not part for part in parts):
            return False
        return all(self._is_hint(part) for part in parts)

    def wraps(self, lines: list[str], at: int, widest: int, text: str = "") -> bool:
        """Whether the footer at line `at` goes on in the next: broken at a "·", or inside a hint ("esc to"); or in what
        could be a whole one, when its next word had no room left in a pane at least `widest` wide. Words after a footer
        sign are not its own, however full its line. `text`: the footer down to there, when it began further up: what a
        row says alone ("to cancel") does not tell that its hint ends there."""
        dot, line, below = HINT_SEPARATOR.strip(), text or lines[at].strip(), lines[at + 1].strip()
        if line.endswith(dot) or below.startswith(dot):
            return True
        said = line.split(HINT_SEPARATOR)[-1].strip()
        if _any(self.footer_signs, said, whole=True):
            return False
        if not _any(self.hints, said, whole=True) and not (self.new_hint and _any(self.new_hint, said, whole=True)):
            return True
        return cells(lines[at].rstrip()) + 1 + cells(below.split()[0]) >= widest

    def _joins(self, lines: list[str], first: int, last: int, widest: int) -> str | None:
        """Rows `first` to `last` as one, when each but the last goes on in the next (`wraps`); else None."""
        text = lines[first].strip()
        for at in range(first, last):
            if not self.wraps(lines, at, widest, text):
                return None
            text = f"{text} {lines[at + 1].strip()}"
        return text

    def _footer_to(self, lines: list[str], last: int, widest: int, is_rule: Callable[[str], bool]) -> int | None:
        """The first row of the footer that ends at line `last`, however many rows it is wrapped over; None when none
        does: rows with none blank between them that are key hints as a whole, each going on in the next (`wraps`)."""
        size, found = -1, None
        for at in range(last, -1, -1):
            size += 1 + len(lines[at].strip())
            if self._ends(lines, at, is_rule) or size > MAX_FOOTER_CHARS:
                break
            text = self._joins(lines, at, last, widest)
            if text is not None and (self.is_footer(text) or self.new_hints(text)):
                found = at
        return found

    def _ends(self, lines: list[str], at: int, is_rule: Callable[[str], bool]) -> bool:
        line = lines[at]
        return not line.strip() or is_rule(line) or (self.is_chrome(line) and not self._is_part(lines, at))

    def _is_part(self, lines: list[str], at: int) -> bool:
        """Whether the chrome at line `at`, a key hint of its own, is a row of a wrapped footer: the row right above it
        breaks at a "·" or is key hints, or the one right below starts with a "·"."""
        dot = HINT_SEPARATOR.strip()
        if not self._is_hint(lines[at].strip()):
            return False
        above = lines[at - 1].strip() if at else ""
        below = lines[at + 1].strip() if at + 1 < len(lines) else ""
        return above.endswith(dot) or below.startswith(dot) or self.is_footer(above)

    def _is_hint(self, said: str) -> bool:
        return _any(self.hints, said, whole=True) and not _any(self.not_footer, said)

    def joined(self, lines: list[str], is_rule: Callable[[str], bool], widest: int = 0) -> list[str]:
        """`lines`, where a dialog can be, with the footer at their bottom on one row, however many rows a narrow pane
        wrapped it over (`_footer_to`): done once, so every rule and reader after it knows footers of one row only.
        Under it only blank lines, chrome and lines across the pane (`is_rule`). Other lines stay as they are.
        `widest`: that of the dialog, when `lines` are a part of it."""
        last = next((i for i in range(len(lines) - 1, -1, -1) if not self._ends(lines, i, is_rule)), None)
        if not self.hints or last is None:
            return lines
        first = self._footer_to(lines, last, max(widest, *map(cells, lines)), is_rule)
        if first is None or first == last:
            return lines
        return [*lines[:first], _on_one_row(lines[first : last + 1]), *lines[last + 1 :]]

    def new_hints(self, line: str) -> list[str]:
        """The hints not known yet of a footer on one row (`joined`). None there: it is no footer, or it has none."""
        text = line.strip()
        if not self.new_hint or not text or self.is_chrome(text) or len(text) > MAX_FOOTER_CHARS:
            return []
        parts = [part.strip() for part in text.split(HINT_SEPARATOR)]
        new = [part for part in parts if not _any(self.hints, part, whole=True)]
        if any(_any(self.not_footer, part) for part in parts) or not all(
            _any(self.new_hint, p, whole=True) for p in new
        ):
            return []
        return new if any(_any(self.footer_signs, part, whole=True) for part in parts) else []

    def quiet_below(self, lines: list[str], after: int) -> bool:
        """Only blank lines and chrome below line `after`."""
        return all(not line.strip() or self.is_chrome(line) for line in lines[after + 1 :])

    def footer_line(self, lines: list[str]) -> int | None:
        """The live footer at the bottom of `lines` (`joined`), or None: the lowest line that is neither blank nor
        chrome."""
        at = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].strip() and not self.is_chrome(lines[i])), None)
        return at if at is not None and self.is_footer(lines[at]) else None

    def held_footer(self, lines: list[str], is_rule: Callable[[str], bool]) -> str | None:
        """The first footer of known hints among `lines`, on one row, or None: what follows an input box never holds
        one. How wide its pane is does not count here: a dialog taken for a box would be typed into."""
        for last, line in enumerate(lines):
            if self.is_footer(line):
                return line.strip()
            if self._ends(lines, last, is_rule) or not (last + 1 == len(lines) or self._ends(lines, last + 1, is_rule)):
                continue
            first = self._footer_to(lines, last, 0, is_rule)
            if first is not None and self.is_footer(said := _on_one_row(lines[first : last + 1])):
                return said.strip()
        return None

    @staticmethod
    def keys_of(footer: str) -> list[str]:
        """A footer's keys alone ("esc", "ctrl+x"): each hint's words before its " to ", lower-cased, capped."""
        keys = [part.strip().split(" to ", 1)[0].strip().lower()[:20] for part in footer.split(HINT_SEPARATOR)]
        return [key for key in keys if key][:8]

    def ends_at_bottom(self, lines: list[str], last: int) -> bool:
        """A block of choices ending at line `last` is the live one: below it only blank lines, chrome and a
        footer, the footer right under the block (blank and chrome lines between: a scroll hint, "↑ 4 more
        lines")."""
        rest = [i for i in range(last + 1, len(lines)) if lines[i].strip() and not self.is_chrome(lines[i])]
        if not rest:
            return self.quiet_below(lines, last)
        return self.is_footer(lines[rest[0]]) and self.quiet_below(lines, rest[0])
