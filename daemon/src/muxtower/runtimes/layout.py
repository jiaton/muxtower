"""Where things are on an agent's screen, found by what lines are, never by how many there are (`[layout]` of a runtime
file): the block at the bottom (the input box, or a menu drawn the same way), and the last item of the conversation
above it. The same words read the same at any width or height, however long the draft, the status bar or the error.

A line that fits nothing means "not known", not a guess: no input box, then."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from pydantic import BaseModel, field_validator

from muxtower.matching import TIMED_OUT, Unfinished
from muxtower.runtimes.cells import cells, cut
from muxtower.runtimes.ghost import GhostConfig
from muxtower.runtimes.kinds import MERGE_TABLE
from muxtower.runtimes.patterns import MULTILINE, ScreenPattern


class LayoutConfig(BaseModel):
    """`bottom`, `under`, `closing`, `above`, `draft` and `item` are matched at the start of one line each; `composer`,
    `not_composer`, `typed` and `aside` against a whole block, where a wrapped line's break is any other space."""

    bottom: str  # the line the block at the bottom opens with: the last such line
    # What every line below it (below `closing`, with one) looks like, down to the last: else it is no block at the
    # bottom.
    under: str
    # For a box with an edge under it: that line. What is below it is the status bar (`RuleConfig.status_bar`).
    closing: str | None = None
    above: str | None = None  # with `closing`: the line right above the box, no part of the conversation
    # With `closing`: what `above` and `closing` look like while a draft too long for the box scrolls inside it, and
    # more of it is above or below what shows; from the pane's left edge. Under `more_above` the box opens on the next
    # line, whatever that says.
    more_above: str | None = None
    more_below: str | None = None
    draft: str = r"[ \t]|$"  # with `closing`: the lines between the box's first and its edge
    composer: str  # matched at the block's start: it is the input box
    not_composer: str | None = None  # searched in the block: a dialog drawn like one (a cursor on a choice, its keys)
    # What is typed in that block, group 1, matched at its start: read whatever it says, a dialog's words too. It also
    # tells a draft from a dialog. Without it, `SubmitConfig.box` does both.
    typed: str | None = None
    # The box has an edge at the left of each line (what `bottom` matches) and one under it (`closing`) as wide as the
    # box: `typed` is matched on what is between them, so neither the edges nor what a wide pane draws beside the box is
    # taken for a draft.
    framed: bool = False
    # What an empty box shows in place of a draft, in the agent's own words: matched on all that is typed, each run of
    # spaces one space. For an agent whose hint is told by nothing better (`SubmitConfig.placeholder`: its colour).
    hint: str | None = None
    # The same told by how it is drawn and where the cursor is, whatever its words (`runtimes/ghost.py`): for a runtime
    # without a `[submit]`, whose `ghost` says it otherwise; it turns on nothing of that. Over a dialog that
    # `not_composer` names it stays text, and refuses what is sent; over any other the box reads empty, as one with
    # nothing in it does. A style goes on from line to line here (`ghost_only`, `carried`).
    ghost: Annotated[GhostConfig | None, MERGE_TABLE] = None
    # The same block in the agent's shell mode, where what is typed runs as a command: it opens with `mark` in the place
    # of `sign` (both plain text), and `shell` is matched at its start. It then reads as the input box opened with
    # `sign`, holding all it shows, its mark first: never empty. All three, or none; for a `framed`
    # box `shell` alone, matched on what is between its edges (its last line names the mode).
    shell: str | None = None
    mark: str | None = None
    sign: str | None = None
    item: str  # the line an item of the conversation starts with
    aside: str | None = None  # matched at an item's start: no item, drawn like one (messages waiting to be sent)

    # The line a dialog opens with, drawn from the pane's left edge to its right one: what a dialog quotes is indented,
    # so no line of that reaches both.
    dialog: str | None = None
    # A dialog with no such line, drawn right under the owner's last message and indented as a long draft is: searched
    # in the whole screen, anchored at its end (its own choices, then its footer; a draft has the box's under it).
    dialog_end: str | None = None
    # The rule with the session's name in it that closes a dialog, right under its footer and the last line on the
    # screen: matched from the pane's left edge. The input box's top rule can look the same, over the box.
    named_end: str | None = None
    # The same rule where a long name leaves few of its own characters before it, or none: taken only when it fills the
    # pane exactly, whose width is known. (`named_end` asks for no width: a joined emoji measures wider than drawn.)
    # It is also the input box's top rule with such a name, in place of `above`: only when as wide as the box's edge.
    named_edge: str | None = None

    # The agent shows the terminal's text cursor only where something is typed, never in a dialog of choices: while it
    # shows, words that read like one are in the owner's draft. `typed_dialog`: a dialog that takes typing and has
    # choices too, by its end: searched in the whole screen, anchored there (a draft has the status line under it).
    dialogs_hide_cursor: bool = False
    typed_dialog: str | None = None

    @field_validator(
        "bottom",
        "under",
        "closing",
        "above",
        "more_above",
        "more_below",
        "draft",
        "composer",
        "not_composer",
        "typed",
        "hint",
        "shell",
        "mark",
        "sign",
        "item",
        "aside",
        "dialog",
        "dialog_end",
        "named_end",
        "named_edge",
        "typed_dialog",
    )
    @classmethod
    def not_empty(cls, pattern: str | None) -> str | None:
        if pattern == "":
            raise ValueError("an empty pattern fits every line")
        return pattern


