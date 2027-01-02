"""Which messages were typed here, by the key their sender gave them (a team task's: `teams/tasks.py`). A hub whose
node did not answer in time, or that stopped before it wrote down that a task went, asks again with the same key: what
was typed is not typed again. Written before the first key and after the last, under the session's input lock."""

import logging
import sqlite3
from datetime import UTC, datetime, timedelta

from muxtower.errors import Conflict, MaybeTyped
from muxtower.infra.db import Database

logger = logging.getLogger("muxtower.sessions")

KEPT = timedelta(days=30)


class TypedKeys:
    def __init__(self, db: Database) -> None:
        self.db = db

    def typed(self, key: str) -> bool:
        """Whether it went in before. MaybeTyped: it was begun, and nothing says how it ended."""
        try:
            with self.db.connect() as conn:
                row = conn.execute("SELECT done FROM typed_keys WHERE key = ?", (key,)).fetchone()
        except sqlite3.Error as exc:
            raise Conflict(f"what was typed before cannot be read ({exc}): nothing is typed now") from exc
        if row is not None and not row["done"]:
            raise MaybeTyped
        return row is not None

    def begin(self, key: str) -> None:
        """Before its first key. Conflict: it could not be written down, and is not to be typed."""
        now = datetime.now(UTC)
        try:
            with self.db.transaction() as conn:
                conn.execute("DELETE FROM typed_keys WHERE at < ?", ((now - KEPT).isoformat(),))
                conn.execute("INSERT INTO typed_keys (key, at) VALUES (?, ?)", (key, now.isoformat()))
        except sqlite3.Error as exc:
            raise Conflict(f"what is typed cannot be written down ({exc}): nothing was typed") from exc

    def end(self, key: str, went: bool) -> None:
        """`went` false: it did not go in, or that is for its sender to judge, by the error. Never raises: left as it
        was begun, it is not typed again."""
        try:
            with self.db.connect() as conn:
                if went:
                    conn.execute("UPDATE typed_keys SET done = 1 WHERE key = ?", (key,))
                else:
                    conn.execute("DELETE FROM typed_keys WHERE key = ?", (key,))
        except sqlite3.Error as exc:
            logger.warning("how a typed message ended could not be written down: %s", exc)
