"""A hub with sessions that start others over MCP, for the tests of what those take over: the app is the real one, a
node is a name with a report, and every start asked of the launcher is kept (`Starts.asked`) and may be refused."""

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from muxtower.mcp.caller import CALLER, Caller
from muxtower.mcp.session_tools import StartArgs
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import PROTOCOL, Hello
from muxtower.runtimes.models import RuntimeInfo
from muxtower.sessions.models import CreateSession, Session, UpdateSession
from tests.test_notify_text import session as view

DEVICE = Caller("phone", device=True)


class Starts:
    def __init__(self, app: FastAPI, tmp_path: Path) -> None:
        self.app, self.cwd = app, str(tmp_path)
        self.tools = app.state.mcp.session_tools
        self.launcher, self.tools.launcher = self.tools.launcher, self
        self.asked: list[CreateSession] = []
        self.refusals: list[Exception | None] = []  # for the next starts, in order; None: it starts
        self.during: Callable[[], None] = lambda: None  # what happens while a start is under way
        self.reports: dict[str, list[Session]] = {}
        self.told: list[dict[str, Any]] = []  # the audit's lines of start_session
        self._update, app.state.directory.update = app.state.directory.update, self._updated
        self.tools.audit = self

    # --- the audit, the launcher and the directory, as the tools see them

    def record(self, _actor: str, _action: str, _session: str | None, detail: str) -> None:
        self.told.append({"detail": detail})

    def create(self, request: CreateSession, **more: Any) -> Session:
        self.asked.append(request)
        refusal = self.refusals.pop(0) if self.refusals else None
        if refusal is not None:
            raise refusal
        self.during()
        if request.node is None:
            made: Session = self.launcher.create(request, **more)
            return made
        sid = self.report(
            request.node, f"c{len(self.asked)}", runtime=request.runtime, account_id=request.account_id,
            permission_mode=request.permission_mode, can_auto_approve=True,
        )  # fmt: skip
        return self.get(sid)

    def _updated(self, session_id: str, patch: UpdateSession) -> Session:
        node, _, its = session_id.rpartition("~")
        if not node:
            found: Session = self._update(session_id, patch)
            return found
        said = patch.model_dump(exclude_none=True)
        self.reports[node] = [s.model_copy(update=said) if s.id == its else s for s in self.reports[node]]
        self._tell(node)
        return self.get(session_id)

    # --- what a test sets up and asks

    def node(self, name: str, *runtimes: dict[str, Any]) -> str:
        """A node that told these runtimes when it linked (none: it told nothing)."""
        name, _ = self.app.state.nodes.claim(name)

        async def nothing(_: Any) -> None:
            pass

        told = [RuntimeInfo.model_validate(r) for r in runtimes]
        hello = Hello(protocol=PROTOCOL, oldest=1, name=name, version="1", runtimes=told)

        async def link() -> None:  # it links from the event loop
            self.app.state.nodes.take(name, NodeLink(name, nothing, nothing), hello)

        asyncio.run(link())
        self.reports[name] = []
        return str(name)

    def report(self, node: str, sid: str, **of: Any) -> str:
        """A session running on that node; its id on the hub."""
        self.reports[node].append(view(id=sid, **of))
        self._tell(node)
        return f"{node}~{sid}"

    def _tell(self, node: str) -> None:
        self.app.state.nodes.on_event(node, "sessions", [s.model_dump(mode="json") for s in self.reports[node]])

    def local(self, runtime: str = "claude-code", mode: str | None = None, auto: bool = False, **more: Any) -> str:
        """A session of the owner's here; its id."""
        request = CreateSession(runtime=runtime, cwd=self.cwd, permission_mode=mode, **more)
        made = self.app.state.sessions.create(request)
        if auto:
            self._update(made.id, UpdateSession(auto_approve=True))
        return str(made.id)

    def get(self, sid: str) -> Session:
        found: Session = self.app.state.directory.get(sid)
        return found

    def start(self, starter: str | None, **args: Any) -> str:
        """start_session as that session (None: as a device); the answer."""
        calling = CALLER.set(Caller(f"session:{starter}", starter) if starter else DEVICE)
        try:
            return str(self.tools.start_session(StartArgs(**{"cwd": self.cwd, **args})))
        finally:
            CALLER.reset(calling)

    def child(self, starter: str | None, **args: Any) -> Session:
        """That start's session, as listed."""
        answer = self.start(starter, **args)
        assert answer.startswith("Started "), answer
        return self.get(answer.split("(", 1)[1].split(")", 1)[0])


def runtime(name: str, *modes: str, available: bool = True) -> dict[str, Any]:
    listed = [{"id": m, "label": m, "dangerous": False} for m in modes]
    return {"name": name, "binary": name, "available": available, "has_hooks": True, "permission_modes": listed}


def essence(request: CreateSession) -> tuple[str, str | None, str | None, str | None]:
    return request.runtime, request.permission_mode, request.account_id, request.node


def as_without_a_starter(starts: Starts, request: CreateSession, **args: Any) -> None:
    """`request` is what the same call makes for a caller that is no session."""
    starts.start(None, **args)
    assert essence(request) == essence(starts.asked[-1])
