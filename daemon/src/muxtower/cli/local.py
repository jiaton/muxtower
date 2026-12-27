"""Transport for tools restricted to the local hub. No proxy, redirect, retry or credential fallback."""

import http.client
import os
from ipaddress import ip_address
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, SerializeAsAny

from muxtower.command import link
from muxtower.config import Settings
from muxtower.hooks.ports import HOOK_TOKEN_ENV, MCP_TOKEN_ENV
from muxtower.mcp.caller import parse_session_token
from muxtower.sessions.launch_marks import SESSION_ENV


class LocalError(Exception):
    pass


def _session_token() -> str | None:
    """None: no session's script, so the command itself."""
    if not any(key in os.environ for key in (MCP_TOKEN_ENV, SESSION_ENV, HOOK_TOKEN_ENV)):
        return None
    token = os.environ.get(MCP_TOKEN_ENV, "")
    session = parse_session_token(token)
    if not session or session[0] != os.environ.get(SESSION_ENV, session[0]):
        raise LocalError("missing or mismatched session credential; use the session's own MCP connection")
    return token


Args = TypeVar("Args", bound=BaseModel)


class _Params(BaseModel, Generic[Args]):
    name: str
    arguments: SerializeAsAny[Args]


class _Request(BaseModel, Generic[Args]):
    jsonrpc: Literal["2.0"] = "2.0"
    id: Literal[1] = 1
    method: Literal["tools/call"] = "tools/call"
    params: _Params[Args]


class _Text(BaseModel):
    type: Literal["text"]
    text: str


class _Result(BaseModel):
    content: tuple[_Text]
    isError: bool


class _Error(BaseModel):
    message: str


class _Reply(BaseModel):
    jsonrpc: Literal["2.0"]
    id: Literal[1]
    result: _Result | None = None
    error: _Error | None = None


def _loopback(settings: Settings) -> str:
    host = "::1" if settings.host == "::" else settings.host
    if host in ("localhost", "0.0.0.0", ""):  # noqa: S104
        host = "127.0.0.1"
    try:
        address = ip_address(host)
    except ValueError:
        address = None
    if address is None or not address.is_loopback or "%" in host:
        raise LocalError("the daemon must listen on loopback; no credential sent")
    return f"http://{f'[{address}]' if address.version == 6 else address}:{settings.port}"


def _connection(settings: Settings, timeout: float) -> tuple[http.client.HTTPConnection, dict[str, str]]:
    token = _session_token()
    if token is not None:
        return link.by_port(_loopback(settings), timeout), {"Authorization": f"Bearer {token}"}
    try:
        return link.by_socket(settings.state_dir, timeout), {}
    except link.NoSocket as exc:
        try:
            url = _loopback(settings)
        except LocalError as nor:
            raise LocalError(f"{exc}; {nor}") from exc
        return link.reach(settings.state_dir, url, timeout)


def local_tool(settings: Settings, name: str, arguments: BaseModel, timeout: float) -> str:
    params = _Params(name=name, arguments=arguments)
    body = _Request(params=params).model_dump_json().encode()
    try:
        connection, headers = _connection(settings, timeout)
    except link.NoSocket as exc:
        raise LocalError(str(exc)) from exc
    except OSError:
        raise LocalError("no valid answer from local MCP; check the current state before retrying") from None
    try:
        connection.request(
            "POST",
            "/v1/mcp",
            body,
            {"Content-Type": "application/json", **headers},
        )
        response = connection.getresponse()
        if response.status != 200:
            raise LocalError(f"local MCP refused the request (HTTP {response.status}); check credentials and version")
        reply = _Reply.model_validate_json(response.read())
    except (OSError, http.client.HTTPException, ValueError):
        raise LocalError("no valid answer from local MCP; check the current state before retrying") from None
    finally:
        connection.close()
    if reply.error:
        if "unknown tool" in reply.error.message:
            raise LocalError(f"{name} unavailable; use a current hub directly over loopback with local credentials")
        raise LocalError(reply.error.message)
    if not reply.result:
        raise LocalError("missing local MCP result; check the current state before retrying")
    text = reply.result.content[0].text
    if reply.result.isError:
        raise LocalError(text)
    return text
