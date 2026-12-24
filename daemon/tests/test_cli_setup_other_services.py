"""`muxtower setup` where another service already runs muxtower (a launch agent or a user unit somebody wrote): named
with its file, kept unless the owner picks to replace it, never joined by a second one, and put back when
muxtower's own does not start. Made-up labels; every service call faked."""

import plistlib
from pathlib import Path

import pytest

from muxtower.cli.setup import service
from muxtower.cli.setup.managed import plist_path, unit_path
from muxtower.cli.setup.others import runs_muxtower
from muxtower.cli.setup.steps import Option, run_step
from muxtower.cli.setup.system import LABEL, UNIT, Ran, allowed
from muxtower.cli.setup.units import carried, plist, unit
from tests.setup_fakes import NO_CHOICE, UID, USER, Machine, no_subprocess  # noqa: F401

pytestmark = pytest.mark.usefixtures("no_subprocess")

OTHER = "com.example.muxtower"
SERVE = ["/opt/tools/bin/muxtower", "serve"]


class Services:
    """launchd or systemd as a machine has it: which services are loaded or enabled, which one runs the daemon."""

    def __init__(self, machine: Machine, kill_mode: str = "process") -> None:
        self.machine, self.kill_mode = machine, kill_mode
        self.loaded: set[str] = set()
        self.running: set[str] = set()
        self.broken: set[str] = set()  # started, never answers
        self.recorded = machine.system.run
        machine.system.run = self.run  # type: ignore[method-assign]

    def up(self, name: str) -> None:
        self.loaded.add(name)
        if name not in self.broken and not self.running:
            self.running.add(name)
        self.machine.daemon.up = bool(self.running)

    def down(self, name: str) -> None:
        self.running.discard(name)
        self.machine.daemon.up = bool(self.running)

    def run(self, argv: list[str]) -> Ran:
        done = self.recorded(argv)
        if argv[0] == "launchctl":
            if argv[1] == "bootstrap":
                self.up(plistlib.loads(Path(argv[3]).read_bytes())["Label"])
                return done
            label = argv[2].split("/")[-1]
            if argv[1] == "bootout":
                self.loaded.discard(label)
                self.down(label)
            elif argv[1] == "kickstart":
                self.up(label)
            elif argv[1] == "print":
                if label not in self.loaded:
                    return Ran(113, "", "not found")
                return Ran(0, "\tpid = 4242\n" if label in self.running else "\tstate = not running\n")
        elif argv[0] == "loginctl" and argv[1] == "show-user":
            return Ran(0, "yes\n")
        elif argv[0] == "systemctl" and len(argv) > 3:
            sub, name = argv[2], argv[3]
            if sub == "show":
                return Ran(0, f"{self.kill_mode}\n")
            if sub == "is-enabled":
                return Ran(0, "enabled\n") if name in self.loaded else Ran(1, "disabled\n")
            if sub == "is-active":
                return Ran(0, "active\n") if name in self.running else Ran(3, "inactive\n")
            if sub == "enable":
                self.loaded.add(name)
            elif sub == "disable":
                self.loaded.discard(name)
            elif sub == "start":
                was = name in self.loaded
                self.up(name)
                if not was:
                    self.loaded.discard(name)
            elif sub == "stop":
                self.down(name)
        return done


def agent(machine: Machine, argv: list[str] = SERVE, label: str = OTHER) -> Path:
    path = machine.home / "Library" / "LaunchAgents" / f"{label}.plist"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps({"Label": label, "ProgramArguments": argv, "RunAtLoad": True}))
    return path


def written(machine: Machine, name: str = "agents-daemon.service", more: str = "") -> Path:
    path = unit_path(machine.env, machine.home).parent / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"[Service]\nExecStart={' '.join(SERVE)}\nKillMode=process\n{more}")
    return path


def one(tmp_path: Path, platform: str, answers: list[str], up: bool = True) -> tuple[Machine, Services, Path, str]:
    """A machine with one service somebody wrote: (it, its services, that one's file, its name)."""
    machine = Machine(tmp_path, platform, answers)
    services = Services(machine)
    path = agent(machine) if platform == "darwin" else written(machine)
    name = OTHER if platform == "darwin" else path.name
    if up:
        services.up(name)
    return machine, services, path, name


def own(machine: Machine) -> Path:
    return plist_path(machine.home) if machine.platform == "darwin" else unit_path(machine.env, machine.home)


# --- told apart -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "found"),
    [
        (SERVE, True),
        (["/usr/bin/python3", "-m", "muxtower", "serve"], True),
        (["/bin/zsh", "-lc", "exec muxtower serve"], True),
        (["/usr/bin/env", "A=b", "muxtower", "serve", "--port", "8731"], True),
        (["/opt/tools/bin/muxtower", "serve", "--port=9000"], False),  # another daemon, on its own port
        (["/opt/tools/bin/muxtower", "serve", "--dev"], False),
        (["/opt/tools/bin/muxtower", "trigger", "mail"], False),
        (["/opt/tools/bin/other", "serve"], False),
        (["/bin/sh", "-c", "echo 'unbalanced"], False),
        ([], False),
    ],
)
def test_only_what_serves_on_this_port_counts(argv: list[str], found: bool) -> None:
    assert runs_muxtower(argv, 8731) is found


