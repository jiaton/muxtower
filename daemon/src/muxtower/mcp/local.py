"""Direct MCP calls on the hub. Local transport narrows which credentials work, never grants one."""

from collections.abc import Callable
from dataclasses import replace
from ipaddress import IPv4Address, IPv6Address, ip_address

from pydantic import BaseModel
from starlette.requests import HTTPConnection

from muxtower.auth.command import from_command
from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.errors import Invalid
from muxtower.mcp.caller import CALLER, Caller
from muxtower.mcp.tool import Tool

REFUSAL = "use the CLI or an ordinary session directly on the hub over loopback, without a proxy"


def _loopback_host(value: str) -> bool:
    """Parse an authority only. URL parsing can silently discard delimiters, user info or control characters."""
    if value.startswith("["):
        name, close, suffix = value[1:].partition("]")
        if not close or "%" in name or not IPv6Address(name).is_loopback:
            return False
        if not suffix:
            return True
        if not suffix.startswith(":"):
            return False
        port = suffix[1:]
    else:
        name, colon, port = value.partition(":")
        if name.lower() != "localhost" and not IPv4Address(name).is_loopback:
            return False
        if not colon:
            return True
    return 1 <= len(port) <= 5 and port.isascii() and port.isdigit() and 0 < int(port) <= 65535


def direct(conn: HTTPConnection) -> bool:
    """The command's own socket, else the socket peer (uvicorn proxy headers off), even on a wildcard listener. Headers
    can only veto."""
    hosts = conn.headers.getlist("host")
    # A separate deny rule. Changes to display labels must never change tool access.
    headers = {name.lower() for name in conn.headers}
    if headers & {"forwarded", "via", "x-real-ip", "x-forwarded"} or any(
        name.startswith(("x-forwarded-", "cf-", "tailscale-")) for name in headers
    ):
        return False
    if from_command(conn):
        return True
    if len(hosts) != 1 or not conn.client:
        return False
    server = conn.scope.get("server")
    if not server or not isinstance(server[0], str):
        return False
    try:
        return (
            ip_address(conn.client.host).is_loopback and ip_address(server[0]).is_loopback and _loopback_host(hosts[0])
        )
    except ValueError:
        return False


def eligible(caller: Caller) -> bool:
    if not caller.direct:
        return False
    if caller.session_id:
        return not caller.device and not caller.cli and caller.actor == f"session {caller.session_id}"
    return caller.device and caller.cli and caller.actor == CLI_TOKEN_NAME


def local_caller() -> Caller:
    caller = CALLER.get()
    if not eligible(caller):
        raise Invalid(REFUSAL)
    return caller


def guarded(tool: Tool, allowed: Callable[[Caller], bool]) -> Tool:
    def run(args: BaseModel) -> str:
        if not allowed(local_caller()):
            raise Invalid(REFUSAL)
        return tool.run(args)

    return replace(tool, run=run)
