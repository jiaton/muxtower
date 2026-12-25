"""`muxtower setup` where another service already runs muxtower (a launch agent or a user unit somebody wrote): named
with its file, kept unless the owner picks to replace it, never joined by a second one, and put back when
muxtower's own does not start. Made-up labels; every service call faked."""

import os
import plistlib
import signal
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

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
INSTALL = "[Install]\nWantedBy=default.target\n"


class Services:
    """launchd or systemd as a machine has it: which services are loaded or enabled, which one runs the daemon.
    `disable` deletes links as systemd 255 does: any of the unit's name, the unit file itself where it is one."""

    def __init__(self, machine: Machine, kill_mode: str = "process") -> None:
        self.machine, self.kill_mode = machine, kill_mode
        self.loaded: set[str] = set()
        self.running: set[str] = set()
        self.broken: set[str] = set()  # started, gone again at once
        self.hung: set[str] = set()  # started, has a process, never answers
        self.linger = "yes"
        self.recorded = machine.system.run
        machine.system.run = self.run  # type: ignore[method-assign]

    def up(self, name: str) -> None:
        self.loaded.add(name)
        if name not in self.broken and not self.running:
            self.running.add(name)
        self._answers()

    def down(self, name: str) -> None:
        self.running.discard(name)
        self._answers()

    def _answers(self) -> None:
        self.machine.daemon.up = bool(self.running - self.hung)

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
            return Ran(0, f"{self.linger}\n")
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
                folder = unit_path(self.machine.env, self.machine.home).parent
                for link in [folder / name, *folder.glob(f"*.wants/{name}")]:
                    if link.is_symlink():
                        link.unlink()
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
    path.write_text(f"[Service]\nExecStart={' '.join(SERVE)}\nKillMode=process\n{more}{INSTALL}")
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


@pytest.fixture
def sigint_interrupts() -> Iterator[None]:
    """SIGINT raises KeyboardInterrupt, as in a terminal: a script's `pytest &` starts with it ignored."""
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, before)


def ctrl_c() -> None:
    signal.raise_signal(signal.SIGINT)


def ctrl_c_while_waiting(machine: Machine) -> Callable[[float], None]:
    """A `sleep` in which Ctrl-C is pressed. The time still passes: where the signal does nothing, the wait ends."""

    def sleep(seconds: float) -> None:
        machine.sleep(seconds)
        ctrl_c()

    return sleep


@pytest.mark.usefixtures("sigint_interrupts")
@pytest.mark.parametrize("kind", ["broken", "hung"])
@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_ctrl_c_while_replacing_puts_the_other_one_back(tmp_path: Path, platform: str, kind: str) -> None:
    """Also while muxtower's own has a process that does not answer: that one would leave no daemon."""
    machine, services, path, name = one(tmp_path, platform, ["2"])
    setattr(services, kind, {LABEL, UNIT})
    before = path.read_bytes()
    with pytest.raises(KeyboardInterrupt):
        run_step(machine.context(sleep=ctrl_c_while_waiting(machine)), service.SERVICE)
    assert path.read_bytes() == before and not own(machine).exists() and services.running == {name}
    assert services.loaded == {name} and "put back" in machine.text()


@pytest.mark.usefixtures("sigint_interrupts")
@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("interrupted", [True, False], ids=["after-ctrl-c", "after-a-failure"])
def test_a_ctrl_c_while_putting_back_changes_nothing(tmp_path: Path, platform: str, interrupted: bool) -> None:
    machine, services, path, name = one(tmp_path, platform, ["2"])
    services.hung = {LABEL, UNIT}
    mine, run, before = LABEL if platform == "darwin" else UNIT, machine.system.run, signal.getsignal(signal.SIGINT)
    undoing: list[list[str]] = []

    def again(argv: list[str]) -> Ran:
        if undoing or (argv[1] == "bootout" and argv[2].endswith(mine)) or argv[2:] == ["stop", mine]:
            undoing.append(argv)
            ctrl_c()
        return run(argv)

    machine.system.run = again  # type: ignore[method-assign]
    context = machine.context(sleep=ctrl_c_while_waiting(machine)) if interrupted else machine.context()
    if interrupted:
        with pytest.raises(KeyboardInterrupt):
            run_step(context, service.SERVICE)
    else:
        assert not run_step(context, service.SERVICE).ok
    assert len(undoing) > 2 and signal.getsignal(signal.SIGINT) is before
    assert path.exists() and not own(machine).exists() and services.running == {name} and services.loaded == {name}