@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("up", [True, False], ids=["loaded", "not-loaded"])
def test_another_service_is_named_with_its_file(tmp_path: Path, platform: str, up: bool) -> None:
    machine, _, path, name = one(tmp_path, platform, [""], up)
    run_step(machine.context(), service.SERVICE)
    text = machine.text()
    assert name in text and str(path.relative_to(machine.home)) in text
    assert "holds the port" not in text and ("running now" in text) is up


@pytest.mark.parametrize("answers", NO_CHOICE.values(), ids=NO_CHOICE)
@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_keeping_it_is_the_default_and_writes_nothing(tmp_path: Path, platform: str, answers: list[str]) -> None:
    machine, _, path, _ = one(tmp_path, platform, answers)
    before = path.read_bytes()
    run_step(machine.context(), service.SERVICE)
    assert machine.system.changing() == [] and not own(machine).exists()
    assert path.read_bytes() == before and [p.name for p in path.parent.iterdir()] == [path.name]


def test_files_that_run_something_else_or_cannot_be_read_are_passed_over(tmp_path: Path) -> None:
    machine = Machine(tmp_path, "darwin")
    Services(machine)
    agent(machine, ["/opt/tools/bin/backup"], "com.example.backup")
    (machine.home / "Library" / "LaunchAgents" / "com.example.broken.plist").write_bytes(b"<plist><dict>")
    (machine.home / "Library" / "LaunchAgents" / "com.example.list.plist").write_bytes(plistlib.dumps(["muxtower"]))
    assert [o.key for o in service.options(machine.context())] == ["later", "install"]


# --- replaced -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("up", [True, False], ids=["running", "not-loaded"])
def test_replace_moves_its_file_aside_and_starts_muxtowers_own(tmp_path: Path, platform: str, up: bool) -> None:
    machine, services, path, name = one(tmp_path, platform, ["2"], up)
    before = path.read_bytes()
    run_step(machine.context(), service.SERVICE)
    assert "your sessions keep running" in machine.text()
    assert not path.exists() and path.with_name(f"{path.name}.off").read_bytes() == before
    mine = LABEL if platform == "darwin" else UNIT
    assert own(machine).exists() and services.running == {mine} and services.loaded == {mine}


def test_a_file_moved_aside_before_is_not_overwritten(tmp_path: Path) -> None:
    machine, _, path, _ = one(tmp_path, "darwin", ["2"])
    path.with_name(f"{path.name}.off").write_text("an older one")
    run_step(machine.context(), service.SERVICE)
    assert path.with_name(f"{path.name}.off").read_text() == "an older one"
    assert path.with_name(f"{path.name}.off-2").exists()


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_the_other_one_is_put_back_when_muxtowers_own_does_not_start(tmp_path: Path, platform: str) -> None:
    machine, services, path, name = one(tmp_path, platform, ["2"])
    services.broken = {LABEL, UNIT}
    before = path.read_bytes()
    outcome = run_step(machine.context(), service.SERVICE)
    assert not outcome.ok and "put back" in machine.text()
    assert path.read_bytes() == before and not own(machine).exists()
    assert services.running == {name} and services.loaded == {name}


@pytest.mark.parametrize("same_name", [False, True], ids=["another-name", "muxtowers-own-name"])
@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_a_service_that_cannot_be_stopped_is_left_as_it_is(tmp_path: Path, platform: str, same_name: bool) -> None:
    machine = Machine(tmp_path, platform, ["2"])
    services = Services(machine)
    mac = platform == "darwin"
    name = (LABEL if mac else UNIT) if same_name else (OTHER if mac else "agents-daemon.service")
    path = agent(machine, label=name) if mac else written(machine, name)
    services.up(name)
    before, run = path.read_bytes(), machine.system.run

    def stuck(argv: list[str]) -> Ran:
        return Ran(5) if argv[1] == "bootout" or argv[2:] == ["stop", name] else run(argv)

    machine.system.run = stuck  # type: ignore[method-assign]
    outcome = run_step(machine.context(), service.SERVICE)
    assert not outcome.ok and f"{name} could not be stopped" in machine.text() and "Could not" not in machine.text()
    assert path.read_bytes() == before and [p.name for p in path.parent.iterdir()] == [path.name]
    assert services.running == {name} and services.loaded == {name}


