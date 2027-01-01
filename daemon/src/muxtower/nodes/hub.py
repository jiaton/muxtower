"""The nodes joined to this daemon (it is their hub): who they are, whether they are connected, and what
they last reported.

A node joins with a pairing code (`claim`) and gets a token of its own, which opens its link and nothing
else: a node is not a device and cannot use the API. While linked it reports its sessions whole on every
change; the last report is kept in SQLite, so after a restart here, or while the node sleeps, its
sessions are still listed, offline. Events from links arrive on the event loop; reads come from request
threads too, so the state is guarded by a lock that is never held across I/O."""

import asyncio
import hashlib
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from muxtower import __version__
from muxtower.errors import Conflict, NotFound
from muxtower.infra.bus import EventBus
from muxtower.nodes.by_hand import InstallFacts, by_hand
from muxtower.nodes.link import NodeLink
from muxtower.nodes.models import NodeInfo
from muxtower.nodes.protocol import CLOSE_REVOKED, OLDEST, Hello, agree
from muxtower.nodes.repository import NodeRecord, NodeRepository
from muxtower.offers.models import told as told_offers
from muxtower.runtimes.icons import RuntimeIcons, checked_icon
from muxtower.runtimes.models import RuntimeInfo
from muxtower.sessions.fresh_failures import WHY_CHARS, Failed
from muxtower.sessions.launch import AGENTS_OWN
from muxtower.sessions.limit_rounds import says_wait
from muxtower.sessions.models import ConversationItem, ConversationNews, Listing, Session
from muxtower.sessions.resume_rounds import says_limit
from muxtower.teams.tasks import waiting_text
from muxtower.terminal.patches import ScreenFeed
from muxtower.updates.versions import newer
from muxtower.usage.models import MachineUsage

