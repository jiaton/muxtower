"""One open link from this node to its hub: what the node tells the hub, and the hub's requests."""

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed

from muxtower.errors import Invalid, Unavailable
from muxtower.infra.bus import EventBus
from muxtower.nodes import protocol
from muxtower.nodes.api import CHANGES_LIST, NodeApi
from muxtower.nodes.direct_keys import NO_HUB
from muxtower.nodes.link import NodeLink, parse
from muxtower.sessions.fresh_failures import Kept
from muxtower.sessions.models import ConversationNews
from muxtower.sessions.monitor import Monitor

logger = logging.getLogger("muxtower.hub")

RESEND_SECONDS = 60.0
PROCESS_SECONDS = 5.0
PLANS_SECONDS = 2.0  # how often it looks whether its plans were read again (memory only)
OFFERS_SECONDS = 15.0  # how often its routes are looked at (Tailscale itself is read at most every 60 s)
USAGE_SECONDS = 10.0  # how often its Claude Code processes are looked at (files, no network)
DEBOUNCE_SECONDS = 0.3
HUB_SAYS_SECONDS = 10.0  # how long a new link's hub is waited for to say what it speaks
FAILURE_SECONDS = 20.0  # how long it may take to answer that it took a failed fresh start


class LinkSession:
    """One open link: what this node tells the hub, and the hub's requests."""

    def __init__(
        self, ws: ClientConnection, api: NodeApi, monitor: Monitor, bus: EventBus, hello: Callable[[], protocol.Hello],
        told: Callable[[str, Any], None] = lambda kind, data: None, counts: Callable[[], bool] = lambda: True,
        joining: str = NO_HUB,
    ) -> None:  # fmt: skip
        self.ws = ws
        self.api = api
        self.monitor = monitor
        self.bus = bus
        self.hello = hello
        self.told = told  # the hub's events
        self.counts = counts  # whether this is still the hub joined: what another says is dropped
        self.joining = joining  # whose link this is: a key asked for over it is for that joining's devices only
        self.queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        self.asks = NodeLink("the hub", ws.send, lambda code: ws.close(code=code))  # this node's requests
        self.dirty = asyncio.Event()
        self.hub_protocol: int | None = None  # what this hub speaks, once it has said (first on every link)
        self.hub_said = asyncio.Event()
        self.failed: list[Kept] = []  # failed fresh starts, each kept since before the last report was read
        self.reported = asyncio.Event()  # that report is sent
        self.screens: dict[str, list[int]] = {}

    async def run(self) -> None:
        bus = self.bus
        hello = await asyncio.to_thread(self.hello)
        await self.ws.send(protocol.event("hello", hello.model_dump(mode="json")))
        bus.subscribe("sessions", self.queue)
        bus.subscribe("conversation:*", self.queue)
        bus.subscribe("box_unseen:*", self.queue)
        bus.subscribe("wrote_to", self.queue)
        self.dirty.set()
        loops = (
            self.read(), self.pump(), self.report(), self.processes(), self.usage(), self.plans(), self.security(),
            self.offers(), self.fresh_failures(),
        )  # fmt: skip
        tasks = [asyncio.create_task(t) for t in loops]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()  # a closed link raises ConnectionClosed here
        finally:
            for task in tasks:
                task.cancel()
            self.asks.close()  # what waits on the hub fails now
            bus.unsubscribe_all(self.queue)
            for session_id, histories in self.screens.items():
                for history in histories:
                    self.monitor.remove_viewer(session_id, history)

    async def report(self) -> None:
        """The sessions here, whole: soon after a change, and every minute regardless."""
        sent_accounts = None
        while True:
            try:
                await asyncio.wait_for(self.dirty.wait(), RESEND_SECONDS)
            except TimeoutError:
                pass
            self.dirty.clear()
            starts = self.api.directory.local.fresh_starts
            failed = await asyncio.to_thread(starts.failures.waiting, starts.clock()) if starts is not None else []
            sessions = await asyncio.to_thread(self.api.sessions)
            await self.ws.send(protocol.event("sessions", sessions))
            if failed:
                self.failed = failed
                self.reported.set()
            accounts = await asyncio.to_thread(self.api.directory.local.account_infos)
            if accounts != sent_accounts:
                await self.ws.send(protocol.event("accounts", [item.model_dump() for item in accounts]))
                sent_accounts = accounts
            await asyncio.sleep(DEBOUNCE_SECONDS)

    async def processes(self) -> None:
        """Which Remote Control sessions run here: when that changes (the first time on every link)."""
        sent: list[dict[str, Any]] | None = None
        while True:
            running = await asyncio.to_thread(self.api.running)
            if running != sent:
                await self.ws.send(protocol.event("running", running))
                sent = running
            await asyncio.sleep(PROCESS_SECONDS)

    async def usage(self) -> None:
        """What this daemon uses (`usage/`), as last sampled: the hub shows it with the other machines."""
        while True:
            if (usage := self.api.usage()) is not None:
                await self.ws.send(protocol.event("usage", usage.model_dump(mode="json")))
            await asyncio.sleep(USAGE_SECONDS)

    async def plans(self) -> None:
        """The plans this machine read (`subscriptions/`), whole: on every link, then each time they change."""
        reader, sent = self.api.plans, None
        if reader is None:
            await asyncio.Event().wait()  # none here: nothing to send, ever
            return
        while True:
            if reader.version != sent:
                sent = reader.version
                reports = reader.told().model_dump(mode="json")
                await self.ws.send(protocol.event("plan_usage", reports))
            await asyncio.sleep(PLANS_SECONDS)

    async def security(self) -> None:
        """This daemon's security incidents (`security/`): its open one and the one that ended last, whole, on
        every link and each time they are written. The hub tells the owner; an older hub ignores the event."""
        incidents, sent = self.api.incidents, None
        if incidents is None:
            await asyncio.Event().wait()
            return
        while True:
            if incidents.version != sent:
                sent = incidents.version
                told = [s.model_dump(mode="json") for s in incidents.told()]
                await self.ws.send(protocol.event("security", told))
            await asyncio.sleep(PLANS_SECONDS)

    async def offers(self) -> None:
        """Every way this daemon answers (`connection/offers.py`), whole: on every link, then each time it changes
        (LAN mode and Funnel change while linked). An older hub ignores the event."""
        read, sent = self.api.offers, None
        if read is None:
            await asyncio.Event().wait()
            return
        while True:
            offers = (await asyncio.to_thread(read)).model_dump(mode="json")
            if offers != sent:
                await self.ws.send(protocol.event("offers", offers))
                sent = offers
            await asyncio.sleep(OFFERS_SECONDS)

    async def fresh_failures(self) -> None:
        """The failed fresh starts kept here (`sessions/fresh_failures.py`), after a report of the sessions that was
        read later than they were written: the oldest first, each until the hub answers. What it did not take is
        asked again after the next report."""
        while True:
            await self.reported.wait()
            self.reported.clear()
            if self.hub_protocol is None:
                try:
                    await asyncio.wait_for(self.hub_said.wait(), HUB_SAYS_SECONDS)
                except TimeoutError:
                    pass  # one from before it said: it answers no requests either
            for kept in self.failed:
                try:
                    await self.tell_failure(kept)
                except ConnectionClosed:
                    raise
                except Exception as exc:  # noqa: BLE001 - kept: one that is not taken holds up no other
                    logger.warning("the hub did not take the failed fresh start of %s yet: %s", kept.session_id, exc)

    async def tell_failure(self, kept: Kept) -> None:
        starts = self.api.directory.local.fresh_starts
        if starts is None or not await asyncio.to_thread(starts.failures.has, kept.id):
            return  # taken meanwhile, or this node left that hub
        answers = (self.hub_protocol or 1) >= 2
        if answers:
            try:
                await self.asks.call("fresh_start_failed", kept.request(starts.clock()), FAILURE_SECONDS)
            except Invalid as exc:
                if "unknown method" not in str(exc):
                    raise
                answers = False
        if not answers:  # a hub from before: told as it always was, with nothing to say it arrived
            told = {"session_id": kept.session_id, "why": kept.why}
            await self.ws.send(protocol.event("fresh_start_failed", told))
        await asyncio.to_thread(starts.failures.delete, kept.id)

    async def pump(self) -> None:
        while True:
            topic, payload = await self.queue.get()
            if topic == "sessions":
                self.dirty.set()
            elif topic.startswith("conversation:"):
                news: ConversationNews = payload
                items = [i.model_dump(mode="json") for i in news.items]
                told = {"session_id": topic.split(":", 1)[1], "items": items, "thread": news.thread,
                        "numbering": news.numbering}  # fmt: skip
                if news.thoughts:  # apart: an older hub, which knows no such items, does not read them
                    told["thoughts"] = [i.model_dump(mode="json") for i in news.thoughts]
                await self.ws.send(protocol.event("conversation", told))  # an older hub reads neither of the two
            elif topic.startswith("box_unseen:"):  # the hub tells the owner (an older hub: nobody)
                await self.ws.send(protocol.event("box_unseen", {"session_id": topic.split(":", 1)[1]}))
            elif topic == "wrote_to":  # an agent here typed into a session here (an older hub leaves it alone)
                await self.ws.send(protocol.event("wrote_to", payload))
            elif topic.startswith("screen:"):
                ansi = payload.ansi  # a ScreenUpdate: the hub works out its own patches (`terminal/patches.py`)
                await self.ws.send(protocol.event("screen", {"session_id": topic.split(":", 1)[1], "ansi": ansi}))

    async def read(self) -> None:
        async for raw in self.ws:
            if not self.counts():
                continue
            frame = parse(raw if isinstance(raw, str) else raw.decode())
            if frame is not None and isinstance(frame.get("method"), str) and "id" in frame:
                asyncio.create_task(self.answer(frame))
            elif frame is not None and "id" in frame:  # the hub answers this node's request
                self.asks.answered(frame)
            elif frame is not None and isinstance(frame.get("event"), str):
                if frame["event"] == "hub" and isinstance(said := frame.get("data"), dict):
                    self.hub_protocol = said["protocol"] if isinstance(said.get("protocol"), int) else 1
                    self.hub_said.set()
                self.told(frame["event"], frame.get("data"))

    async def answer(self, frame: dict[str, Any]) -> None:
        method, params = frame["method"], frame.get("params") or {}
        try:
            if method not in protocol.METHODS:
                raise Invalid(f"unknown method {method}")
            result: Any = None
            if method in ("watch_screen", "unwatch_screen"):
                self.watch(str(params.get("session_id")), int(params.get("history", 200)), method == "watch_screen")
            elif method == "list_folders":  # never in a worker thread: its folder may be on a drive that hangs
                result = await self.api.folders.list(str(params.get("typed", "")))
            elif method == "mint_token":
                result = await asyncio.to_thread(self.api.mint_token, str(params.get("name", "")), self.joining)
            else:
                result = await asyncio.to_thread(self.api.handle, method, params)
                if method in CHANGES_LIST:
                    self.bus.publish("sessions", None)  # for this node's own clients and the hub
            reply = protocol.answer(frame["id"], result)
        except Exception as exc:  # noqa: BLE001 - every failure goes back to the hub as its status
            if protocol.status_of(exc) == 502 and not isinstance(exc, Unavailable):
                logger.exception("the hub's %s failed here", method)
            reply = protocol.failure(frame["id"], exc)
        try:
            await self.ws.send(reply)
        except ConnectionClosed:
            pass

    def watch(self, session_id: str, history: int, watching: bool) -> None:
        histories = self.screens.setdefault(session_id, [])
        if watching:
            histories.append(history)
            self.monitor.add_viewer(session_id, history)
            self.bus.subscribe(f"screen:{session_id}", self.queue)
        elif history in histories:
            histories.remove(history)
            self.monitor.remove_viewer(session_id, history)
        if not histories:
            self.screens.pop(session_id, None)
            self.bus.unsubscribe(f"screen:{session_id}", self.queue)