def test_putting_back_waits_for_muxtowers_own_job_of_the_same_label_to_end(tmp_path: Path) -> None:
    """launchd's `bootout` returns before the job has ended. Asked too early, the label is still loaded: taken for the
    other one, nothing would start it."""
    machine = Machine(tmp_path, "darwin", ["2"])
    services = Services(machine)
    path = agent(machine, label=LABEL)
    services.up(LABEL)
    before, run, up = path.read_bytes(), machine.system.run, services.up
    ends: list[float] = []

    def started(name: str) -> None:  # the other one answers, muxtower's own never does
        (services.hung.discard if path.read_bytes() == before else services.hung.add)(name)
        up(name)

    def slow(argv: list[str]) -> Ran:
        if ends and machine.ticks >= ends[0]:
            ends.clear()
            services.loaded.discard(LABEL)
            services.down(LABEL)
        if argv[1] == "bootout":
            ends[:] = [machine.ticks + 5]
            return Ran(0)
        if argv[1] == "bootstrap" and LABEL in services.loaded:
            return Ran(5, "", "Bootstrap failed: 5: Input/output error")
        return run(argv)

    services.up = started  # type: ignore[method-assign]
    machine.system.run = slow  # type: ignore[method-assign]
    outcome = run_step(machine.context(), service.SERVICE)
    assert not outcome.ok and "put back" in machine.text() and "Could not" not in machine.text()
    assert path.read_bytes() == before and services.running == {LABEL} and machine.daemon.up


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_the_other_one_is_put_back_though_muxtowers_own_file_stays(
    tmp_path: Path, platform: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine, services, path, name = one(tmp_path, platform, ["2"])
    services.hung = {LABEL, UNIT}
    before, mine, unlink = path.read_bytes(), own(machine), Path.unlink

    def refused(self: Path, missing_ok: bool = False) -> None:
        if self == mine:
            raise PermissionError(13, "Permission denied")
        unlink(self, missing_ok)

    monkeypatch.setattr(Path, "unlink", refused)
    outcome = run_step(machine.context(), service.SERVICE)
    assert not outcome.ok and outcome.changed and path.read_bytes() == before
    assert services.running == {name} and services.loaded == {name} and machine.daemon.up
    assert [n for n in outcome.notes if "Could not" in n] == [n for n in outcome.notes if f"remove {mine}:" in n] != []


def test_ctrl_c_once_muxtowers_own_answers_keeps_it_and_says_where_the_other_went(tmp_path: Path) -> None:
    machine, services, path, name = one(tmp_path, "linux", [])
    services.linger = "no"
    answers = iter(["2"])

    def ask(_: str) -> str:
        for answer in answers:
            return answer
        raise KeyboardInterrupt  # at the linger question, muxtower's own up already

    with pytest.raises(KeyboardInterrupt):
        run_step(machine.context(ask=ask), service.SERVICE)
    assert own(machine).exists() and services.running == {UNIT} and not path.exists()
    assert "in place and runs" in machine.text() and f"{path.name}.off" in machine.text()


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_ctrl_c_right_after_the_move_puts_the_file_back(
    tmp_path: Path, platform: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine, services, path, name = one(tmp_path, platform, ["2"])
    before, rename, moves = path.read_bytes(), os.rename, []

    def moved(a: Any, b: Any) -> None:
        rename(a, b)
        moves.append(b)
        if len(moves) == 1:
            raise KeyboardInterrupt

    monkeypatch.setattr("muxtower.cli.setup.replace.os.rename", moved)
    with pytest.raises(KeyboardInterrupt):
        run_step(machine.context(), service.SERVICE)
    assert path.read_bytes() == before and services.running == {name} and "Could not" not in machine.text()


def _linked(machine: Machine) -> Path:
    real = machine.home / "dotfiles" / "agents-daemon.service"
    path = written(machine)
    real.parent.mkdir()
    path.rename(real)
    path.symlink_to(real)
    return path


def _wanted_by_hand(machine: Machine) -> Path:
    path = written(machine)
    path.write_text(path.read_text().replace(INSTALL, ""))
    wants = path.parent / "default.target.wants"
    wants.mkdir()
    (wants / path.name).symlink_to(path)
    return path


@pytest.mark.parametrize("both", [False, True], ids=["alone", "beside-muxtowers-own"])
@pytest.mark.parametrize("make", [_linked, _wanted_by_hand])
def test_a_unit_disable_would_lose_is_never_replaced(
    tmp_path: Path, make: Callable[[Machine], Path], both: bool
) -> None:
    machine = Machine(tmp_path, "linux", ["2"])
    services = Services(machine)
    path = make(machine)
    services.up(path.name)
    links = sorted(p for p in path.parent.rglob("*") if p.is_symlink())
    if both:
        own(machine).write_text(unit(machine.python, carried(machine.env).env))
    assert not {"replace", "drop_other"} & {o.key for o in service.options(machine.context())}
    for key in ("replace", "drop_other"):
        assert not service.apply(machine.context(), Option(key, key)).ok
    kept = service.apply(machine.context(), Option("keep", "Keep it"))
    assert any("To replace it:" in note for note in kept.notes)
    assert machine.system.changing() == [] and services.running == {path.name}
    assert sorted(p for p in path.parent.rglob("*") if p.is_symlink()) == links and path.exists()


def test_what_to_do_by_hand_never_stops_a_unit_that_would_end_the_agents(tmp_path: Path) -> None:
    machine = Machine(tmp_path, "linux")
    services = Services(machine, kill_mode="control-group")
    services.up(_linked(machine).name)
    (note,) = (n for n in service.apply(machine.context(), Option("keep", "")).notes if "To replace it" in n)
    assert "KillMode=process" in note and "disable" not in note


# --- another daemon -------------------------------------------------------------------------------------------


def serving_with(machine: Machine, env: dict[str, str]) -> Path:
    if machine.platform == "darwin":
        path = agent(machine)
        path.write_bytes(plistlib.dumps(plistlib.loads(path.read_bytes()) | {"EnvironmentVariables": env}))
        return path
    path = written(machine)
    path.write_text(path.read_text() + "".join(f'[Service]\nEnvironment="{k}={v}" A=b\n' for k, v in env.items()))
    return path


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_one_on_a_port_of_its_own_is_no_matter(tmp_path: Path, platform: str) -> None:
    machine = Machine(tmp_path, platform)
    Services(machine)
    config = tmp_path / "second.toml"
    config.write_text("port = 9000\n")
    for env in ({"MUXTOWER_PORT": "9000"}, {"MUXTOWER_CONFIG": str(config)}):
        serving_with(machine, env)
        assert [o.key for o in service.options(machine.context())] == ["later", "install"]
    serving_with(machine, {"MUXTOWER_PORT": "8731"})
    assert [o.key for o in service.options(machine.context())] == ["keep", "replace"]


@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("name", ["MUXTOWER_CONFIG", "MUXTOWER_STATE_DIR"])
def test_another_muxtower_on_the_same_port_is_named_and_kept(tmp_path: Path, platform: str, name: str) -> None:
    machine = Machine(tmp_path, platform)
    Services(machine)
    serving_with(machine, {name: str(tmp_path / "second")})
    assert [o.key for o in service.options(machine.context())] == ["keep"]
    assert name in " ".join(service.apply(machine.context(), Option("keep", "")).notes)
    serving_with(machine, {"MUXTOWER_CONFIG": str(machine.config), "MUXTOWER_STATE_DIR": str(machine.state)})
    assert [o.key for o in service.options(machine.context())] == ["keep", "replace"]


def test_variables_on_the_command_line_count_too(tmp_path: Path) -> None:
    machine = Machine(tmp_path, "darwin")
    Services(machine)
    agent(machine, ["/bin/zsh", "-lc", "MUXTOWER_PORT=9000 exec muxtower serve"])
    assert [o.key for o in service.options(machine.context())] == ["later", "install"]


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_replace_says_what_is_not_carried_over(tmp_path: Path, platform: str) -> None:
    machine, *_ = one(tmp_path, platform, [])
    detail = service.options(machine.context())[1].detail
    assert "own options and variables aren't carried over" in detail
    assert ("Files & Folders" in detail) is (platform == "darwin")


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
