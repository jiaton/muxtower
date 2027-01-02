"""This daemon as a node of a hub: joining it once, then keeping one link open to it, whatever restarts.

The node always dials out (`wss://<hub>/v1/nodes/link`), so it needs no address of its own that the
hub or a phone could reach: a laptop behind any network works. Extra headers from the config go with
every request to the hub, for a gate in front of it. The link says hello, reports the sessions here
whole on every change (and every minute, should a change have been missed), forwards conversation items
as the stream here has them and the screens the hub watches, and answers the hub's requests
(`NodeApi`). When it drops, it is opened again, backing off up to half a minute; a hub that no longer
knows this node closes it with CLOSE_REVOKED, and the node forgets the hub."""

import asyncio
import logging
import random
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, get_args

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException
from websockets.typing import Subprotocol

from muxtower.errors import Conflict, HubOutdated, Invalid, NotSent, Unavailable
from muxtower.infra.bus import EventBus
from muxtower.mcp.caller import CALLER
from muxtower.nodes import protocol
from muxtower.nodes.api import NodeApi
from muxtower.nodes.direct_keys import DirectKeys, joining_of
from muxtower.nodes.models import HubStatus, NodeClaimResult
from muxtower.nodes.session import LinkSession
from muxtower.nodes.store import HubStore, Joined
from muxtower.nodes.update import Updater
from muxtower.runtimes.spec import PlanPick
from muxtower.sessions.monitor import Monitor

logger = logging.getLogger("muxtower.hub")

MAX_BACKOFF_SECONDS = 30.0
FOLLOW_SECONDS = 5.0  # how often a node that follows its hub looks whether an update is due
UNREAD_SECONDS = 1.0  # at the start, how often the file that names the hub is tried again while it cannot be read
STABLE_LINK_SECONDS = 5.0  # a link open this long resets backoff even when it drops with an error
ASK_SECONDS = 20.0
START_ASK_SECONDS = 60.0  # start_session: the hub may start it on another node, which may take 45 s there
# Just started, a node waits this long for its link before answering a team tool without the hub, which would
# say this machine is all there is. Only for the first STARTING_SECONDS: later a link down is told at once.
LINK_WAIT_SECONDS = 5.0
STARTING_SECONDS = 20.0
# Keepalive: the hub must answer a ping within PONG_SECONDS, or the link is taken for dead and made again. The
# hub answers from its event loop, which nothing slow may block (`infra/watchdog.py` logs what does).
PING_SECONDS = 20.0
PONG_SECONDS = 20.0


def link_url(hub: str) -> str:
    return "ws" + hub.rstrip("/").removeprefix("http") + "/v1/nodes/link"


def _picks(params: dict[str, Any]) -> bool:
    """Whether what is asked of the hub is a start_session with a model or an effort."""
    given = params.get("arguments") or {}
    return params.get("tool") == "start_session" and bool(given.get("model") or given.get("effort"))


def _timer(params: dict[str, Any]) -> bool:
    """Whether what is asked of the hub is an agent's timer, or a word on a timer's run."""
    given = params.get("arguments") or {}
    if params.get("tool") == "create_trigger":
        return any(given.get(name) is not None for name in protocol.TIMER_ARGS)
    return params.get("tool") == "change_trigger" and given.get("action") in protocol.TIMER_ACTIONS


def _newer(params: dict[str, Any]) -> dict[str, int]:
    """What is asked of the hub for a trigger that one from before the protocol beside it would drop unsaid."""
    given = params.get("arguments") or {}
    if params.get("tool") != "create_trigger":
        return {}
    since = dict.fromkeys(protocol.PLACE_ARGS, protocol.PLACES_SINCE)
    since |= dict.fromkeys(protocol.EVENT_ARGS, protocol.EVENTS_SINCE)
    return {name: version for name, version in sorted(since.items()) if given.get(name) is not None}


