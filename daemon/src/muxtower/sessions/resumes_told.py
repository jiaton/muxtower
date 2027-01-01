"""What is told of the sessions the owner asked to resume (`resumes.py`), within a look of `limits_over.py`: a computer
has one push for all its sessions, whoever goes on there by itself or is resumed.

Of each row one push of a kind at most, marked before it goes: what blocks it, after a minute of that; that it is not
known whether it went in; that the line was typed and not sent; that its limit is over and no turn came; that it was
over too long ago. The last one not where what blocks it, or that it is over, was told before: nothing new is asked of
the owner then."""

from collections.abc import Container, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Protocol

from muxtower.sessions.models import Session
from muxtower.sessions.resumes_store import Resume, ResumesStore

BLOCKED_FOR = timedelta(minutes=1)  # before it is told: the owner may be typing there just then
ONCE_BACK = ("late", "unsent")  # how it ended, for certain: not with "it may have continued", of one that is away
WAITS_FOR_ITS_COMPUTER = ("over", "late")  # with its computer's absence or return; the others were seen there just now


@dataclass
class Telling:
    """The rows that stand, and the word on each that needs the owner: "over", "late", "not_known", "unsent", or what
    blocks it. Changes are kept by `write`, and count once its `with` ends well."""

    rows: Mapping[str, Resume] = field(default_factory=dict)
    words: Mapping[str, str] = field(default_factory=dict)
    changed: dict[str, Resume] = field(default_factory=dict)

    def now(self, sid: str) -> Resume:
        return self.changed.get(sid) or self.rows[sid]

    def new(self, computer: str | None) -> list[Resume]:
        """Those whose word was not told yet."""
        found = [self.rows[sid] for sid in self.words if self.rows[sid].computer == computer]
        return [row for row in found if _kind(self.words[row.session_id]) not in row.told]

    def told(self, rows: Sequence[Resume]) -> None:
        for row in rows:
            known = self.now(row.session_id)
            self.changed[row.session_id] = replace(known, told=known.told | {_kind(self.words[row.session_id])})

    def away(self, rows: Sequence[Resume], at: datetime | None) -> None:
        for row in rows:
            self.changed[row.session_id] = replace(self.now(row.session_id), away_at=at)

    def write(self, store: ResumesStore) -> None:
        if self.changed:
            store.write(self.changed.values(), [])


def _kind(word: str) -> str:
    return word if word in ("over", "late", "not_known", "unsent") else "blocked"


def is_news(row: Resume, word: str) -> bool:
    return word != "late" or not row.told & {"over", "blocked"}


class Theirs(Protocol):
    """`Resumes`, as `LimitsOver` needs it."""

    @property
    def store(self) -> ResumesStore: ...

    def rows(self) -> list[Resume]: ...
    def count(self) -> int: ...
    def stands(self, session: Session) -> bool: ...
    def next_told(self) -> list[datetime]: ...
    def telling(
        self,
        listed: Mapping[str, Session],
        here: Mapping[str | None, bool],
        kept: Mapping[str | None, Container[str]],
        count: int,
    ) -> AbstractContextManager[Telling]: ...