@dataclass(frozen=True)
class Read:
    composer: int | None  # the line the input box starts on; None: it does not show, or that is not known
    last_item: list[str]  # the conversation's last item, down to what is no part of it; its end, where it starts above
    status: list[str] | None = None  # what is under the box's edge; None: no box, or one that has none


class PlainLines(list[str]):
    """Lines as `Layout.plain` gives them: not gone through again by the next reader."""


def _fits(pattern: ScreenPattern, text: str) -> bool:
    found = pattern.match(text)
    return found is not None and found is not TIMED_OUT


class Layout:
    def __init__(self, runtime: str, config: LayoutConfig) -> None:
        def one(field: str, pattern: str) -> ScreenPattern:
            return ScreenPattern(f"{runtime}: layout.{field}", pattern, MULTILINE)

        self.bottom, self.under = one("bottom", config.bottom), one("under", config.under)
        self.composer, self.item = one("composer", config.composer), one("item", config.item)
        self.not_composer = one("not_composer", config.not_composer) if config.not_composer else None
        self.closing = one("closing", config.closing) if config.closing else None
        self.above = one("above", config.above) if config.above else None
        self.more_above = one("more_above", config.more_above) if config.more_above else None
        self.more_below = one("more_below", config.more_below) if config.more_below else None
        self.draft = one("draft", config.draft)
        self.typed = one("typed", config.typed) if config.typed else None
        self.framed = config.framed
        has_mark = config.framed or (config.mark and config.sign)
        self.hint = one("hint", config.hint) if config.hint else None
        self.ghost = config.ghost
        self.shell = one("shell", config.shell) if config.shell and has_mark else None
        self.mark, self.sign = config.mark or "", config.sign or ""
        self.aside = one("aside", config.aside) if config.aside else None
        self.dialog = one("dialog", config.dialog) if config.dialog else None
        self.dialog_end = one("dialog_end", config.dialog_end) if config.dialog_end else None
        self.named_end = one("named_end", config.named_end) if config.named_end else None
        self.named_edge = one("named_edge", config.named_edge) if config.named_edge else None
        self.dialogs_hide_cursor = config.dialogs_hide_cursor
        self.typed_dialog = one("typed_dialog", config.typed_dialog) if config.typed_dialog else None

    def patterns(self) -> list[ScreenPattern]:
        found = [
            self.bottom,
            self.under,
            self.composer,
            self.item,
            self.not_composer,
            self.typed,
            self.hint,
            self.shell,
            self.aside,
        ]
        found += [self.closing, self.above, self.draft, self.dialog, self.dialog_end, self.named_end, self.named_edge]
        found += [self.more_above, self.more_below, self.typed_dialog]
        return [p for p in found if p is not None]

    def _is_edge(self, line: str) -> bool:
        """The box's lower edge."""
        if self.closing is not None and _fits(self.closing, line):
            return True
        return self._ends_scrolled(line)

    def _opens_scrolled(self, line: str) -> bool:  # at the pane's left edge: most lines of a draft are not looked at
        return self.more_above is not None and not line[:1].isspace() and _fits(self.more_above, line)

    def _ends_scrolled(self, line: str) -> bool:
        return self.more_below is not None and not line[:1].isspace() and _fits(self.more_below, line)

    def is_scrolled(self, lines: list[str]) -> bool:
        """Whether the input box shows a part of its draft only: what is typed in it is not known then."""
        if not any(self._opens_scrolled(line) or self._ends_scrolled(line) for line in lines):
            return False  # before the slower look for the box
        at = self.block(lines)
        if at is None:
            return False
        if at and self._opens_scrolled(lines[at - 1]):
            return True
        edge = next((n for n in range(at, len(lines)) if self._is_edge(lines[n])), None)
        return edge is None or self._ends_scrolled(lines[edge])

    def read(self, lines: list[str]) -> Read:
        block, lines = self.block(lines), self.plain(lines)
        composer = block if block is not None and self._is_box(lines, block) else None
        if block is None or self.closing is None:
            return Read(composer, self._last_item(lines[:block]))
        edge = next((at for at in range(block, len(lines)) if self._is_edge(lines[at])), None)
        if edge is None:  # out of time since `block` saw it
            return Read(None, self._last_item(lines[:block]))
        return Read(composer, self._last_item(lines[: block - 1 if self.above else block]), lines[edge + 1 :])

    def dialog_top(self, lines: list[str], width: int | None, is_choice: Callable[[str], bool]) -> int | None:
        """The line the dialog at the bottom opens with, the pane being `width` cells wide. None when that is not known:
        no such line below the conversation's last item (`is_choice`: a cursor on a choice, drawn like an item, is
        none), two of them, a pane whose width is not known, or one resized and not drawn again."""
        if self.dialog is None or width is None:
            return None
        top: int | None = None
        for at in range(len(lines) - 1, -1, -1):
            opens, item = self.dialog.match(lines[at]), self.item.match(lines[at])
            if opens is TIMED_OUT or item is TIMED_OUT:
                return None
            if item is not None and not is_choice(lines[at]):
                return top
            if opens is None or cells(lines[at].rstrip()) != width:
                continue
            if top is not None:
                return None
            top = at
        return top

    def is_dialog_line(self, line: str) -> bool:
        return self.dialog is not None and _fits(self.dialog, line)

    def is_named_end(self, line: str, width: int | None) -> bool:
        if self.named_end is not None and _fits(self.named_end, line):
            return True
        return self.named_edge is not None and cells(line.rstrip()) == width and _fits(self.named_edge, line)

    def ends_in_dialog(self, lines: list[str]) -> bool:
        found = self.dialog_end.search("\n".join(lines).rstrip()) if self.dialog_end is not None else None
        return found is not None and found is not TIMED_OUT

    def only_typed(self, lines: list[str]) -> bool:
        """Whether a screen whose text cursor shows has no dialog of choices (`LayoutConfig.dialogs_hide_cursor`)."""
        if not self.dialogs_hide_cursor:
            return False
        found = self.typed_dialog.search("\n".join(lines).rstrip()) if self.typed_dialog is not None else None
        return found is None or found is TIMED_OUT

    def is_item(self, line: str) -> bool:
        return _fits(self.item, line)

    def item_above(self, lines: list[str], at: int) -> list[str]:
        """The conversation's item that ends right above line `at`; empty when none starts on the screen."""
        start = next((i for i in range(at - 1, -1, -1) if _fits(self.item, lines[i])), None)
        return [] if start is None else lines[start:at]

    def under_items(self, lines: list[str], is_choice: Callable[[str], bool]) -> list[str]:
        """What shows below the line the conversation's last item starts on; all of it, where none does."""
        for at in range(len(lines) - 1, -1, -1):
            if self.item.match(lines[at]) is not None and not is_choice(lines[at]):
                return lines[at + 1 :]
        return lines

    def has_item(self, lines: list[str], is_choice: Callable[[str], bool]) -> bool:
        return any(self.item.match(line) is not None and not is_choice(line) for line in lines)

    def block(self, lines: list[str]) -> int | None:
        """The line the block at the bottom starts on: the input box, or what is drawn like one."""
        if self.closing is not None:
            framed = self._framed(lines, self.closing)
            return None if framed is None else framed[0]
        for at in range(len(lines) - 1, -1, -1):
            if _fits(self.bottom, lines[at]):
                return at
            if not _fits(self.under, lines[at]):
                return None
        return None

    def box(self, lines: list[str], any_text: bool = False) -> tuple[int, int] | None | Unfinished:
        """The first and the last line of the input box, with the rules it is drawn between, while it shows at the
        bottom. `any_text`: whatever is in it, also what a dialog's cursor row looks like. TIMED_OUT while that is not
        known: "no box" would let a dialog quoted above it be taken for one."""
        at = self.block(lines)
        shown = at is not None and (any_text or self._is_box(lines, at))
        edges = (self.closing, self.above, self.named_edge, self.more_above, self.more_below)
        finders = (self.bottom, self.under, self.draft, self.composer, self.not_composer, *edges)
        if any(p.resting for p in finders if p is not None):
            return TIMED_OUT
        if at is None or not shown:
            return None
        if self.closing is None:
            return at, at
        edge = next((n for n in range(at, len(lines)) if self._is_edge(lines[n])), None)
        if edge is None:  # out of time since `block` saw it
            return TIMED_OUT
        ruled = at > 0 and self.above is not None and _fits(self.above, lines[at - 1])
        return at - 1 if ruled or (at and self._opens_scrolled(lines[at - 1])) else at, edge

    def opens_box(self, line: str) -> bool:
        """Whether `line` can be the input box's first, whatever the lines under it say."""
        return _fits(self.composer, line)

    @property
    def out_of_time(self) -> bool:
        """A pattern that finds the box, a draft in it or a dialog ran out of time: "no box" or "no dialog" is not known
        then (`box`)."""
        finders = (self.bottom, self.under, self.draft, self.composer, self.not_composer, self.typed, self.shell)
        edges = (self.closing, self.above, self.named_edge, self.more_above, self.more_below)
        others = (self.item, self.dialog, self.dialog_end)
        return any(p.resting for p in (*finders, *edges, *others) if p is not None)

    def said_above(self, lines: list[str], box: int) -> int | None:
        """The line the last message of the owner's drawn above the box opens with: the box's own sign."""
        return next((at for at in range(box - 1, -1, -1) if _fits(self.bottom, lines[at])), None)

    def is_open(self, lines: list[str], is_choice: Callable[[str], bool]) -> bool:
        """Whether an input box opens with nothing below it but its draft, its lower edge not drawn yet: a draft's other
        lines are indented, and so is all it quotes."""
        if self.above is None or self.framed:
            return False
        lines = self._without_broken_edge(lines)
        for at in range(len(lines) - 1, 0, -1):
            if not lines[at].strip() or lines[at][0].isspace():
                continue
            if self._opens_scrolled(lines[at]) or self._opens_scrolled(lines[at - 1]):
                return True
            return _fits(self.bottom, lines[at]) and not is_choice(lines[at]) and _fits(self.above, lines[at - 1])
        return False

    def cut_box_edge(self, lines: list[str]) -> int | None:
        """The lower edge of an input box that seems to open above the screen, as in a pane made smaller and not drawn
        again yet: the lowest such line, all above it a draft's and not all blank. The screen's first line can be the
        end of one tmux wrapped, so it need not look like a draft's; one that opens an item of the conversation, not
        with the box's own sign, is above no draft. A dialog's own top rule under the end of a reply looks the same:
        only what is below the edge tells. For a box whose draft scrolls (`more_below`): other agents' dialogs
        close with such a rule."""
        if self.more_below is None:
            return None
        edge = next((at for at in range(len(lines) - 1, -1, -1) if self._is_edge(lines[at])), None)
        if edge is None or self._says_name(lines[edge]):
            return None  # a dialog of a named session closes with that; the box has the name over it
        if not all(_fits(self.under, line) for line in lines[edge + 1 :]):
            return None
        if edge and self.is_item(lines[0]) and not _fits(self.bottom, lines[0]):
            return None
        held = lines[1:edge]
        return edge if any(map(str.strip, held)) and all(_fits(self.draft, line) for line in held) else None

    def _says_name(self, line: str) -> bool:
        return not self._ends_scrolled(line) and self.is_named_end(line, None)

    def _without_broken_edge(self, lines: list[str]) -> list[str]:
        """`lines` down to the lower edge of a box whose draft scrolls, where a pane made narrower broke that edge into
        several lines: no longer one, it closes nothing. From the last line drawn from the pane's left edge up: what is
        left of its rule, its words, and the rule before them. Put together again, they are that edge."""
        if self.more_below is None:
            return lines
        end = next((at for at in range(len(lines) - 1, -1, -1) if lines[at].strip() and not lines[at][0].isspace()), 0)
        if not end:
            return lines
        if end + 1 < len(lines) and lines[end + 1].rstrip().endswith(lines[end][0]):
            end += 1  # broken at a space, which the line under it then starts with
        rule = {lines[end].rstrip()[-1]}
        at = end
        while at and set(lines[at].strip()) == rule:
            at -= 1
        left = "".join(line.strip() for line in lines[at + 1 : end + 1])
        words = [lines[at].strip()]
        while at and lines[at].strip() and lines[at][0] not in rule:
            at -= 1
            words.append(lines[at].strip())
        words.reverse()
        # Broken within a word, or at a space, which is not drawn then.
        whole = [f"{by.join(words)}{gap}{left}" for by in ("", " ") for gap in ("", " ")]
        if not all(words) or not any(_fits(self.more_below, edge) for edge in whole):
            return lines
        while at and set(lines[at - 1].strip()) == rule:
            at -= 1
        return lines[:at]

    def inside(self, lines: list[str], at: int) -> str | None:
        """What `typed` is matched on: the box that starts on line `at`. `framed`: what is between its edges, line for
        line. None when a line under it has such an edge too: that is what shows, and the box further up is only drawn
        in the conversation."""
        if not self.framed or self.closing is None:
            return "\n".join(lines[at:])
        edge = next((n for n in range(at, len(lines)) if _fits(self.closing, lines[n])), None)
        if edge is None or any(self.bottom.match(line) is not None for line in lines[edge + 1 :]):
            return None
        rule = lines[edge].rstrip()
        found = self.closing.match(rule)
        if found is None or found is TIMED_OUT or not found.end():
            return None
        end = found.end()
        while end < len(rule) and rule[end] == rule[found.end() - 1]:
            end += 1
        width, between = cells(rule[:end]), []
        for line in lines[at:edge]:
            left = self.bottom.match(line)
            if left is None or left is TIMED_OUT:
                return None
            between.append(cut(line, width)[left.end() :])
        return "\n".join(between)

    def has_keys(self, lines: list[str], cursor: tuple[int, int] | None) -> bool:
        """Whether what is typed goes into the box that shows: a menu can be drawn over a `framed` one and leave it
        whole, and has tmux's `cursor` (x, y) then. True where that is not said, and for a box with no frame."""
        if not self.framed or self.closing is None or cursor is None:
            return True
        framed = self._framed(lines, self.closing)
        return framed is not None and framed[0] <= cursor[1] < framed[1]

    def is_hint(self, typed: str) -> bool:
        return self.hint is not None and _fits(self.hint, " ".join(typed.split()))

    def plain(self, lines: list[str]) -> list[str]:
        """`lines` with the input box as it is mostly drawn: a plain rule over it, where a long name takes that one, and
        its usual sign, where it is in shell mode. Whatever looks for the box, or for what is typed in it, looks here:
        all find the same one."""
        if isinstance(lines, PlainLines):
            return lines
        lines = PlainLines(self._plain_top(lines))
        if not self.framed and (at := self.shell_at(lines)) is not None:
            lines[at] = f"{self.sign} {lines[at].rstrip()}"
        return lines

    def shell_at(self, lines: list[str]) -> int | None:
        """The line the input box starts on, while it is in shell mode."""
        if self.shell is None or not any(line.startswith(self.mark) for line in lines):  # before the slower look
            return None
        at = self.block(lines)
        box = None if at is None else self.inside(lines, at)
        return at if box is not None and _fits(self.shell, box) else None

    def _plain_top(self, lines: list[str]) -> list[str]:
        """`lines` with the input box's top rule as a session with a short name, or none, has it: a long name in it
        leaves too little of the rule for `above`."""
        if self.closing is None or self.above is None or self.named_edge is None:
            return lines
        edge = next((at for at in range(len(lines) - 1, -1, -1) if self._is_edge(lines[at])), 0)
        end = lines[edge].rstrip()[-1:] if edge else ""
        # Told by their ends first, both a rule's: a tall draft is not gone through for a screen with no such line.
        if not any(line.rstrip().endswith(end) and _fits(self.named_edge, line) for line in lines[:edge]):
            return lines
        framed = self._framed(lines, self.closing)
        if framed is None or _fits(self.above, lines[framed[0] - 1]) or self._opens_scrolled(lines[framed[0] - 1]):
            return lines
        at, edge = framed
        rule = lines[edge] if _fits(self.closing, lines[edge]) else end * cells(lines[edge].rstrip())
        return [*lines[: at - 1], rule, *lines[at:]]

    def _framed(self, lines: list[str], closing: ScreenPattern) -> tuple[int, int] | None:
        """From the last edge up to the line the box opens with, over edges in the status bar: that line, the edge."""
        edge: int | None = None
        seen = 0  # from this line down to the edge all are a draft's: looked at once, however many lines `bottom` fits
        for at in range(len(lines) - 1, -1, -1):
            if self._is_edge(lines[at]):
                edge = seen = at
            elif edge is None:
                if not _fits(self.under, lines[at]):
                    return None
            elif self._opens_scrolled(lines[at]):
                # The line under it has the box's sign in shell mode only.
                first, *rest = lines[at + 1 : edge] or [""]
                held = (_fits(self.draft, first) or _fits(self.bottom, first)) and at + 1 < edge
                return (at + 1, edge) if held and all(_fits(self.draft, line) for line in rest) else None
            elif _fits(self.bottom, lines[at]) and not (at and self._opens_scrolled(lines[at - 1])):
                if not all(_fits(self.draft, line) for line in lines[at + 1 : seen]):
                    return None
                seen = at + 1
                if self.above is None or (at > 0 and _fits(self.above, lines[at - 1])):
                    return at, edge
                if at > 0 and self._long_named(lines[at - 1], lines[edge], closing):
                    return at, edge
                if not _fits(self.draft, lines[at]):  # a box whose every line looks alike goes on above
                    return None
        return None

    def _long_named(self, top: str, edge: str, closing: ScreenPattern) -> bool:
        """Whether `top` is a box's top rule with a long name in it: both go from edge to edge, so it is exactly as wide
        as the box's `edge`, which is nothing but a rule. (A joined emoji measures wider than drawn: not known.)"""
        if self.named_edge is None or not _fits(self.named_edge, top) or cells(top.rstrip()) != cells(edge.rstrip()):
            return False
        if self._ends_scrolled(edge):
            return True
        rule = closing.match(edge)
        return rule is not None and rule is not TIMED_OUT and rule.end() == len(edge.rstrip())

    def _is_box(self, lines: list[str], at: int) -> bool:
        """Whether the block from line `at` on is the input box. No dialog has either rule of a scrolled one."""
        if self.is_scrolled(lines):
            return True
        return self._is_composer("\n".join(lines[at:]))

    def _is_composer(self, block: str) -> bool:
        if not _fits(self.composer, block):
            return False
        return self.not_composer is None or self.not_composer.search(block) is None  # out of time: not known

    def last_item_at(self, lines: list[str]) -> int:
        """The line the conversation's last item starts on; 0 when none does on the screen."""
        block, lines = self.block(lines), self.plain(lines)
        return self._last_span(lines[:block])[0]

    def _last_item(self, lines: list[str]) -> list[str]:
        start, end = self._last_span(lines)
        return lines[start:end]

    def _last_span(self, lines: list[str]) -> tuple[int, int]:
        end = len(lines)
        for at in range(len(lines) - 1, -1, -1):
            if not _fits(self.item, lines[at]):
                continue
            if self.aside is None or not _fits(self.aside, "\n".join(lines[at:end])):
                return at, end
            end = at
        return 0, end
