"""OpenCode 1.18.30's own screens, as tmux gives them with their colours: `opencode_screens/`, <what>-<columns>x<rows>.
A CLI alone in a scratch home, against a made-up model; words and folders made up. Which choice is picked shows only in
colour. start: before the first message. draft: a message not sent. busy: a turn runs. quoted: idle, a reply that
draws a permission. command, edit, fetch, long (a command of 14 lines): its permission; -full: made larger with ctrl+f.
always: the step after "Allow always". reject: the step after "Reject", for a subagent's. question, several (answers),
two (questions), own (an answer of one's own typed).
escaped: Escape pressed once in a turn. retry: a request that failed is made again."""

import re
from pathlib import Path

FILES = Path(__file__).with_name("opencode_screens")
COLOURED = {path.stem: path.read_text() for path in sorted(FILES.glob("*.ansi"))}
SCREENS = {name: re.sub(r"\x1b\[[0-9;]*m", "", text) for name, text in COLOURED.items()}


def width(name: str) -> int:
    return int(name.rpartition("-")[2].partition("x")[0])
