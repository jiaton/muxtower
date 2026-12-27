"""The `muxtower` command as a caller: a request its own socket marked (`command/listener.py`). There is no token for
it, so nothing that arrives at the network port, whatever it carries, is the command."""

import secrets
from datetime import UTC, datetime

from starlette.requests import HTTPConnection

from muxtower.auth.ports import CLI_TOKEN_NAME, DeviceToken
from muxtower.command.link import old_token

OLDER = "this muxtower command is older than the daemon: update it, or open a new terminal"
COMMAND_KEY = "muxtower.command"  # in the scope: only the daemon's own code writes there


def from_command(conn: HTTPConnection) -> bool:
    return conn.scope.get(COMMAND_KEY) is True


def command_caller() -> DeviceToken:
    return DeviceToken(id=0, name=CLI_TOKEN_NAME, created_at=datetime.now(UTC), last_used_at=None)


def from_older_command(conn: HTTPConnection, presented: str) -> bool:
    """Of a token that was refused: whether a `muxtower` command from before the socket sent it, one that made itself
    the file it read its token from. It opens nothing; the answer says what to do (`OLDER`), and it is no guess."""
    kept = old_token(conn.app.state.settings.state_dir)
    return bool(kept) and secrets.compare_digest(presented.encode(), kept.encode())
