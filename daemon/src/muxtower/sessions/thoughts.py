"""What an agent thought before it answered or acted, where it writes that in words: kept beside a conversation's items,
never among them. So what reads a conversation (its search, a side chat, read aloud, team tools, how a turn ended)
does not see thoughts; only a client that asks for them does (`thinking=true`), as items of kind `thinking` with
one short line each, and the whole of one when it is opened (`GET …/items/{seq}/thinking`). Never logged."""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256

from pydantic import BaseModel, Field

from muxtower.errors import NotFound
from muxtower.sessions.models import ConversationItem, ConversationItemKind, ItemStatus

PREVIEW = 80  # characters of the line an item shows
WHOLE = 64 * 1024  # characters of a thought kept and served
KEPT = 400  # the newest thoughts of a conversation kept
KEPT_TEXT = 2_000_000  # and at most this many characters of them all
SPARE = 1.25  # how far past either it may grow before it is cut back to them: not sorted again at every thought


class Thinking(BaseModel):
    text: str
    cut: bool = Field(default=False, description="longer than is kept: its beginning")


@dataclass(frozen=True)
class _Thought:
    item: ConversationItem
    text: str
    cut: bool


def _preview(text: str, streaming: bool) -> str:
    """Its first line, or the latest while it is still being written; without the marks of a Markdown heading."""
    lines = [line.strip().strip("#*_ ") for line in text.splitlines()]
    said = [line for line in lines if line]
    line = " ".join((said[-1] if streaming else said[0]).split()) if said else ""
    return line if len(line) <= PREVIEW else line[: PREVIEW - 1].rstrip() + "…"


class Thoughts:
    def __init__(self) -> None:
        self._kept: dict[int, _Thought] = {}
        self._news: dict[int, ConversationItem] = {}
        self._size = 0  # characters kept

    def note(
        self, seq: int, at: datetime | None, text: str, *, key: str | None = None, streaming: bool = False
    ) -> ConversationItem | None:
        """A thought, or more of one: its item, None when it shows nothing new. `key`: names one that grows; else its
        text does."""
        text = text.strip()
        line = _preview(text, streaming)
        if not line:
            return None
        item = ConversationItem(
            seq=seq, at=at, kind=ConversationItemKind.THINKING, text=line,
            status=ItemStatus.RUNNING if streaming else ItemStatus.DONE,
            thought=sha256((key or text).encode(errors="replace")).hexdigest()[:16],
        )  # fmt: skip
        before = self._kept.get(seq)
        self._kept[seq] = _Thought(item, text[:WHOLE], len(text) > WHOLE)
        self._size += len(self._kept[seq].text) - (len(before.text) if before else 0)
        changed = before is None or before.item != item
        if changed:
            self._news[seq] = item
        self._trim()
        return item if changed else None

    def _trim(self) -> None:
        if len(self._kept) <= KEPT * SPARE and self._size <= KEPT_TEXT * SPARE:
            return
        room = KEPT_TEXT
        for n, seq in enumerate(sorted(self._kept, reverse=True)):
            room -= len(self._kept[seq].text)
            if n and (n >= KEPT or room < 0):
                del self._kept[seq]
                self._news.pop(seq, None)
        self._size = sum(len(t.text) for t in self._kept.values())

    def take_news(self) -> list[ConversationItem]:
        """The thoughts new or changed since last taken."""
        news = [self._news[seq] for seq in sorted(self._news)]
        self._news.clear()
        return news

    def beside(
        self, page: list[ConversationItem], seqs: Collection[int], after: int, limit: int
    ) -> list[ConversationItem]:
        """Those that belong with a page of the conversation's items (`seqs`: all it has): from the item before the
        page's first on, up to its last where more items follow."""
        if page:
            after = max(after, max((s for s in seqs if s < page[0].seq), default=0))
        last = page[-1].seq if page and any(s > page[-1].seq for s in seqs) else None
        found = [t.item for s, t in sorted(self._kept.items()) if s > after and (last is None or s < last)]
        return found[-limit:]

    def whole(self, thought: str) -> Thinking | None:
        """By its id alone: a conversation read again can number it otherwise."""
        kept = next((t for t in self._kept.values() if t.item.thought == thought), None)
        return Thinking(text=kept.text, cut=kept.cut) if kept else None


def gone() -> NotFound:
    return NotFound("the conversation has no such thought, or no longer keeps it")
