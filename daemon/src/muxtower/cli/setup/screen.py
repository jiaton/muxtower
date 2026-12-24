"""What `muxtower setup` draws, with Rich: headers, marks and choices. Output only: answers are typed at a plain prompt
(`Context.ask`). Imported by setup alone, when it runs.

No text is markup: every string is cleaned of control characters and drawn as it is, so a device named "[red]" stays
"[red]". Lines that may hold a command or a path are never wrapped: the terminal folds them, and a copy stays whole."""

from typing import TextIO

from rich.console import Console
from rich.rule import Rule
from rich.text import Text

from muxtower.cli.setup.steps import Mark, Option, clean

SIGNS = {Mark.OK: "✓", Mark.WARNING: "!", Mark.PROBLEM: "✗"}
PLAIN_SIGNS = {Mark.OK: "", Mark.WARNING: "!", Mark.PROBLEM: "x"}  # the word "ok" is its own sign
STYLES = {Mark.OK: "green", Mark.WARNING: "yellow", Mark.PROBLEM: "bold red"}
INDENT = 7  # under an option's label
WORD = max(len(mark) for mark in Mark)
ASCII = str.maketrans({"·": "-", "›": ">", "…": "...", "→": "->", "’": "'"})


class RichScreen:
    def __init__(self, file: TextIO | None = None, terminal: bool = True) -> None:
        """`terminal`: False draws plain text whatever FORCE_COLOR says; True leaves it to Rich, which sees a pipe
        and NO_COLOR."""
        self.console = Console(
            file=file, markup=False, highlight=False, emoji=False, force_terminal=None if terminal else False
        )

    def _holds(self, text: str) -> bool:
        try:
            text.encode(self.console.encoding)
        except (UnicodeEncodeError, LookupError):
            return False
        return True

    def _text(self, text: str, style: str = "") -> Text:
        said = clean(text)
        if not self._holds(said):  # an ASCII terminal: printing it as it is would stop setup
            said = said.translate(ASCII).encode("ascii", "replace").decode()
        return Text(said, style=style)

    def _whole(self, text: Text) -> None:
        self.console.print(text, soft_wrap=True)

    def header(self, title: str) -> None:
        self.console.print()
        self.console.print(Rule(self._text(title, "bold"), align="left", style="dim"))

    def status(self, mark: Mark, text: str) -> None:
        sign = SIGNS[mark] if self._holds(SIGNS[Mark.OK] + SIGNS[Mark.PROBLEM]) else PLAIN_SIGNS[mark]
        drawn = Text("  ")
        drawn.append(f"{sign:<1} {mark:<{WORD}}", STYLES[mark])
        drawn.append("  ")
        drawn.append_text(self._text(text))
        self._whole(drawn)

    def line(self, text: str) -> None:
        self._whole(self._text(text))

    def note(self, text: str) -> None:
        self._whole(self._text(" " * (WORD + 6) + text, "dim"))

    def choices(self, question: str, options: list[Option]) -> None:
        self.console.print()
        self._whole(self._text(f"  {question}", "bold"))
        wide = max(len(clean(option.label)) for option in options)
        for number, option in enumerate(options, 1):
            first = number == 1
            drawn = self._text(f"  {'›' if first else ' '} {number}  ", "bold" if first else "")
            label = clean(option.label)
            drawn.append_text(self._text(f"{label:<{wide}}" if first else label, "bold" if first else ""))
            if first:
                drawn.append("  (default: Enter)", "cyan")
            self._whole(drawn)
            if option.detail:
                detail = self._text(option.detail, "dim")
                for line in detail.wrap(self.console, max(self.console.width - INDENT, 20)):
                    line.rstrip()
                    self._whole(Text(" " * INDENT).append_text(line))
        self.console.print()
