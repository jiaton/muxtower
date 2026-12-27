"""The `muxtower` command as a caller: a request its own socket marked (`command/listener.py`). There is no token for
it, so nothing that arrives at the network port, whatever it carries, is the command."""

from datetime import UTC, datetime

from starlette.requests import HTTPConnection

from muxtower.auth.ports import CLI_TOKEN_NAME, DeviceToken

COMMAND_KEY = "muxtower.command"  # in the scope: only the daemon's own code writes there


def from_command(conn: HTTPConnection) -> bool:
    return conn.scope.get(COMMAND_KEY) is True


def command_caller() -> DeviceToken:
    return DeviceToken(id=0, name=CLI_TOKEN_NAME, created_at=datetime.now(UTC), last_used_at=None)
