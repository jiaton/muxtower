from datetime import datetime

from muxtower.infra.db import Database
from muxtower.sessions.held import HeldInput, HeldState
from muxtower.sessions.held_rows import message_of, row_of
from muxtower.sessions.models import UnsentInput
from muxtower.terminal.models import SendInput

# `held_inputs.kind` (migration 070)
FIRST = "first"
FIRST_OWNER = "first_owner"


class SqliteHeldInputs:
    def __init__(self, db: Database) -> None:
        self.db = db

    def load(self) -> dict[str, HeldState]:
        found: dict[str, HeldState] = {}
        with self.db.connect() as conn:
            for row in conn.execute("SELECT * FROM held_inputs ORDER BY session_id, position"):
                body = message_of(SendInput.model_validate_json(row["body"]))
                state = found.setdefault(row["session_id"], HeldState())
                first = row["kind"] in (FIRST, FIRST_OWNER)
                auto = row["kind"] == FIRST if first else bool(row["automatic"])
                if row["by_itself"] is not None:
                    auto = bool(row["by_itself"])
                state.items.append((row["id"], HeldInput(body, auto, first)))
            for row in conn.execute("SELECT * FROM held_input_sessions"):
                state = found.setdefault(row["session_id"], HeldState())
                state.login = bool(row["login"])
                state.login_notice = row["login_notice"]
                if row["unsent_id"] and row["unsent_body"]:
                    at = datetime.fromisoformat(row["unsent_at"])
                    unsent = UnsentInput(id=row["unsent_id"], at=at)
                    state.unsent = (unsent, message_of(SendInput.model_validate_json(row["unsent_body"])))
        return found

    def save(self, session_id: str, state: HeldState) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM held_inputs WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM held_input_sessions WHERE session_id = ?", (session_id,))
            conn.executemany(
                "INSERT INTO held_inputs (session_id, position, id, body, automatic, kind, by_itself)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        session_id,
                        position,
                        key,
                        row_of(item.body),
                        # one with pictures waits for the owner there, whatever it does here (`by_itself`)
                        int(item.deliver_after and not item.first and not item.body.pictures),
                        (FIRST if item.deliver_after and not item.body.pictures else FIRST_OWNER)
                        if item.first
                        else None,
                        int(item.deliver_after) if item.body.pictures else None,
                    )
                    for position, (key, item) in enumerate(state.items)
                ],
            )
            if state.login or state.login_notice or state.unsent:
                unsent, body = state.unsent or (None, None)
                conn.execute(
                    "INSERT INTO held_input_sessions (session_id, login, login_notice, unsent_id, unsent_at,"
                    " unsent_body) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        session_id,
                        int(state.login),
                        state.login_notice,
                        unsent.id if unsent else None,
                        unsent.at.isoformat() if unsent else None,
                        row_of(body) if body else None,
                    ),
                )
