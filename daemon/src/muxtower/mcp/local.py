"""Direct MCP calls on the hub. Local transport narrows which credentials work, never grants one."""

from collections.abc import Callable
from dataclasses import replace
from ipaddress import ip_address
from urllib.parse import urlsplit

from pydantic import BaseModel
from starlette.requests import HTTPConnection

from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.connection.registry import HINTS
from muxtower.errors import Invalid
from muxtower.mcp.caller import CALLER, Caller
from muxtower.mcp.tool import Tool

REFUSAL = "use the CLI or an ordinary session directly on the hub over loopback, without a proxy"


def direct(conn: HTTPConnection) -> bool:
    """The socket peer (uvicorn proxy headers off), even on a wildcard listener. Headers can only veto."""
    hosts = conn.headers.getlist("host")
    if len(hosts) != 1 or not conn.client:
        return False
    headers = {name.lower() for name in conn.headers}
    if any(hint.headers & headers for hint in HINTS) or any(
        name == "via" or name.startswith("x-forwarded-") for name in headers
    ):
        return False
    try:
        peer = ip_address(conn.client.host)
        host = urlsplit("//" + hosts[0])
        name = host.hostname
        if not name or host.username is not None or host.path or host.query or host.fragment:
            return False
        if host.port == 0 or "%" in name or hosts[0].endswith(":"):
            return False
        return peer.is_loopback and (name == "localhost" or ip_address(name).is_loopback)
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
