"""Ghost text in an agent's input box: a placeholder or a suggested prompt the agent draws in its empty box, in a
style of its own, that nobody typed (`SubmitConfig.ghost`, `LayoutConfig.ghost`). Read on a capture with colours, with
tmux's cursor."""

import re
import unicodedata
from typing import Annotated

from pydantic import BaseModel, Field, StrictBool, field_validator, model_validator

from muxtower.matching import TIMED_OUT, BoundedPattern
from muxtower.runtimes.kinds import ATOMIC, MERGE_SET

_SGR = re.compile(r"\x1b\[([0-9;]*)m")
_ANY_SGR = re.compile(r"\x1b\[([0-9;:]*)m")
_GRAPHEME = BoundedPattern(r"\X\Z")
BASIC_COLOURS = frozenset([*range(30, 38), *range(90, 98)])


class GhostConfig(BaseModel):
    """How the agent draws ghost text, as the terminal gets it: every visible character of the box in one of
    these styles (faint, or a declared foreground colour), nothing in reverse video but a cursor on the first
    cell, and, with `cursor_at_start`, the terminal's cursor on the box text's first cell (typed text has the
    cursor after it). Text typed there is drawn otherwise, so a box holding real text, or real text with a ghost
    tail, still holds text. Without it only `placeholder` says the box is empty."""

    # SGR 2 (faint, "dim").
    faint: StrictBool = True
    # 16-colour foreground codes (30–37, 90–97: 90 is "bright black", the usual grey).
    colours: Annotated[list[int], MERGE_SET] = Field(default_factory=list)
    # 256-colour indexes (`38;5;n`).
    palette: Annotated[list[int], MERGE_SET] = Field(default_factory=list)
    # Truecolour (`38;2;r;g;b`): a grey whose components each lie in [low, high] and differ by at most `rgb_spread`.
    rgb_grey: Annotated[list[int] | None, ATOMIC] = None
    rgb_spread: int = Field(default=12, ge=0, le=255)
    cursor_at_start: StrictBool = True

    @field_validator("colours")
    @classmethod
    def basic(cls, codes: list[int]) -> list[int]:
        if any(c not in BASIC_COLOURS for c in codes):
            raise ValueError("colours are 16-colour foreground codes: 30–37, 90–97")
        return codes

    @field_validator("palette")
    @classmethod
    def indexes(cls, codes: list[int]) -> list[int]:
        if any(not 0 <= c <= 255 for c in codes):
            raise ValueError("palette holds 256-colour indexes: 0–255")
        return codes

    @field_validator("rgb_grey")
    @classmethod
    def band(cls, band: list[int] | None) -> list[int] | None:
        if band is not None and (len(band) != 2 or not 0 <= band[0] <= band[1] <= 255):
            raise ValueError("rgb_grey is [low, high], 0 ≤ low ≤ high ≤ 255")
        return band

    @model_validator(mode="after")
    def some_style(self) -> "GhostConfig":
        if not (self.faint or self.colours or self.palette or self.rgb_grey):
            raise ValueError("a ghost needs a style: faint, colours, palette or rgb_grey")
        return self


class _Pen:
    """The SGR state a character is drawn with, as far as a ghost is concerned."""

    def __init__(self) -> None:
        self.faint = self.inverse = False
        self.fg: tuple[int, ...] | None = None  # (code,) / (5, n) / (2, r, g, b)

    def apply(self, params: str) -> bool:
        """False on a sequence it cannot read (then nothing is believed)."""
        codes = iter(params.split(";") if params else ["0"])
        for param in codes:
            if not param.isdigit():
                return False
            code = int(param)
            if code == 0:
                self.faint = self.inverse = False
                self.fg = None
            elif code == 2:
                self.faint = True
            elif code == 22:
                self.faint = False
            elif code == 7:
                self.inverse = True
            elif code == 27:
                self.inverse = False
            elif code == 39:
                self.fg = None
            elif code in BASIC_COLOURS:
                self.fg = (code,)
            elif code in (38, 48, 58):
                mode = next(codes, "")
                size = {"5": 1, "2": 3}.get(mode)
                if size is None:
                    return False
                parts = [next(codes, "") for _ in range(size)]
                if not all(p.isdigit() for p in parts):
                    return False
                if code == 38:
                    self.fg = (int(mode), *map(int, parts))
            # anything else (bold, italic, underline, background…) does not change what a ghost is
        return True