logger = logging.getLogger("muxtower.nodes")


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def slug(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return cleaned or "node"


USAGE_STALE_SECONDS = 60.0  # a node reports what it uses every 10 s


@dataclass(eq=False)
class Node:
    record: NodeRecord
    sessions: dict[str, Session] = field(default_factory=dict)  # by the node's own ids; replaced, never changed
    # Started there (`Nodes.remember`) and in no list of its since: whether one has come without it.
    unlisted: dict[str, bool] = field(default_factory=dict)
    listed: bool = False  # its list came over the link it has now
    whole: bool = False  # its last list, as kept here, was read to the last session
    link: NodeLink | None = None
    screens: dict[str, list[int]] = field(default_factory=dict)  # watched here: local id -> histories
    usage: MachineUsage | None = None  # what its daemon uses, as it last said (`usage/`)
    usage_at: float = 0.0  # monotonic
    home_folder: str | None = None
    default_folder: str | None = None  # where a session given no folder starts there, as it last said
    install: InstallFacts | None = (
        None  # how muxtower was installed there; None: not said (older), or not since we started
    )

    @property
    def online(self) -> bool:
        return self.link is not None and not self.link.closed


def _parse(raw: list[dict[str, Any]], name: str) -> tuple[dict[str, Session], bool]:
    """Its sessions by their ids, and whether every one could be read."""
    whole = True
    sessions: dict[str, Session] = {}
    for item in raw:
        try:
            session = Session.model_validate(item)
        except ValidationError as exc:  # a newer node may send what this daemon cannot read yet
            logger.warning("skipping a session from %s: %s", name, exc.errors()[0]["msg"])
            whole = False
            continue
        sessions[session.id] = session
    return sessions, whole


def _kept(record: NodeRecord) -> Node:
    """As of a start. An empty list is one that never came, as far as the database can say."""
    sessions, whole = _parse(record.sessions, record.name)
    return Node(record, sessions, whole=whole and bool(record.sessions))


class Nodes:
    def __init__(self, repo: NodeRepository, bus: EventBus) -> None:
        self.repo = repo
        self.bus = bus
        self._lock = threading.Lock()
        # What links report is kept from a thread of its own, newest last: never on the event loop, which
        # would stop every node's link (and the API) while the database is slow or its lock taken.
        self._saver = ThreadPoolExecutor(1, thread_name_prefix="node-saves")
        self._unsaved: dict[str, tuple[NodeRecord, Future[None]]] = {}
        self.nodes = {r.name: _kept(r) for r in repo.list()}
        self.loop: asyncio.AbstractEventLoop | None = None  # the loop links run on, once one connects
        # The id a node's session is listed under here, or None when another copy of it is the one listed
        # (`NodeSource.listed_as`): its events go out under the id clients know, or not at all.
        self.listed_as: Callable[[str, Session], str | None] = lambda node, s: f"{node}~{s.id}"
        self.linked: list[Callable[[str], None]] = []  # told a node's name each time it connects (event loop)
        self.plans: Callable[[str, Any], None] | None = None  # a node's `plan_usage` event (event loop)
        self.security: Callable[[str, Any], None] | None = None  # a node's `security` event (event loop)
        self.wrote_to: Callable[[str, Any], None] | None = None  # a node's `wrote_to` event (event loop)
        self.removed: list[Callable[[str], None]] = []  # told a node's name when it is removed
        # Names a new node may not take besides the nodes' own (lowercased): the hub's name and every machine's label
        # (`nodes/labels.py`), so a name or a label always means one machine.
        self.taken: Callable[[], set[str]] = set
        # A node's session that it no longer lists, as it was listed here (`notify/ended.py`; event loop).
        self.vanished: Callable[[Session], None] = lambda _: None
        self.icons: RuntimeIcons | None = None  # where the marks its nodes' runtimes have go, to be served here

        # --- membership ---------------------------------------------------------------------------
        self.screen_feed = ScreenFeed()  # the monitor's, set by the app

    def persist(self, record: NodeRecord) -> "Future[None]":
        """Keeps what `record` holds now, from the saver thread (any thread; never waits): done once it, or
        something newer for the same node, is written."""
        snapshot = replace(record)  # its lists are replaced, never changed in place
        with self._lock:
            queued = self._unsaved.get(record.name)
            done: Future[None] = queued[1] if queued else Future()
            self._unsaved[record.name] = (snapshot, done)
        if queued is None:
            self._saver.submit(self._save, record.name)
        return done

    def _save(self, name: str) -> None:
        with self._lock:
            snapshot, done = self._unsaved.pop(name)
        try:
            self.repo.save(snapshot)
        except Exception as exc:
            logger.exception("could not keep what %s reported", name)
            done.set_exception(exc)
        else:
            done.set_result(None)

    def flush(self, timeout: float = 10) -> None:
        """Waits until what was handed to `persist` so far is written (tests, shutdown)."""
        self._saver.submit(lambda: None).result(timeout)

    def claim(self, wanted: str) -> tuple[str, str]:
        """A new node named after `wanted` (made unique): (its name, its token, shown once)."""
        token = "mxn_" + secrets.token_urlsafe(32)
        with self._lock:
            base, n = slug(wanted), 2
            name = base
            taken = self.taken()
            while name in self.nodes or name.lower() in taken:
                name, n = f"{base}-{n}", n + 1
            record = NodeRecord(name=name, token_hash=token_hash(token), joined_at=datetime.now(UTC))
            self.repo.add(record)
            self.nodes[name] = Node(record)
        return name, token

    def authenticate(self, token: str) -> str | None:
        if not token:
            return None
        presented = token_hash(token)
        with self._lock:
            return next(
                (n for n, node in self.nodes.items() if secrets.compare_digest(node.record.token_hash, presented)), None
            )

    def revoke(self, name: str) -> None:
        with self._lock:
            node = self.nodes.pop(name, None)
        if node is None:
            raise NotFound(f"no node named {name}")
        self.repo.delete(name)
        if node.link is not None and self.loop is not None:
            self.loop.call_soon_threadsafe(node.link.close, CLOSE_REVOKED)
        if self.icons is not None:
            self.icons.forget(name)
        for listener in self.removed:
            listener(name)
        self.bus.publish("sessions", None)

    def infos(self) -> list[NodeInfo]:
        with self._lock:
            return [self._info(name, node) for name, node in sorted(self.nodes.items())]

    @staticmethod
    def _info(name: str, node: Node) -> NodeInfo:
        # Archived sessions are counted apart: a machine keeps them by the hundred, and they run nothing.
        archived = sum(1 for s in node.sessions.values() if s.listing is Listing.ARCHIVED)
        update = __version__ if newer(__version__, node.record.version) else None
        return NodeInfo(
            name=name,
            online=node.online,
            version=node.record.version,
            update=update,
            update_how=by_hand(node.install, update, "there") if update else None,
            joined_at=node.record.joined_at,
            last_seen=None if node.online else node.record.last_seen,
            sessions=len(node.sessions) - archived,
            archived=archived,
            runtimes=[RuntimeInfo.model_validate(r) for r in node.record.runtimes],
            reported_url=node.record.reported_url,
            direct_url=node.record.direct_url,
            default_folder=node.default_folder,
            home_folder=node.home_folder,
            accounts=node.link.accounts if node.online and node.link else None,
            offers=node.link.offers if node.online and node.link else None,
        )  # fmt: skip

    def set_default_folder(self, name: str, folder: str | None) -> None:
        """What a node now says its default folder is (its settings changed from the hub)."""
        with self._lock:
            if node := self.nodes.get(name):
                node.default_folder = folder

    def all(self) -> dict[str, Node]:
        with self._lock:
            return dict(self.nodes)

    def reporting(self) -> dict[str, bool]:
        """Each node, with whether its link is up and its list of sessions came over it."""
        with self._lock:
            return {name: node.online and node.listed for name, node in self.nodes.items()}

    def kept_lists(self) -> dict[str, list[Session]]:
        """The last list of each node that is offline, where it was read whole: what is not in it is gone there. With
        those started there that no list had yet (`unlisted`)."""
        with self._lock:
            offline = {name: node for name, node in self.nodes.items() if node.whole and not node.online}
            return {name: list(node.sessions.values()) for name, node in offline.items()}

    def says_wait(self) -> bool:
        """Whether a node says of any of its sessions what `LimitRounds` looks at; as they came, no list made."""
        with self._lock:
            lists = [node.sessions for node in self.nodes.values()]
        return any(says_wait(session) for sessions in lists for session in sessions.values())

    def says_limit(self) -> bool:
        """Whether a node has a session at a usage limit that can be resumed, likewise."""
        with self._lock:
            lists = [node.sessions for node in self.nodes.values()]
        return any(says_limit(session) for sessions in lists for session in sessions.values())

    def remember(self, node: Node, session: Session) -> None:
        """A session the node just started (again), listed before its node's next report comes; and kept through that
        one if it says nothing of it (`_sessions`). Any thread: a report that has it running can be here first."""
        with self._lock:
            known = node.sessions.get(session.id)
            if known is not None and known.archived_at is None and session.id not in node.unlisted:
                return
            node.sessions = {**node.sessions, session.id: session}
            node.unlisted = {**node.unlisted, session.id: False}

    def watch(self, node: Node, session_id: str, history: int, watching: bool) -> None:
        """Which of the node's screens are watched here (to watch again after a reconnect)."""
        with self._lock:
            histories = node.screens.setdefault(session_id, [])
            if watching:
                histories.append(history)
            elif history in histories:
                histories.remove(history)
            if not histories:
                node.screens.pop(session_id, None)

    def node(self, name: str) -> Node:
        with self._lock:
            found = self.nodes.get(name)
        if found is None:
            raise NotFound(f"no node named {name}")
        return found

    def link_of(self, name: str) -> NodeLink:
        node = self.node(name)
        if not node.online or node.link is None:
            raise Conflict(f"{name} is offline")
        return node.link

    # --- links (event loop) -------------------------------------------------------------------

    async def attach(self, name: str, link: NodeLink, hello: Hello) -> None:
        """A node connected (a newer link replaces an older one): `take`, then `welcome`, waited for."""
        if (watched := self.take(name, link, hello)) is not None:
            await self.welcome(name, link, watched)

    def take(self, name: str, link: NodeLink, hello: Hello) -> dict[str, list[int]] | None:
        """On the event loop, at once: the link is this node's now (an older one is closed). The screens it had
        watched, for `welcome`; None for a node this hub does not know."""
        self.loop = asyncio.get_running_loop()
        with self._lock:
            node = self.nodes.get(name)
            if node is None:
                return None
            old, node.link = node.link, link
            node.record.version = hello.version
            node.record.runtimes = [r.model_dump(mode="json") for r in hello.runtimes]
            node.record.platform = hello.platform or node.record.platform
            node.record.reported_url = hello.url
            node.listed = False
            node.unlisted = {}  # each list of a new link is read after any start's answer over the old one
            node.default_folder = hello.default_folder
            node.home_folder = hello.home_folder
            node.install = hello.install
            link.accounts = hello.accounts
            link.offers = None  # not known until it says (`offers`): an older node never does
            link.launch_prefs = hello.launch_prefs
            link.create_cwd = hello.create_cwd
            link.protocol_version = agree(hello.protocol, hello.oldest) or OLDEST
            if self.icons is not None:  # checked here, few and small: on the loop with the rest of the hello
                checked = [checked_icon(frame.svg.encode(), f"from node {name}") for frame in hello.icons]
                self.icons.replace(name, [icon for icon in checked if icon])
            node.record.last_seen = datetime.now(UTC)
            watched = {sid: list(h) for sid, h in node.screens.items()}
        if old is not None:
            old.close()
        self.persist(node.record)
        logger.info("node %s connected (%s)", name, hello.version)
        for told in self.linked:
            told(name)
        self.bus.publish("sessions", None)
        return watched

    async def welcome(self, name: str, link: NodeLink, watched: dict[str, list[int]]) -> None:
        """What a new link is asked first: screens watched again, devices revoked while it was away. It waits on
        the node's answers and the database, so the link's frames must be read meanwhile: the hub runs it beside
        its reading (`routes.py`), never before it (an unread frame stops the reading, and the node's pings)."""
        for session_id, histories in watched.items():
            for history in histories:
                await link.notify("watch_screen", {"session_id": session_id, "history": history})
        # Devices revoked while it was away (`direct.py`); the database off the event loop.
        for token_name in await asyncio.to_thread(self.repo.revocations, name):
            try:
                await link.call("revoke_token", {"name": token_name}, 20)
            except Exception as exc:  # noqa: BLE001 - an older node made none; tried again next time otherwise
                if "unknown method" not in str(exc):
                    logger.warning("could not revoke %s on %s yet: %s", token_name, name, exc)
                    continue
            await asyncio.to_thread(self.repo.revoked, name, token_name)

    def detach(self, name: str, link: NodeLink) -> None:
        link.close()
        with self._lock:
            node = self.nodes.get(name)
            if node is None or node.link is not link:
                return
            node.link = None
            node.record.last_seen = datetime.now(UTC)
        self.persist(node.record)
        logger.info("node %s disconnected", name)
        self.bus.publish("sessions", None)

    def on_event(self, name: str, kind: str, data: Any) -> None:
        if kind == "sessions" and isinstance(data, list):
            self._sessions(name, data)
        elif kind in ("conversation", "screen") and isinstance(data, dict):
            self._forward(name, data, kind)
        elif kind == "fresh_start_failed" and isinstance(data, dict):
            self._fresh_start_failed(name, data)
        elif kind == "box_unseen" and isinstance(data, dict):
            self._box_unseen(name, data)
        elif kind == "running" and isinstance(data, list):
            self._running(name, data)
        elif kind == "usage" and isinstance(data, dict):
            self._usage(name, data)
        elif kind == "plan_usage" and self.plans is not None:
            self.plans(name, data)
        elif kind == "security" and self.security is not None:
            self.security(name, data)
        elif kind == "wrote_to" and self.wrote_to is not None:
            self.wrote_to(name, data)
        elif kind == "offers":
            self._offers(name, data)

    def _offers(self, name: str, data: Any) -> None:
        offers = told_offers(data)
        with self._lock:
            node = self.nodes.get(name)
            if node is not None and node.link is not None:
                node.link.offers = offers

    def tell_all(self, kind: str, data: Any) -> None:
        """From any thread: an event to every node linked now."""
        loop = self.loop
        if loop is None:
            return
        with self._lock:
            links = [n.link for n in self.nodes.values() if n.link is not None]
        for link in links:
            asyncio.run_coroutine_threadsafe(link.tell(kind, data), loop)

    def _usage(self, name: str, data: dict[str, Any]) -> None:
        try:
            usage = MachineUsage.model_validate(data).model_copy(update={"machine": name})
        except ValidationError:
            return
        with self._lock:
            if node := self.nodes.get(name):
                node.usage, node.usage_at = usage, time.monotonic()

    def usages(self) -> list[MachineUsage]:
        """What each node's daemon last said it uses; stale when that is old or the node is offline."""
        now = time.monotonic()
        with self._lock:
            known = [(n, n.usage) for n in self.nodes.values() if n.usage is not None]
        return [
            u.model_copy(update={"stale": not n.online or now - n.usage_at > USAGE_STALE_SECONDS}) for n, u in known
        ]

    def _running(self, name: str, raw: list[dict[str, Any]]) -> None:
        with self._lock:
            node = self.nodes.get(name)
            if node is None or node.record.running == raw:
                return
            node.record.running = raw
        self.persist(node.record)
        self.bus.publish("sessions", None)

    def remember_launch_prefs(self, name: str, runtime: str, *, model: str | None, effort: str | None) -> None:
        """The owner's pick, as the node has just stored it: what it says of its runtimes comes only as it links."""
        picks = {"default_model": model, "default_effort": effort}
        said = {k: None if v.strip() in ("", AGENTS_OWN) else v.strip() for k, v in picks.items() if v is not None}
        with self._lock:
            node = self.nodes.get(name)
            if node is None:
                return
            node.record.runtimes = [r | said if r.get("name") == runtime else r for r in node.record.runtimes]
        self.persist(node.record)

    def _sessions(self, name: str, raw: list[dict[str, Any]]) -> None:
        """The node's list, whole. A node reads and sends its lists one after another, so of those that come after a
        start's answer only the first can have been read before the start: a session just started stays through one
        list without it (or with it still archived), and the next one decides. So one that ended before any list had
        it can stay listed until then, a minute at most."""
        fresh, whole = _parse(raw, name)
        while True:
            with self._lock:
                node = self.nodes.get(name)
                before = node.sessions if node is not None else {}
            # Under the ids listed here, while they are still listed (it takes the lock itself).
            listed_ids = {sid: self.listed_as(name, s) for sid, s in before.items() if sid not in fresh}
            with self._lock:
                node = self.nodes.get(name)
                if node is None:
                    return
                if node.sessions is not before:
                    continue  # a start's answer was taken up meanwhile
                kept = {
                    sid: before[sid] for sid, missed in node.unlisted.items()
                    if not missed and ((said := fresh.get(sid)) is None or said.archived_at is not None)
                }  # fmt: skip
                node.unlisted = dict.fromkeys(kept, True)
                node.sessions, node.listed, node.whole = fresh | kept, True, whole
                node.record.sessions = raw
                node.record.last_seen = datetime.now(UTC)
                break
        gone = [
            before[sid].model_copy(update={"id": listed})
            for sid, listed in listed_ids.items()
            if listed is not None and sid not in kept
        ]
        self.persist(node.record)
        for session in fresh.values():
            prior = before.get(session.id)
            # Not on first sight (like every source): no alerts for prompts that were there before.
            listed = self.listed_as(name, session)
            if listed and session.needs_attention and prior is not None and prior.state != session.state:
                self.bus.publish(f"attention:{listed}", None)
        for last in gone:
            try:
                self.vanished(last)
            except Exception:
                logger.exception("after %s let go of a session", name)
        self.bus.publish("sessions", None)

    def _fresh_start_failed(self, name: str, data: dict[str, Any]) -> None:
        """An older node's word that a fresh start of one of its sessions failed there, told under the id listed here.
        A newer one asks for it to be taken (`failures.py`)."""
        if (listed := self.listed_here(name, str(data.get("session_id")))) is not None:
            self.bus.publish(f"fresh_start_failed:{listed}", Failed(str(data.get("why") or "")[:WHY_CHARS]))

    def _box_unseen(self, name: str, data: dict[str, Any]) -> None:
        """What is held there for one of its sessions waits for an input box that is not seen: told as the other is."""
        if (listed := self.listed_here(name, str(data.get("session_id")))) is not None:
            self.bus.publish(f"undelivered:{listed}", waiting_text(listed))

    def listed_here(self, name: str, session_id: str) -> str | None:
        with self._lock:
            node = self.nodes.get(name)
            session = node.sessions.get(session_id) if node else None
        return self.listed_as(name, session) if session else None

    def _forward(self, name: str, data: dict[str, Any], kind: str) -> None:
        with self._lock:
            node = self.nodes.get(name)
            session = node.sessions.get(str(data.get("session_id"))) if node else None
        listed = self.listed_as(name, session) if session else None
        if listed is None:
            return
        topic = f"{kind}:{listed}"
        if kind == "screen":
            self.screen_feed.publish(self.bus, listed, str(data.get("ansi", "")))  # patches worked out here
            return
        try:
            told = [*(data.get("items") or []), *(data.get("thoughts") or [])]
            items = [ConversationItem.model_validate(i) for i in told]
        except ValidationError:
            return
        thread, numbering = (v if isinstance(v := data.get(k), str) else None for k in ("thread", "numbering"))
        self.bus.publish(topic, ConversationNews(items, thread, numbering))  # an older node tells neither
