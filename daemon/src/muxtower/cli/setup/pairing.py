"""Step 4: pair a phone: `muxtower pair` itself (its QR code, its confirmation when a device was paired before),
then waiting until the scan pairs a device. Only a device paired after the code was made counts, so one paired
another way meanwhile is not taken for this scan.

With the daemon stopped, two files in its state folder say what matters: the pairing latch, which alone decides
whether pairing waits for a paired device (`auth/latch.py`), and the hub this machine joined. Only looked at; never the
database, which cannot be read as it lies there (a stop leaves the last writes in its WAL)."""

import argparse
import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from muxtower.auth.latch import LATCH_FILE
from muxtower.cli.client import DaemonError
from muxtower.cli.pair import cmd_pair
from muxtower.cli.setup.steps import Context, Mark, Option, Outcome, Status, Step, clean

POLL_SECONDS = 2.0


def _devices(ctx: Context) -> list[dict[str, str]] | None:
    try:
        found = ctx.daemon.request("GET", "/v1/devices")
    except DaemonError:
        return None
    return found if isinstance(found, list) else None


def _hub(ctx: Context) -> str | None:
    try:
        hub = ctx.daemon.request("GET", "/v1/hub")
    except DaemonError:
        return None
    return clean(hub["url"]) if isinstance(hub, dict) and hub.get("url") else None


@dataclass(frozen=True)
class Stopped:
    """What the state folder of a stopped daemon says."""

    paired: bool | None  # the latch is there: pairing waits for a device; None: not known
    hub: str | None
    hub_known: bool

    @property
    def linked(self) -> bool:
        """It reports to a hub, or may. The latch then need not mean that a device was paired here: a token
        this machine gave out for the hub closes it too, and the owner's app shows the hub's Todo, not this one's."""
        return bool(self.hub) or not self.hub_known


def _stopped(ctx: Context) -> Stopped:
    folder = ctx.settings.state_dir
    paired: bool | None = True
    try:
        (folder / LATCH_FILE).stat()  # not `exists`, which newer Pythons answer with no where they may not look
    except FileNotFoundError:
        paired = False
    except OSError:
        paired = None
    hub: str | None = None
    hub_known = True
    try:
        url = json.loads((folder / "hub.json").read_text())["url"]  # nothing else of it is said: it holds a token
        hub = clean(url) if isinstance(url, str) else ""
        hub_known = bool(hub)
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError):
        hub_known = False
    return Stopped(paired, hub, hub_known)


def _stopped_status(found: Stopped) -> Status:
    said = "the daemon is not running"
    if found.paired is None:
        return Status(Mark.WARNING, f"{said}; whether a device is paired is not known")
    if not found.paired:
        said += " (pairing starts it)"
    elif found.linked:
        said += "; pairing here needs a device's confirmation"
    else:
        said += "; a device was paired here before"
    if not found.hub_known:
        return Status(Mark.WARNING, f"{said}; whether it reports to a hub is not known")
    return Status(Mark.OK, f"{said}; this machine reports to the hub {found.hub}" if found.hub else said)


def current(ctx: Context) -> Status:
    if not ctx.daemon.running():
        return _stopped_status(_stopped(ctx))
    devices = _devices(ctx)
    if devices is None:
        return Status(Mark.WARNING, "the daemon did not say which devices are paired")
    hub = _hub(ctx)
    said = f"{len(devices)} device{'s' if len(devices) != 1 else ''} paired"
    return Status(Mark.OK, f"{said}; this machine reports to the hub {hub}" if hub else said)


def options(ctx: Context) -> list[Option]:
    pair = Option("pair", "Show the QR code", "scan it with the phone's camera; the code works once, 5 minutes")
    later = Option("later", "Not now", "`muxtower pair` any time")
    if ctx.daemon.running():
        hub = _hub(ctx)
        wait = bool(hub or _devices(ctx))
    else:
        found = _stopped(ctx)
        hub = found.hub
        wait = found.linked or found.paired is not False
        if found.paired:
            allow = "a paired device must allow it first (in Todo)"
            if found.linked:
                allow = "a device connected to this machine itself, not through the hub, must allow it first"
            pair = replace(pair, detail=f"starts the daemon; {allow}")
    if hub:
        later = replace(later, detail=f"pair phones on the hub {hub}: they reach this machine there")
    return [later, pair] if wait else [pair, later]


def _created(device: dict[str, str]) -> datetime | None:
    try:
        created = datetime.fromisoformat(str(device.get("created_at")))
    except ValueError:
        return None
    return created if created.tzinfo else created.replace(tzinfo=UTC)


def wait_for_scan(ctx: Context, since: datetime, before: set[str]) -> Outcome:
    seconds = ctx.settings.pairing.code_ttl_seconds
    ctx.say("", "Waiting for the phone to scan the code (Ctrl-C stops waiting)…")
    end = ctx.clock() + seconds
    try:
        while ctx.clock() < end:
            for device in _devices(ctx) or []:
                created = _created(device)
                if created is not None and created >= since and device.get("name") not in before:
                    return Outcome(True, f"Paired: {clean(device.get('name', ''))}", changed=True)
            ctx.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        return Outcome(True, "Stopped waiting; the code still works until it expires", warning=True)
    return Outcome(False, "No device paired before the code expired: `muxtower pair` makes a new one")


def apply(ctx: Context, option: Option) -> Outcome:
    if option.key != "pair":
        return Outcome(True, "No phone paired now: `muxtower pair` any time")
    try:
        ctx.daemon.ensure_running()
    except DaemonError as exc:
        return Outcome(False, f"The daemon is not running: {exc}")
    before = {str(d.get("name")) for d in _devices(ctx) or []}
    since = ctx.now().replace(microsecond=0)  # a time kept to the second still counts
    args = argparse.Namespace(url=None, app=None, revoke=None, join=None, code=None, leave=False, lan=False)
    try:
        if cmd_pair(args, ctx.daemon) != 0:
            return Outcome(False, "No pairing code: see above")
    except DaemonError as exc:
        return Outcome(False, f"No pairing code: {exc}")
    return wait_for_scan(ctx, since, before)


PAIR = Step("pair", "Pair a phone", "Pair a phone now?", current, options, apply)
