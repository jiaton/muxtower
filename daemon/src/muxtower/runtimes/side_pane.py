"""A side pane that an agent draws beside its chat (Claude Code: a plugin's), its edge a column of one character."""

import re

from muxtower.runtimes.cells import cells

# Colours, and links (`capture-pane -e` writes each one's address), which tmux ends with ESC \\ and others with BEL.
ANSI = re.compile(r"\x1b\[[0-9;:?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
ACROSS = "─▔"  # what a line across the whole pane is drawn with: the input box's edge, a dialog's


def without_side_pane(screen: str, edge: str, width: int | None) -> tuple[str, int | None]:
    """The chat left of a side pane, and how wide it is drawn. The pane is told by its `edge`: in one column on every
    row from the top, down to the last (a dialog is drawn beside it) or to a line that crosses that column (the input
    box, under both, or a dialog over both: those keep the screen's `width`). A table or a frame in the chat ends
    before either. `screen` may have its colours, which stay."""
    if edge not in screen.partition("\n")[0]:
        return screen, width
    rows = screen.rstrip().splitlines()
    plain = [ANSI.sub("", row) for row in rows]
    columns = _columns(plain[0], edge)
    for end, row in enumerate(plain):
        here = _columns(row, edge)
        ended = columns - here
        columns &= here
        crossed = {c for c in ended if _at(row, c) in tuple(ACROSS)} if row[:1] in tuple(ACROSS) else set()
        if found := _right_of_words(plain[:end], crossed):
            return "\n".join([*(_left(line, found) for line in rows[:end]), *rows[end:]]), width
        if not columns:
            return screen, width
    found = _right_of_words(plain, columns)
    return ("\n".join(_left(line, found) for line in rows), found) if found else (screen, width)


def _columns(row: str, edge: str) -> set[int]:
    """The columns that character is in."""
    found, taken = set(), 0
    for char in row:
        if char == edge:
            found.add(taken)
        taken += cells(char)
    return found


def _at(row: str, column: int) -> str:
    """The character in that column; "" past the row's end."""
    if row.isascii():
        return row[column : column + 1]
    taken = 0
    for char in row:
        if taken >= column:
            return char
        taken += cells(char)
    return ""


def _right_of_words(rows: list[str], columns: set[int]) -> int:
    """The first of `columns` with the chat left of it; 0: none."""
    if not columns:
        return 0
    first = min((len(row) - len(row.lstrip()) for row in rows if row.strip()), default=0)
    return min((column for column in columns if column > first), default=0)


def _left(row: str, column: int) -> str:
    """What is left of a column, and every colour code of the row: the next rows go on in them."""
    kept, taken, at = [], 0, 0
    for code in [*ANSI.finditer(row), None]:
        for char in row[at : code.start() if code else len(row)]:
            if taken < column:
                kept.append(char)
            taken += cells(char)
        if code:
            kept.append(code.group())
            at = code.end()
    return "".join(kept).rstrip()
