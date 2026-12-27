"""`muxtower setup`'s pairing step while the daemon is stopped: the state folder says whether a device was ever paired
here (the pairing latch) and which hub this machine joined. It is only looked at, no daemon is started, and Enter
starts pairing only where no device was paired and no hub joined. Made-up data only."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from muxtower.auth.latch import LATCH_FILE
from muxtower.cli.setup import pairing
from muxtower.cli.setup.steps import Mark
from muxtower.infra.db import Database
from muxtower.nodes.store import HubStore, Joined
from tests.setup_fakes import Machine, no_subprocess  # noqa: F401

pytestmark = pytest.mark.usefixtures("no_subprocess")

STOPPED = "the daemon is not running"
FIRST = f"{STOPPED} (pairing starts it)"
PAIRED = f"{STOPPED}; a device was paired here before"
ALLOW = "starts the daemon; a paired device must allow it first (in Todo)"
# With a hub, whether it waits is for the daemon to say: not where no computer joined this one, which no file tells.
CLOSED = f"{STOPPED}; pairing here may need a device's confirmation"
DIRECT = "starts the daemon; a device connected to this machine itself, not through the hub, may have to allow it first"
SCAN = "scan it with the phone's camera; the code works once, 5 minutes"
SECRET = "made-up-token"  # noqa: S105 - made up


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    """A machine a daemon ran on: a database (which setup never opens), no device paired."""
    machine = Machine(tmp_path)
    db = Database(machine.state / "muxtower.db")
    db.migrate()
    db.close()
    return machine


def latch(machine: Machine) -> None:
    (machine.state / LATCH_FILE).write_text("A device was paired here.\n")


def look(folder: Path) -> dict[str, tuple[int, ...]] | None:
    """Every file as it lies there, the folder too. Not when it was last read: any look may move that."""
    if not folder.exists():
        return None
    return {
        str(p.relative_to(folder)): (s.st_ino, s.st_mode, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        for p in [folder, *sorted(folder.rglob("*"))]
        for s in [p.lstat()]
    }


def said(machine: Machine, capfd: pytest.CaptureFixture[str]) -> tuple[Mark, str, list[str], list[str]]:
    """The status and the options; the state folder is as it was, nothing was sent, asked or started."""
    before = look(machine.state)
    ctx = machine.context()
    status, options = pairing.current(ctx), pairing.options(ctx)
    assert look(machine.state) == before
    assert (machine.daemon.started, machine.daemon.requests, machine.asked) == (0, [], [])
    details = [o.detail for o in options]
    out, err = capfd.readouterr()
    assert SECRET not in " ".join([status.text, *details, machine.text(), out, err])
    return status.mark, status.text, [o.key for o in options], details


def test_no_device_was_ever_paired(tmp_path: Path, machine: Machine, capfd: pytest.CaptureFixture[str]) -> None:
    fresh = Machine(tmp_path / "fresh")
    assert said(fresh, capfd)[:3] == (Mark.OK, FIRST, ["pair", "later"]) and not fresh.state.exists()
    mark, text, keys, details = said(machine, capfd)  # it ran, and none was paired (or the owner deleted the latch)
    assert (mark, text, keys) == (Mark.OK, FIRST, ["pair", "later"])
    assert details == [SCAN, "`muxtower pair` any time"]


def test_a_device_was_paired_before(machine: Machine, capfd: pytest.CaptureFixture[str]) -> None:
    latch(machine)
    mark, text, keys, details = said(machine, capfd)
    assert (mark, text, keys) == (Mark.OK, PAIRED, ["later", "pair"])
    assert details == ["`muxtower pair` any time", ALLOW]


def test_the_owner_wrote_open_to_pair_again(machine: Machine, capfd: pytest.CaptureFixture[str]) -> None:
    (machine.state / LATCH_FILE).write_text("open\n")
    mark, text, keys, details = said(machine, capfd)
    assert (mark, text, keys, details[0]) == (Mark.OK, FIRST, ["pair", "later"], SCAN)


def test_enter_starts_nothing_where_a_device_was_paired(machine: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    from muxtower.cli.setup.steps import run_step

    latch(machine)
    monkeypatch.setattr(pairing, "cmd_pair", lambda args, daemon: pytest.fail("pairing was started"))
    machine.answers = [""]
    assert run_step(machine.context(), pairing.PAIR).ok
    assert machine.daemon.started == 0 and "a device was paired here before" in machine.text()


@pytest.mark.parametrize("latched", [False, True])
def test_a_machine_that_reports_to_a_hub(machine: Machine, latched: bool, capfd: pytest.CaptureFixture[str]) -> None:
    HubStore(machine.state / "hub.json").save(Joined("https://hub.example\x1b]0;x\x07", "build-box", SECRET))
    if latched:
        latch(machine)
    mark, text, keys, details = said(machine, capfd)
    assert mark == Mark.OK and keys == ["later", "pair"]
    assert text == f"{CLOSED if latched else FIRST}; this machine reports to the hub https://hub.example]0;x"
    assert details[0] == "pair phones on the hub https://hub.example]0;x: they reach this machine there"
    assert details[1] == (DIRECT if latched else SCAN)


@pytest.mark.parametrize(
    "written",
    [
        f'{{"token": "{SECRET}"',
        json.dumps({"token": SECRET}),
        json.dumps([SECRET]),
        json.dumps({"url": None, "token": SECRET}),
        json.dumps({"url": {"token": SECRET}}),
        "",
    ],
)
@pytest.mark.parametrize("latched", [False, True])
def test_a_hub_file_that_cannot_be_read(
    machine: Machine, latched: bool, written: str, capfd: pytest.CaptureFixture[str]
) -> None:
    (machine.state / "hub.json").write_text(written)
    if latched:
        latch(machine)
    mark, text, keys, details = said(machine, capfd)
    assert mark == Mark.WARNING and keys == ["later", "pair"]
    assert text == f"{CLOSED if latched else FIRST}; whether it reports to a hub is not known"
    assert details == ["`muxtower pair` any time", DIRECT if latched else SCAN]


@pytest.fixture
def closed(machine: Machine, monkeypatch: pytest.MonkeyPatch) -> Iterator[Machine]:
    """Its state folder cannot be looked into: refused here, as permissions refuse nothing to a test run as root."""
    stat, read = Path.stat, Path.read_text

    def refused(path: Path) -> None:
        if path.parent == machine.state:
            raise PermissionError(13, "Permission denied", str(path))

    with monkeypatch.context() as patch:
        patch.setattr(Path, "stat", lambda self, **kw: refused(self) or stat(self, **kw))
        patch.setattr(Path, "read_text", lambda self, *a, **kw: refused(self) or read(self, *a, **kw))
        yield machine


def test_a_folder_that_cannot_be_looked_into(closed: Machine) -> None:
    ctx = closed.context()
    status = pairing.current(ctx)
    assert (status.mark, status.text) == (Mark.WARNING, f"{STOPPED}; whether a device is paired is not known")
    assert [o.key for o in pairing.options(ctx)] == ["later", "pair"]
    assert (closed.daemon.started, closed.daemon.requests) == (0, [])


def test_a_running_daemon_is_asked_whatever_the_folder_says(machine: Machine) -> None:
    latch(machine)
    (machine.state / "hub.json").write_text("{")
    machine.daemon.up = True
    ctx = machine.context()
    assert pairing.current(ctx).text == "0 devices paired"
    assert [o.key for o in pairing.options(ctx)] == ["pair", "later"]
    machine.daemon.replies["GET /v1/devices"] = [{"name": "Ada's phone"}]
    assert pairing.current(ctx).text == "1 device paired"
    options = pairing.options(ctx)
    assert [o.key for o in options] == ["later", "pair"] and "works once" in options[1].detail
