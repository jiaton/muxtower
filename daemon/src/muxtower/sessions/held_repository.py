import json
import sqlite3
from datetime import datetime

from muxtower.infra.db import Database
from muxtower.sessions.held import HeldInput, HeldState
from muxtower.sessions.held_rows import message_of, row_of
from muxtower.sessions.models import UnsentInput
from muxtower.terminal.models import SendInput

# `held_inputs.kind` (migration 070)
FIRST = "first"
FIRST_OWNER = "first_owner"


def _run(conn: sqlite3.Connection, session_id: str) -> str | None:
    """tmux never reuses a pane id on the same server. Recovery can reuse a muxtower session id."""
    row = conn.execute(
        "SELECT socket, server_id, pane_id FROM sessions WHERE id = ? AND interrupted_at IS NULL", (session_id,)
    ).fetchone()
    return json.dumps(tuple(row)) if row and all(row) else None


class SqliteHeldInputs:
    def __init__(self, db: Database) -> None:
        self.db = db

    def load(self) -> dict[str, HeldState]:
        found: dict[str, HeldState] = {}
        with self.db.connect() as conn:
            for row in conn.execute("SELECT * FROM held_inputs ORDER BY session_id, position"):
                body, at = message_of(SendInput.model_validate_json(row["body"]), row["id"])
                state = found.setdefault(row["session_id"], HeldState())
                if at is not None:
                    state.retries.append((UnsentInput(id=row["id"], at=at), body))
                    continue
                first = row["kind"] in (FIRST, FIRST_OWNER)
                auto = row["kind"] == FIRST if first else bool(row["automatic"])
                if row["by_itself"] is not None:
                    auto = bool(
                        row["by_itself"] and row["held_run"] and row["held_run"] == _run(conn, row["session_id"])
                    )
                state.items.append((row["id"], HeldInput(body, auto, first)))
            for row in conn.execute("SELECT * FROM held_input_sessions"):
                state = found.setdefault(row["session_id"], HeldState())
                state.login = bool(row["login"])
                state.login_notice = row["login_notice"]
                if row["unsent_id"] and row["unsent_body"]:
                    at = datetime.fromisoformat(row["unsent_at"])
                    unsent = UnsentInput(id=row["unsent_id"], at=at)
                    body, _ = message_of(SendInput.model_validate_json(row["unsent_body"]))
                    state.retries.insert(0, (unsent, body))  # the one visible before the upgrade
        return found

    def save(self, session_id: str, state: HeldState) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM held_inputs WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM held_input_sessions WHERE session_id = ?", (session_id,))
            # A pictured first message waits on rollback. Nothing behind it should go ahead of it there.
            run = _run(conn, session_id) if any(item.body.pictures for _, item in state.items) else None
            behind_first = False
            for position, (key, item) in enumerate(state.items):
                protected = behind_first or bool(item.body.pictures)
                automatic = item.deliver_after and not protected
                kind = (FIRST if automatic else FIRST_OWNER) if item.first else None
                conn.execute(
                    "INSERT INTO held_inputs (session_id, position, id, body, automatic, kind, by_itself, held_run)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        session_id,
                        position,
                        key,
                        row_of(item.body, key),
                        int(automatic and not item.first),
                        kind,
                        int(item.deliver_after) if protected else None,
                        run if protected else None,
                    ),
                )
                if item.first and protected:
                    behind_first = True
            # Only a lone text retry uses the old slot. A rollback can overwrite it with another failure.
            retries = state.retries
            legacy = len(retries) == 1 and not (retries[0][1].pictures or retries[0][1].copies)
            for position, (retry, message) in enumerate(retries[1:] if legacy else retries, len(state.items)):
                conn.execute(
                    "INSERT INTO held_inputs (session_id, position, id, body, automatic) VALUES (?, ?, ?, ?, 0)",
                    (session_id, position, retry.id, row_of(message, retry.id, retry.at)),
                )
            if state.login or state.login_notice or legacy:
                unsent, original = retries[0] if legacy else (None, None)
                conn.execute(
                    "INSERT INTO held_input_sessions (session_id, login, login_notice, unsent_id, unsent_at,"
                    " unsent_body) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        session_id,
                        int(state.login),
                        state.login_notice,
                        unsent.id if unsent else None,
                        unsent.at.isoformat() if unsent else None,
                        row_of(original, unsent.id) if original and unsent else None,
                    ),
                )