@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("starts", [True, False])
def test_one_written_under_muxtowers_own_name_is_replaced_and_put_back_too(
    tmp_path: Path, platform: str, starts: bool
) -> None:
    machine = Machine(tmp_path, platform, ["2"])
    services = Services(machine)
    name = LABEL if platform == "darwin" else UNIT
    path = agent(machine, label=name) if platform == "darwin" else written(machine, name)
    services.up(name)
    before, off = path.read_bytes(), path.with_name(f"{path.name}.off")
    if not starts:
        up = services.up
        services.up = lambda n: up(n) if path.read_bytes() == before else services.loaded.add(n)  # type: ignore
    outcome = run_step(machine.context(), service.SERVICE)
    assert outcome.ok is starts and services.running == {name}
    assert (off.read_bytes() == before and path.read_bytes() != before) if starts else path.read_bytes() == before
    assert off.exists() is starts


def test_ctrl_c_while_replacing_puts_the_other_one_back(tmp_path: Path) -> None:
    machine, services, path, name = one(tmp_path, "darwin", ["2"])
    services.broken = {LABEL}

    def interrupted(_: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_step(machine.context(sleep=interrupted), service.SERVICE)
    assert path.exists() and not own(machine).exists() and services.running == {name}
    assert "put back" in machine.text()


@pytest.mark.parametrize("key", ["install", "remove", "drop_other", "nonsense"])
def test_no_other_option_touches_it(tmp_path: Path, key: str) -> None:
    machine = Machine(tmp_path, "linux")
    Services(machine, kill_mode="control-group")
    path = written(machine)
    assert not service.apply(machine.context(), Option(key, key)).ok
    assert path.exists() and machine.system.changing() == [] and not own(machine).exists()


def test_a_unit_is_read_as_systemd_reads_it(tmp_path: Path) -> None:
    machine = Machine(tmp_path, "linux")
    Services(machine)
    written(machine, "a.service").write_text("[Service]\n ExecStart = -/usr/bin/env \\\n  muxtower serve\n")
    written(machine, "b.service").write_text("[Service]\n# ExecStart=muxtower serve\nExecStart=/usr/bin/true\n")
    written(machine, "c.service").write_text("[Service]\nExecStartPre=/usr/bin/muxtower serve\nExecStart=\n")
    assert [o.name for o in service.state(machine.context()).others] == ["a.service"]


@pytest.mark.parametrize("why", ["control-group", "stop-command"])
def test_a_unit_whose_stop_would_end_the_agents_is_never_replaced(tmp_path: Path, why: str) -> None:
    machine = Machine(tmp_path, "linux", ["2"])
    services = Services(machine, kill_mode="control-group" if why == "control-group" else "process")
    path = written(machine, more="ExecStop=/usr/bin/tmux -L muxtower kill-server\n" if why == "stop-command" else "")
    services.up(path.name)
    assert [o.key for o in service.options(machine.context())] == ["keep"]
    run_step(machine.context(), service.SERVICE)
    assert machine.asked == [] and machine.system.changing() == [] and path.exists()
    assert "would end your sessions" in machine.text()
    if why == "control-group":
        assert "KillMode=process" in machine.text() and "systemctl --user daemon-reload" in machine.text()


# --- both there already ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_two_that_race_at_login_are_said_and_the_other_can_go(tmp_path: Path, platform: str) -> None:
    machine, services, path, name = one(tmp_path, platform, ["2"])
    mine = own(machine)
    env = carried(machine.env).env
    if platform == "darwin":
        mine.write_bytes(plist(machine.python, env, "/tmp/daemon.log"))  # noqa: S108
    else:
        mine.write_text(unit(machine.python, env))
    services.up(LABEL if platform == "darwin" else UNIT)
    assert [o.key for o in service.options(machine.context())] == ["keep", "drop_other", "install", "remove"]
    run_step(machine.context(), service.SERVICE)
    assert "both start at login" in machine.text()
    assert mine.exists() and not path.exists() and name not in services.loaded
    assert services.running == {LABEL if platform == "darwin" else UNIT}


# --- the commands that may run --------------------------------------------------------------------------------


def test_only_a_service_that_was_found_joins_the_allowed_commands() -> None:
    path = "/Users/ada/Library/LaunchAgents/com.example.muxtower.plist"
    calls = [
        ["launchctl", "bootout", f"gui/{UID}/{OTHER}"],
        ["launchctl", "bootstrap", f"gui/{UID}", path],
        ["systemctl", "--user", "stop", "agents-daemon.service"],
    ]
    assert not any(allowed(c, USER, UID) for c in calls)
    found = {OTHER, path, "agents-daemon.service"}
    assert all(allowed(c, USER, UID, found) for c in calls)
    assert not allowed(["launchctl", "bootout", f"gui/0/{OTHER}"], USER, UID, found)
    assert not allowed(["launchctl", "bootout", f"gui/{UID}/com.example.backup"], USER, UID, found)
    assert not allowed(["systemctl", "stop", "agents-daemon.service"], USER, UID, found)