class HubClient:
    def __init__(
        self, store: HubStore, headers: dict[str, str], api: NodeApi, monitor: Monitor, bus: EventBus,
        hello: Callable[[], protocol.Hello], keys: DirectKeys, updater: Updater | None = None,
    ) -> None:  # fmt: skip
        self.store = store
        self.keys = keys  # those made here for the hub's devices: settled before any link
        self._keys_trouble: str | None = None  # why they could not be settled at the last try, as logged
        self.headers = headers
        self.api = api
        self.monitor = monitor
        self.bus = bus
        self.hello = hello
        self.hub_accounts = False
        self.hub_launch_prefs = False  # whether its start_session takes a model and an effort
        self.updater = updater or Updater("never")
        self._update_trouble: str | None = None  # why the last try to start an update failed, as logged
        self._following: asyncio.Task[None] | None = None  # installing the hub's version, `_follow`
        self.connected = False
        self.error: str | None = None
        self._wake: asyncio.Event | None = None
        self._closing: set[asyncio.Task[None]] = set()  # links to a hub before, saying goodbye
        self._loop: asyncio.AbstractEventLoop | None = None
        self._hub: Joined | None = None  # the one the loop links to: what it said is kept, until another is stored
        self._session: LinkSession | None = None
        self.hub_protocol: int | None = None  # the link protocol the hub speaks, from its `hub` event
        # Whether this machine reads its plans (`subscriptions/`), as the hub last said; None: it never said (an
        # older hub), so none are read. Kept over a dropped link: the next one says it again.
        self.plan_usage: bool | None = None
        self.plan_usage_told: list[Callable[[], None]] = []
        # Which choice of a plan Approve picks (`approval/plans.py`), as the hub last said; None: it never said.
        self.plan_approval: PlanPick | None = None
        self.plan_approval_told: list[Callable[[], None]] = []
        self.hub_changed: Callable[[], None] = lambda: None  # its hub is another now, or none: what waited for it goes
        self.started = time.monotonic()
        self._connected_at: float | None = None
        self.down_since: datetime | None = datetime.now().astimezone()  # since when it has had no link

    # --- joining (blocking, from a request thread) --------------------------------------------

    def status(self) -> HubStatus:
        joined = self.store.load()
        if joined is None:
            return HubStatus()
        connected = self.connected and self._hub in (None, joined)  # not the link to a hub before
        return HubStatus(
            url=joined.url, name=joined.name, connected=connected, error=self.error,
            hub_version=self.updater.hub, update=self.updater.available,
            update_how=self.updater.how, update_error=self.updater.failed(),
        )  # fmt: skip

    def join(self, url: str, code: str, accepted: Callable[[], None] = lambda: None) -> HubStatus:
        """Redeems a pairing code made on the hub for this node's own token, then links. `accepted`: run once the hub
        took the code, with the hub before still joined."""
        url = url.rstrip("/")
        try:
            response = httpx.post(
                f"{url}/v1/nodes/claim",
                json={"code": code, "name": self.hello().name},
                headers=self.headers,
                timeout=8,  # within the 10 s the CLI waits
            )
        except httpx.HTTPError as exc:
            raise Unavailable(f"cannot reach the hub: {exc}") from exc
        if response.status_code in (401, 404, 429):
            detail = response.json().get("detail", "") if "json" in response.headers.get("content-type", "") else ""
            raise Invalid(detail or f"the hub refused the code ({response.status_code})")
        if response.status_code != 200:
            raise Unavailable(f"the hub answered {response.status_code}; is a gate in front of it ([hub] headers)?")
        try:
            claimed = NodeClaimResult.model_validate(response.json())
        except ValueError as exc:  # pydantic's ValidationError is one too
            raise Unavailable("the hub's answer was not a node token; is a gate in front of it?") from exc
        accepted()
        self.error = None
        self.store.save(Joined(url=url, name=claimed.name, token=claimed.token))
        self._settle_keys()  # before this answers, as is the next: what was the hub before's is not this one's
        self._forget_told()
        self._changed()
        return self.status()

    def leave(self) -> None:
        if self.store.load() is None:
            raise Conflict("this daemon has not joined a hub")
        self.store.clear()
        self._settle_keys()
        self._forget_told()  # its own settings again, from now
        self._changed()

    def _changed(self) -> None:
        """Another hub is stored, or none. The loop sees to it, in order: it drops the link to the one before, forgets
        what that one said, then links to the new one."""
        if self._loop is None:
            self._forget_told()
            self._forget_kept()
        else:
            self._poke()

    def _settle_keys(self) -> str | None:
        """Blocking. The keys of another joining than the one stored end (`nodes/direct_keys.py`): which one it is, or
        None where that failed. The loop then opens no link and tries again, so a request need not."""
        try:
            joining = self.keys.settle()
        except Exception as exc:  # noqa: BLE001 - whatever it is (a locked database, a file not read): tried again
            if str(exc) != self._keys_trouble:  # once, not at every try
                logger.warning("the direct keys of the hub before could not be ended, trying again: %s", exc)
            self._keys_trouble = str(exc)
            return None
        self._keys_trouble = None
        return joining

    def _forget_told(self) -> None:
        """What the hub before said: until the new one says its own (or, with none, for good) this machine's counts."""
        self.plan_usage = self.plan_approval = self.hub_protocol = self.updater.hub = None
        for told in (*self.plan_usage_told, *self.plan_approval_told):
            try:
                told()
            except Exception:  # the loop that links to the new hub calls this: it goes on
                logger.exception("could not take back what the hub before had said")

    def _forget_kept(self) -> None:
        """After the hub changed. A failure is only logged: what is left behind does no harm, a link that is not
        dropped or a loop that ends would."""
        try:
            self.hub_changed()
        except Exception:
            logger.exception("could not forget what was kept for the hub before")

    def _poke(self) -> None:
        """Wakes the loop: to link now, or to drop the link to a hub that is not the stored one any more."""
        if self._loop is None:
            return
        self._loop.call_soon_threadsafe(self._wake_now)

    def _wake_now(self) -> None:
        if self._wake is not None:
            self._wake.set()

    # --- the link (event loop) ----------------------------------------------------------------

    async def run_loop(self) -> None:
        self._loop = asyncio.get_running_loop()
        wake = self._wake = asyncio.Event()
        self._hub = await self._joined_before(wake)
        link: asyncio.Task[None] | None = None
        backoff = 1.0
        last_logged_error: str | None = None
        try:
            while True:
                self._wake.clear()
                joined = self.store.load()
                if joined != self._hub:
                    self._hub, self.error = joined, None
                    backoff, last_logged_error = 1.0, None
                    self._forget_told()
                    await asyncio.to_thread(self._forget_kept)
                    continue  # yet another one may be stored by now
                settled = await asyncio.to_thread(self._settle_keys)
                if settled is None:
                    self.error = f"no link until the keys made for the hub before are ended: {self._keys_trouble}"
                    await self._pause(self._jittered(backoff))
                    backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
                    continue
                if settled != joining_of(joined):  # another one is stored by now
                    continue
                if joined is None:
                    await self._wake.wait()
                    continue
                self._connected_at = None
                link = asyncio.create_task(self._link(joined))
                await self._while_joined(link, joined)
                if self.store.load() != joined:  # first of all: however it ended, that hub does not count any more
                    self._drop(link)
                    continue
                incompatible = False
                try:
                    link.result()
                    backoff = 1.0
                except ConnectionClosed as exc:
                    if exc.rcvd is not None and exc.rcvd.code == protocol.CLOSE_REVOKED:
                        if self.store.clear_if(joined):
                            logger.warning("the hub %s no longer knows this node; join it again", joined.url)
                        continue
                    if exc.rcvd is not None and exc.rcvd.code == protocol.CLOSE_INCOMPATIBLE:
                        incompatible = True
                        await self._try_update(self.updater.refused, joined)
                        self.error = await asyncio.to_thread(self.updater.advice)
                        logger.warning("the hub refused this node: %s", self.error)
                    else:
                        self.error = f"link closed ({exc.rcvd.code if exc.rcvd else 'no close frame'})"
                except InvalidStatus as exc:
                    self.error = f"the hub answered {exc.response.status_code}"
                except (OSError, TimeoutError, WebSocketException) as exc:
                    self.error = f"cannot reach the hub: {exc}"
                except Exception as exc:
                    logger.exception("hub link failed")
                    self.error = str(exc)
                if self.store.load() != joined:
                    continue
                if (
                    not incompatible
                    and self._connected_at is not None
                    and time.monotonic() - self._connected_at >= STABLE_LINK_SECONDS
                ):
                    backoff = 1.0
                delay = self._jittered(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
                if not incompatible:
                    if self._connected_at is not None:
                        logger.info("lost hub link, reconnecting in %.1fs", delay)
                        last_logged_error = self.error
                    elif self.error != last_logged_error:
                        logger.info("hub link failed, retrying in %.1fs", delay)
                        last_logged_error = self.error
                await self._pause(delay)
        finally:  # this daemon stops
            ending = [task for task in (link, *self._closing) if task is not None]
            for task in ending:
                task.cancel()
            await asyncio.gather(*ending, return_exceptions=True)
            if self._wake is wake:
                self._loop = self._wake = None  # `_changed` sees to it itself from now on

    @staticmethod
    def _jittered(backoff: float) -> float:
        return backoff + random.uniform(0, backoff / 2)  # noqa: S311 - jitter, not security

    async def _pause(self, seconds: float) -> None:
        """That long, or until another hub is stored."""
        assert self._wake is not None
        try:
            await asyncio.wait_for(self._wake.wait(), seconds)
        except TimeoutError:
            pass

    async def _joined_before(self, wake: asyncio.Event) -> Joined | None:
        """The hub this daemon was a node of as it started, which is no change. Waited for while its file cannot be
        read: taken for none, it would be a new hub once it can."""
        while (joined := self.store.load()) is None and self.store.unread:
            try:
                await asyncio.wait_for(wake.wait(), UNREAD_SECONDS)
                return None  # joined one meanwhile: that is a change
            except TimeoutError:
                pass
        return joined

    async def _while_joined(self, link: "asyncio.Task[None]", joined: Joined) -> None:
        """Until the link ends, or its hub is not the stored one any more."""
        assert self._wake is not None
        while not link.done():
            woken = asyncio.create_task(self._wake.wait())
            try:
                await asyncio.wait({link, woken}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                woken.cancel()
            if self.store.load() != joined:
                return
            self._wake.clear()

    def _drop(self, link: "asyncio.Task[None]") -> None:
        """A link to a hub before: nothing is read from it or asked over it from now on. Its closing (up to 10 s with a
        hub that does not answer) goes on by itself, and may overlap the next link."""
        self._session = None
        if self.connected:
            self.connected, self.down_since = False, datetime.now().astimezone()

        def over(ended: "asyncio.Task[None]") -> None:
            self._closing.discard(ended)
            if not ended.cancelled() and (exc := ended.exception()) is not None:
                logger.debug("the link to the hub before ended: %s", exc)

        self._closing.add(link)
        link.add_done_callback(over)
        link.cancel()

    async def _link(self, joined: Joined) -> None:
        subprotocols = [Subprotocol("muxtower"), Subprotocol(f"bearer.{joined.token}")]
        async with connect(
            link_url(joined.url), additional_headers=self.headers, subprotocols=subprotocols,
            max_size=protocol.MAX_FRAME_BYTES, open_timeout=20, ping_interval=PING_SECONDS, ping_timeout=PONG_SECONDS,
        ) as ws:  # fmt: skip
            self.connected, self.error, self.down_since = True, None, None
            self._connected_at = time.monotonic()
            logger.info("linked to the hub %s as %s", joined.url, joined.name)
            self.hub_accounts = self.hub_launch_prefs = False
            session = LinkSession(
                ws,
                self.api,
                self.monitor,
                self.bus,
                self.hello,
                self._told,
                lambda: self.store.last == joined,
                joining_of(joined),
            )
            self._session = session
            try:
                await session.run()
            finally:
                if self._session is session:  # else the next link is up already
                    self._session = None
                    self.connected, self.down_since = False, datetime.now().astimezone()

    def _told(self, kind: str, data: Any) -> None:
        """What the hub tells this node unasked: its version (`update.py`)."""
        if kind == "hub" and isinstance(data, dict):
            self.hub_accounts = data.get("accounts") is True
            self.hub_launch_prefs = data.get("launch_prefs") is True
        if kind == "hub" and isinstance(data, dict) and isinstance(data.get("protocol"), int):
            self.hub_protocol = data["protocol"]
        if kind == "plan_usage" and isinstance(data, dict) and isinstance(data.get("enabled"), bool):
            if data["enabled"] != self.plan_usage:
                self.plan_usage = data["enabled"]
                for told in self.plan_usage_told:
                    told()
        if kind == "plan_approval" and isinstance(data, dict) and data.get("pick") in get_args(PlanPick):
            if data["pick"] != self.plan_approval:
                self.plan_approval = data["pick"]
                for told in self.plan_approval_told:
                    told()
        if kind == "hub":
            self.updater.hear(data)
            if self.updater.follows and (self._following is None or self._following.done()):
                self._following = asyncio.create_task(self._follow())

    async def _follow(self) -> None:
        """Installs the hub's version (and restarts on it); after a failure, again when that is due, whatever the
        link does meanwhile, while this node has a hub that runs a later one."""
        while self.updater.follows and (joined := await asyncio.to_thread(self.store.load)) is not None:
            await self._try_update(self.updater.heard, joined)
            await asyncio.sleep(FOLLOW_SECONDS)

    async def _try_update(self, due: Callable[[], str | None], joined: Joined) -> None:
        """Starts the update that is due, if one is (none while one runs). Never raises: whatever fails here (a locked
        database, say) is logged and tried again, on the next refusal or look; the link and the following go on."""
        try:
            if target := await asyncio.to_thread(due):
                await asyncio.to_thread(self.updater.install, target, self._left(joined, target))
            self._update_trouble = None
        except Exception as exc:  # noqa: BLE001 - see above
            if str(exc) != self._update_trouble:  # once, not every few seconds
                logger.warning("could not start an update to the hub's version, trying again: %s", exc, exc_info=True)
            self._update_trouble = str(exc)

    def _left(self, joined: Joined, version: str) -> Callable[[], str | None]:
        """Whether an update that hub's version asked for is still wanted, for just before it changes anything."""

        def why() -> str | None:
            if self.store.load() != joined:
                return "this computer left the hub that asked for it: nothing was changed"
            if self.updater.available != version:  # it moved on, or another was joined and has not said its own yet
                return f"the hub no longer runs muxtower {version}: nothing was changed"
            return "hub.update is never now: nothing was changed" if self.updater.policy == "never" else None

        return why

    # --- asking the hub (blocking, from a request thread) --------------------------------------

    def link_down(self) -> str:
        """What to tell an agent while this node has no link: that other machines are there, not shown."""
        joined = self.store.load()
        hub = f"the hub {joined.url}" if joined else "its hub"
        since = f" since {self.down_since:%H:%M:%S}" if self.down_since else ""
        why = f": {self.error}" if self.error else ""
        return (
            f"this machine is a node of {hub}, and its link to the hub is down (reconnecting{since}{why}), so "
            "other machines and their sessions are not listed. They are still there: try again in a few seconds"
        )

    def ask(self, method: str, params: dict[str, Any], timeout: float = ASK_SECONDS) -> Any:
        """Something only the hub answers (`protocol.HUB_METHODS`), asked by this node; None when this
        daemon is no node. Unavailable while it has no link, or its hub is too old to answer."""
        if self.store.load() is None:
            return None
        session, loop = self._session, self._loop
        if not self.connected and time.monotonic() - self.started < STARTING_SECONDS:
            deadline = time.monotonic() + LINK_WAIT_SECONDS  # just started: its link is likely a moment away
            while not self.connected and time.monotonic() < deadline:
                time.sleep(0.2)
            session, loop = self._session, self._loop
        if session is None or loop is None or not self.connected:
            raise NotSent(self.link_down())
        if (self.hub_protocol or 1) < 2:
            joined = self.store.load()
            raise HubOutdated(
                f"this machine is a node of the hub {joined.url if joined else ''}, which runs an older muxtower "
                "that answers no team tools: update the hub; other machines are not listed here"
            )
        # Use the protocol of the very link we will call, even during reconnect.
        if method == "team_tool" and params.get("tool") in ("approve", "send_message"):
            if not protocol.supports(session.hub_protocol or 1, "restricted_input"):
                raise HubOutdated("update the hub to protect owner-only prompts before forwarding this tool")
        if _picks(params) and not self.hub_launch_prefs:  # an older hub would drop them unsaid
            raise HubOutdated("the hub runs an older muxtower that takes no model or effort: update the hub")
        if method == "team_tool" and _timer(params) and (session.hub_protocol or 1) < protocol.TIMERS_SINCE:
            raise HubOutdated(
                "the hub must be updated for timers: nothing was made or changed. Tell the owner; until then use what "
                "your CLI has for it"
            )
        newer = _newer(params) if method == "team_tool" else {}
        if new := [name for name, version in newer.items() if (session.hub_protocol or 1) < version]:
            raise HubOutdated(f"the hub must be updated before a trigger can take {', '.join(new)}: nothing was made")
        asked = asyncio.run_coroutine_threadsafe(session.asks.call(method, params, timeout), loop)
        try:
            return asked.result(timeout + 5)
        except Invalid as exc:
            if "unknown method" in str(exc):
                raise Unavailable(f"the hub runs an older muxtower that does not answer {method}: update it") from exc
            raise

    def add_todo(self, text: str, timeout: float = 1.5) -> None:
        """An item in the hub's Todo, over the link there is now: neither a link nor the hub is waited for longer. Due
        a day ago, so the hub pushes it at once, whatever the clock here says."""
        session, loop = self._session, self._loop
        if session is None or loop is None or not self.status().connected:
            raise NotSent(self.link_down())
        item = {"text": text, "due": (datetime.now(UTC) - timedelta(days=1)).isoformat()}
        asked = session.asks.call("inbox", {"op": "add", "body": item}, timeout)
        asyncio.run_coroutine_threadsafe(asked, loop).result(timeout)

    def team_tool(self, tool: str, arguments: dict[str, Any], session_id: str | None) -> str | None:
        """A team tool one of this node's sessions called, answered by the hub (which sees every session);
        None when this daemon is no node. Unavailable when the hub cannot answer it now."""
        if (
            tool == "start_session"
            and (arguments.get("account_id") is not None or arguments.get("resume") is not None)
            and self.store.load() is not None
            and not self.hub_accounts
        ):
            raise NotSent("the hub does not advertise account selection")
        wait = START_ASK_SECONDS if tool == "start_session" else ASK_SECONDS
        # `owner`: whether the caller here is a device (the owner), so the hub types its words unchecked; a hub
        # from before it ignores it. Its caller is this thread's own: forwarded from inside its tool call.
        params = {"tool": tool, "arguments": arguments, "session_id": session_id, "owner": CALLER.get().is_owner}
        result = self.ask("team_tool", params, wait)
        if result is None and self.store.load() is None:
            return None
        return str((result or {}).get("text", ""))
