"""On a node: the keys it gives its hub's devices, to reach it directly while the hub is down (`direct:<device>`).

They belong to one joining. Beside them stands which (`NO_HUB`, or a digest of the link token that joining gave this
computer), and whenever that is not what is stored now, they all go and the new one is written, in one transaction
(`settle`). So one rule covers a hub that removed this computer, one it left, another one joined, the same one joined
again, a stop anywhere in between, and keys from before there was a note. The link loop settles before each link
(`nodes/client.py`): no hub can have a key made here before those of another joining are gone.

What is paired with this computer itself is no such key, and stays."""

import logging

from muxtower.auth.ports import DeviceToken
from muxtower.auth.service import TokenService, hash_token
from muxtower.errors import Conflict, Invalid, Unavailable
from muxtower.infra.audit import AuditLog
from muxtower.infra.db import Database
from muxtower.nodes.direct import TOKEN_PREFIX
from muxtower.nodes.repository import SqliteKeysNote
from muxtower.nodes.store import HubStore, Joined

logger = logging.getLogger("muxtower.hub")

NO_HUB = ""


def joining_of(joined: Joined | None) -> str:
    """One joining, told from every other: joining the same hub again gives another token."""
    return hash_token(joined.token) if joined else NO_HUB


class DirectKeys:
    """Blocking (the database). Connections opened with a key end once its removal is committed, never before."""

    def __init__(self, db: Database, store: HubStore, tokens: TokenService, audit: AuditLog) -> None:
        self.db = db
        self.store = store
        self.tokens = tokens
        self.audit = audit
        self.note = SqliteKeysNote(db)

    def noted(self) -> str | None:
        return self.note.read()

    def settle(self) -> str:
        """Ends the keys of any other joining than the one stored now, which it returns. Unavailable, with nothing
        changed, where that cannot be told: a file that names the hub and cannot be read is no hub left."""
        gone: list[DeviceToken] = []
        with self.db.transaction():
            noted = self.note.read()
            if noted == joining_of(self.store.load()):  # also as last read: nothing would go
                return noted
            joined = self.store.now()
            if joined is None and not self.store.standalone():
                raise Unavailable("cannot read which hub this computer joined")
            joining = joining_of(joined)
            for token in self.tokens.list():
                if token.name.startswith(TOKEN_PREFIX) and (removed := self.tokens.repo.remove(token.name)):
                    gone.append(removed)
                    self.audit.record("muxtower", "direct-token-revoked", detail=token.name)
            self.note.write(joining)
        self.tokens.ended(gone)
        return joining

    def mint(self, name: str, joining: str) -> str:
        """A key for a device of the hub that `joining` is of, in place of the one it had. Conflict where that hub is
        not this computer's any more: a call over its link may still be at work when the link is gone."""
        self._only_keys(name)
        with self.db.transaction():
            if self.note.read() != joining:
                raise Conflict("this computer has another hub now, or none")
            before = self.tokens.repo.remove(name)
            token = self.tokens.create(name)[1]
            self.audit.record("hub", "direct-token", detail=name)
        self.tokens.ended([before] if before else [])
        return token

    def revoke(self, name: str) -> None:
        self._only_keys(name)
        self.tokens.revoke(name)
        self.audit.record("hub", "direct-token-revoked", detail=name)

    @staticmethod
    def _only_keys(name: str) -> None:
        if not name.startswith(TOKEN_PREFIX):
            raise Invalid("only a hub device's direct token")  # never another device's