def cells(text: str) -> int:
    """Terminal cells `text` takes: wide (CJK) 2, combining 0, else 1."""
    # East Asian Ambiguous counts as 1: where tmux counts it as 2, the cursor test fails safe ("typed").
    width = 0
    for ch in text:
        if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
            continue
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def _pen_after(lines: list[str], pen: _Pen | None) -> _Pen | None:
    """The pen that the line under `lines` opens with, `pen` being theirs: tmux writes a style where it changes, not
    again on each line. None while that is not known: after a sequence it cannot read, up to the next reset."""
    pen = _copy(pen) if pen else None
    for line in lines:
        for found in _ANY_SGR.finditer(line):
            # An underline's shape and colour, the only ones tmux writes with ":", are none of a ghost's.
            params = ";".join(p for p in found[1].split(";") if not p.startswith(("4:", "58:")))
            if not params and found[1]:
                continue
            if params.partition(";")[0] in ("", "0"):
                pen = _Pen()
            if pen is not None and not pen.apply(params):
                pen = None
    return pen


def _drawn(raw: str, pen: _Pen | None = None) -> list[tuple[str, _Pen]] | None:
    """Each character of a captured line with the pen it is drawn with, `pen` where the line opens (`_pen_after`);
    None on an escape it cannot read."""
    pen = pen or _Pen()
    out: list[tuple[str, _Pen]] = []
    pos = 0
    while pos < len(raw):
        if raw[pos] == "\x1b":
            found = _SGR.match(raw, pos)
            if found is None:
                return None
            pen = _copy(pen)
            if not pen.apply(found[1]):
                return None
            pos = found.end()
            continue
        out.append((raw[pos], pen))
        pos += 1
    return out


def faint_at(raw: str, start: int, end: int) -> bool:
    """Whether what shows from character `start` to `end` of a captured line is all drawn faint, but for a cursor over
    its first character."""
    drawn = _drawn(raw)
    if drawn is None:
        return False
    shown = [(n, pen) for n, (ch, pen) in enumerate(drawn[start:end]) if not ch.isspace()]
    return any(pen.faint for _, pen in shown) and all(pen.faint or (n == 0 and pen.inverse) for n, pen in shown)


def _copy(pen: _Pen) -> _Pen:
    new = _Pen()
    new.faint, new.inverse, new.fg = pen.faint, pen.inverse, pen.fg
    return new


def _styled(config: GhostConfig, pen: _Pen) -> bool:
    if pen.inverse:
        return False
    if config.faint and pen.faint:
        return True
    fg = pen.fg
    if fg is None:
        return False
    if len(fg) == 1:
        return fg[0] in config.colours
    if fg[0] == 5:
        return fg[1] in config.palette
    if config.rgb_grey is None:
        return False
    low, high = config.rgb_grey
    rgb = fg[1:]
    return all(low <= c <= high for c in rgb) and max(rgb) - min(rgb) <= config.rgb_spread


def ghost_only(
    config: GhostConfig,
    raw: list[str],
    first: int,
    start: int,
    last: int,
    cursor: tuple[int, int] | None,
    *,
    carried: bool = False,
) -> bool:
    """Whether the box text, from character `start` of captured line `first` through line `last`, is all ghost:
    at least one visible character, every one drawn in a ghost style, and nothing in reverse video but a cursor
    on the first cell. With `cursor_at_start`, tmux's cursor (x, y) must sit on that first cell: unknown, no.
    `carried`: a style goes on from line to line until it is closed, as tmux writes it, from above the box too. Without
    it each line opens plain, so a text of several lines whose style is written once is no ghost: the safe reading for
    an agent that can draw a draft faint with its whole box."""
    if config.cursor_at_start:
        prefix = _drawn(raw[first])
        if cursor is None or prefix is None or cursor != (cells("".join(c for c, _ in prefix[:start])), first):
            return False
    seen = False
    opens = _pen_after(raw[:first], _Pen()) if carried else _Pen()
    for i in range(first, last + 1):
        if opens is None:
            return False
        drawn = _drawn(raw[i], opens) if i < len(raw) else []
        opens = _pen_after(raw[i : i + 1], opens) if carried else _Pen()
        if drawn is None:
            return False
        if i == first:
            drawn = drawn[start:]
            # A cursor drawn by the agent itself: reverse video over the first grapheme (a blank one too).
            head = 0
            while head < len(drawn) and drawn[head][1].inverse:
                head += 1
            under = "".join(c for c, _ in drawn[:head])
            if head:
                matched = _GRAPHEME.match(under)
                if matched is None or matched is TIMED_OUT:
                    return False
                drawn = drawn[head:]
        for ch, pen in drawn:
            if pen.inverse:  # a cursor anywhere else: at the end of typed text
                return False
            if ch.isspace():
                continue
            if not _styled(config, pen):
                return False
            seen = True
    return seen
