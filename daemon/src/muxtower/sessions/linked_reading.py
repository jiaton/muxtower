"""The files an agent linked in its replies, opened for the owner (`linked_routes.py`). Part of `SessionDirectory`; a
hub asks a node's session's node (`nodes/linked_file.py`), which makes every check here itself.

A file is read only through a link in one reply of the agent's own: the item `seq` of that session's conversation, not a
prompt, a tool's output or a helper's words, and only where the session's folder is this machine's."""

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path

from muxtower.errors import Conflict, NotFound
from muxtower.sessions.file_links import LinkedPath, linked_path
from muxtower.sessions.linked_files import LinkAsk, LinkedFile, file_info, read_piece
from muxtower.sessions.models import Conversation, ConversationItem, ConversationItemKind, Session

ITEMS = 2000  # the latest items looked through first; then the transcript, where the item is
FOUND_SECONDS = 60.0  # a link found is not looked for again for this long (a file is read in many pieces)
KEPT_FOUND = 64

NOT_LINKED = "Not a link in this reply"
NOT_HERE = "The files of this session cannot be opened from here"
NOT_KNOWN_YET = "muxtower can't tell yet whether this reply is the agent's own"

# Which reply's link it is: its session, which of its conversations and in which numbering (`Conversation`), its seq.
Found = tuple[str, str | None, str | None, int, str]


class LinkedReading:
    home: Path = Path.home()
    linked_max_bytes: Callable[[], int]  # `[attachments] max_mb`, read each time; set by the app
    _links_lock: threading.Lock
    _links_found: "OrderedDict[Found, tuple[LinkedPath, float]]"  # only that it is there: the file is opened each time

    def _links_init(self) -> None:
        self._links_lock = threading.Lock()
        self._links_found = OrderedDict()
        self.linked_max_bytes = lambda: 0

    def get(self, session_id: str) -> Session:
        raise NotImplementedError

    def conversation(self, session_id: str, after: int, limit: int, around: int | None = None) -> Conversation:
        raise NotImplementedError

    def opens_links(self, session: Session) -> bool:
        raise NotImplementedError

    def main_thread(self, session: Session, shown: Conversation) -> bool:
        raise NotImplementedError

    def linked_file(self, session_id: str, ask: LinkAsk) -> LinkedFile:
        """Blocking. What the linked file is; nothing of its content."""
        session = self._opening(session_id)
        named = self._named(session, ask)
        return file_info(named, _folders(session), self.home, self.linked_max_bytes())

    def read_linked(self, session_id: str, ask: LinkAsk, tag: str, offset: int, length: int) -> bytes:
        """Blocking. A piece of the file `linked_file` told of, by its `tag`."""
        session = self._opening(session_id)
        named = self._named(session, ask)
        return read_piece(named, _folders(session), self.home, self.linked_max_bytes(), tag, offset, length)

    def _opening(self, session_id: str) -> Session:
        session = self.get(session_id)
        if not self.opens_links(session):
            raise Conflict(NOT_HERE)
        return session

    def _named(self, session: Session, ask: LinkAsk) -> LinkedPath:
        shown = self.conversation(session.id, 0, 1)
        if not self.main_thread(session, shown):
            raise Conflict(NOT_KNOWN_YET)
        key, now = (session.id, shown.thread, shown.numbering, ask.seq, ask.link), time.monotonic()
        with self._links_lock:
            found = self._links_found.get(key)
        if found is not None and found[1] > now:
            return found[0]
        item = self._item(session.id, ask.seq)
        named = (
            linked_path(item.text or "", ask.link)
            if item is not None and item.kind == ConversationItemKind.REPLY and not item.helper
            else None
        )
        now_shown = self.conversation(session.id, 0, 1)
        if named is None or (now_shown.thread, now_shown.numbering) != key[1:3]:  # moved on meanwhile (/clear)
            raise NotFound(NOT_LINKED)
        with self._links_lock:
            self._links_found[key] = named, now + FOUND_SECONDS
            self._links_found.move_to_end(key)
            while len(self._links_found) > KEPT_FOUND:
                self._links_found.popitem(last=False)
        return named

    def _item(self, session_id: str, seq: int) -> ConversationItem | None:
        """That item and no other: among the latest, else read where it is."""
        for after, limit, around in ((0, ITEMS, None), (0, 1, seq)):
            items = self.conversation(session_id, after, limit, around).items
            if (item := next((i for i in items if i.seq == seq), None)) is not None:
                return item
        return None


def _folders(session: Session) -> list[str]:
    """Where a relative link is looked for: the folder its agent works in now, then the one it started in."""
    return list(dict.fromkeys(f for f in (session.working_dir, session.cwd) if f))
