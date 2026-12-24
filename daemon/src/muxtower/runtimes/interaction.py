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
        return all(_any(self.hints, part, whole=True) and not _any(self.not_footer, part) for part in parts)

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

    def joined(self, lines: list[str], is_rule: Callable[[str], bool]) -> list[str]:
        """`lines`, where a dialog can be, with the footer at their bottom on one row, however many rows a narrow pane
        wrapped it over: the one place that puts it together, for every rule and reader after it. It is the last rows
        with none blank between them that are key hints as a whole, each but the last going on in the next (`wraps`).
        Under it only blank lines, chrome and lines across the pane (`is_rule`). Other lines stay as they are."""

        def ends(line: str) -> bool:
            return not line.strip() or self.is_chrome(line) or is_rule(line)

        last = next((i for i in range(len(lines) - 1, -1, -1) if not ends(lines[i])), None)
        if not self.hints or last is None:
            return lines
        widest = max(map(cells, lines))
        size, found = len(lines[last].strip()), None
        for at in range(last - 1, -1, -1):
            size += 1 + len(lines[at].strip())
            if ends(lines[at]) or size > MAX_FOOTER_CHARS:
                break
            text = self._joins(lines, at, last, widest)
            if text is not None and (self.is_footer(text) or self.new_hints([text], widest)):
                found = at, text
        if found is None:
            return lines
        first, text = found
        indent = lines[first][: len(lines[first]) - len(lines[first].lstrip())]
        return [*lines[:first], indent + text, *lines[last + 1 :]]

    def new_hints(self, under: list[str], widest: int) -> list[str]:
        """The hints not known yet of the footer that is all there is under a list (`under`), but for blank lines and
        chrome: one line, or two when wrapped (`wraps`). None there: no such footer, or it has none."""
        rows = [i for i, line in enumerate(under) if line.strip() and not self.is_chrome(line)]
        if not self.new_hint or len(rows) not in (1, 2):
            return []
        if len(rows) == 2 and (rows[1] != rows[0] + 1 or not self.wraps(under, rows[0], widest)):
            return []
        text = " ".join(under[i].strip() for i in rows)
        parts = [part.strip() for part in text.split(HINT_SEPARATOR)] if len(text) <= MAX_FOOTER_CHARS else []
        new = [part for part in parts if not _any(self.hints, part, whole=True)]
        if any(_any(self.not_footer, part) for part in parts) or not all(
            _any(self.new_hint, p, whole=True) for p in new
        ):
            return []
        return new if any(_any(self.footer_signs, part, whole=True) for part in parts) else []

    def ends_in_footer(self, lines: list[str], widest: int) -> bool:
        """The last line, or the last two, are a footer, with hints not known yet or without."""
        last = len(lines) - 1
        starts = [at for at in (last, last - 1) if at >= 0 and lines[at].strip()]
        return any(self.footer_ends(lines, at) == last or bool(self.new_hints(lines[at:], widest)) for at in starts)

    def footer_ends(self, lines: list[str], at: int) -> int | None:
        """The last line of a footer starting at `at`: that line alone, or it and the next joined (a footer the
        screen wrapped), the two as a whole passing the predicate; None when no footer starts there."""
        if self.is_footer(lines[at]):
            return at
        if (
            at + 1 < len(lines)
            and lines[at].strip()
            and self.is_footer(lines[at].strip() + " " + lines[at + 1].strip())
        ):
            return at + 1
        return None

    def quiet_below(self, lines: list[str], after: int) -> bool:
        """Only blank lines and chrome below line `after`."""
        return all(not line.strip() or self.is_chrome(line) for line in lines[after + 1 :])

    def footer_line(self, lines: list[str]) -> int | None:
        """The first line of the live footer at the bottom of `lines`, or None."""
        if not self.hints:
            return None
        for at in range(len(lines) - 1, -1, -1):
            if not lines[at].strip() or self.is_chrome(lines[at]):
                continue
            if self.is_footer(lines[at]):
                return at if self.quiet_below(lines, at) else None
            # The second line of a wrapped footer: its first line starts one above.
            if at > 0 and lines[at - 1].strip() and self.is_footer(lines[at - 1].strip() + " " + lines[at].strip()):
                return at - 1 if self.quiet_below(lines, at) else None
            return None  # the lowest line that is neither blank nor chrome is no footer
        return None

    def held_footer(self, lines: list[str]) -> str | None:
        """The first footer among `lines` (alone, or wrapped over two, joined), or None: what follows an input box
        never holds one."""
        if not self.hints:
            return None
        for i in range(len(lines)):
            end = self.footer_ends(lines, i)
            if end is not None:
                return " ".join(line.strip() for line in lines[i : end + 1])
        return None

    def holds_footer(self, lines: list[str]) -> bool:
        return self.held_footer(lines) is not None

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
        end = self.footer_ends(lines, rest[0])
        return end is not None and self.quiet_below(lines, end)
