"""muxtower helper for macOS (`mac_helper/`, built by scripts/mac-helper): the program, its texts and its package. Built
here by this machine's compiler, with a stand-in for tmux and, in a folder of its own, a real one. What only macOS has
(the app's signature, whose doings count as whose) is tried where the app is built."""

import hashlib
import importlib.util
import os
import plistlib
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from muxtower.mac_helper import bundle
from muxtower.mac_helper.bundle import APP, MEMBERS, Manifest, Pin, Unsafe

DAEMON = Path(__file__).resolve().parents[1]
SOURCE = DAEMON / "src/muxtower/mac_helper"
FIXTURES = DAEMON / "tests/fixtures/mac_helper"
SCRIPTS = DAEMON.parent / "scripts/mac-helper"
WORKFLOW = DAEMON.parent / ".github/workflows/mac-helper.yml"

# macOS asks again about a program that is another one, to the byte: these files change only on purpose.
FROZEN = {
    "helper.c": "45e8834642dd321f1683c51b1d1d45e4f87e4795c0a644f3913ede9daf270a47",
    "Info.plist": "799489aceb810f03c99ff2c0c1af2fb76d843c46e15f99560b944c35f00d13cb",
}
ARCHIVE = ""  # the sha256 of the built zip, once it is here


def script(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"mac_helper_{name}", SCRIPTS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Where a system keeps its programs. What a user puts in a folder of their own is never run here: under a program's name
# there can be a script that starts something else, in the tmux this test itself may run in.
SYSTEM = "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"


@pytest.fixture(autouse=True)
def only_the_systems_programs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", SYSTEM)
    for name in ("TMUX", "TMUX_PANE"):
        monkeypatch.delenv(name, raising=False)


def compiler(folders: str = SYSTEM) -> str:
    """gcc or clang, by its own name (never `cc`) and full path, and only if it says itself that it is one."""
    said = []
    for name, sign in (("gcc", r"Free Software Foundation|clang version"), ("clang", r"clang version")):
        if found := shutil.which(name, path=folders):
            asked = subprocess.run(  # noqa: S603
                [found, "--version"], env={"PATH": folders}, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                timeout=10, check=False,
            )  # fmt: skip
            if asked.returncode == 0 and re.search(sign, asked.stdout):
                return found
            said.append(found)
    pytest.fail(
        f"no C compiler here, so nothing is compiled: {', '.join(said) or 'gcc and clang'} is none", pytrace=False
    )


@pytest.fixture(scope="module", name="built")
def compiled(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cc = compiler()
    folder = tmp_path_factory.mktemp("helper")
    early = [FIXTURES / "early.c", "-Dposix_spawn=spawn_amid_a_signal"]
    for name, sources in (
        ("helper", [SOURCE / "helper.c"]),
        ("child", [FIXTURES / "child.c"]),
        ("early", [SOURCE / "helper.c", *early]),
    ):
        command = [cc, "-std=c11", "-Wall", "-Wextra", "-Werror", *sources, "-o", folder / name]
        subprocess.run(command, env={"PATH": SYSTEM}, check=True, timeout=20)  # noqa: S603
    return folder


def _code(built: Path, *args: str, **env: str) -> int:
    done = subprocess.run(  # noqa: S603
        [built / "helper", *args], env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=5, check=False
    )
    assert not done.stdout and not done.stderr
    return done.returncode


@contextmanager
def _running(command: list[Any], **env: str) -> Iterator["subprocess.Popen[bytes]"]:
    with subprocess.Popen(  # noqa: S603
        command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True, bufsize=0
    ) as helper:
        try:
            yield helper
        finally:
            if helper.poll() is None:
                os.killpg(helper.pid, signal.SIGKILL)


def _read(helper: "subprocess.Popen[bytes]", line: bool = False) -> bytes:
    assert helper.stdout and select.select([helper.stdout], [], [], 5)[0]
    return helper.stdout.readline() if line else helper.stdout.read(1) or b""


IGNORED = "import os, signal, sys; [signal.signal(s, signal.SIG_IGN) for s in (1, 2, 15, signal.SIGCHLD)]; "


@pytest.mark.parametrize("before", ["", IGNORED], ids=["as usual", "signals ignored by who starts it"])
def test_it_stays_the_parent_passes_signals_on_and_ends_with_its_code(built: Path, before: str) -> None:
    run = "import os, sys; " + before + "os.execv(sys.argv[1], sys.argv[1:])"
    tmux = str(built / "child")
    with _running([sys.executable, "-I", "-c", run, built / "helper", tmux, "build_box-1"]) as helper:
        assert _read(helper, line=True).decode() == f"{helper.pid} {tmux} -D -L build_box-1\n"
        for sig, letter in ((signal.SIGTERM, b"T"), (signal.SIGINT, b"I"), (signal.SIGHUP, b"H")):
            helper.send_signal(sig)
            assert _read(helper) == letter and helper.poll() is None
        assert helper.stdin
        helper.stdin.write(b"x")
        assert helper.wait(timeout=5) == 17


def test_it_ends_with_what_it_started(built: Path) -> None:
    tmux = str(built / "child")
    for _ in range(20):  # one that ends at once is not missed
        assert _code(built, tmux, "box", FAST_EXIT="1") == 13
    with _running([built / "helper", tmux, "box"], NO_HANDLER="1") as helper:
        assert _read(helper, line=True) == b"here\n"  # before that the signal is the helper's alone
        helper.send_signal(signal.SIGTERM)
        assert helper.wait(timeout=5) == 128 + signal.SIGTERM
    with _running([built / "early", tmux, "box"], NO_HANDLER="1") as helper:  # asked to end while it starts it
        assert helper.wait(timeout=5) == 128 + signal.SIGTERM
    assert _code(built, str(built / "missing"), "box") == 1


def test_it_takes_a_path_and_a_name_and_nothing_else(built: Path) -> None:
    tmux = str(built / "child")
    for args in ([], [tmux], [tmux, "box", "more"], ["tmux", "box"], ["./tmux", "box"], ["", "box"]):
        assert _code(built, *args, FAST_EXIT="1") == 2
    for name in ("", "a/b", ".", "..", "a;b", "a b", "a\nb", "é", "x" * 49):
        assert _code(built, tmux, name, FAST_EXIT="1") == 2
    for name in ("x", "x" * 48, "muxtower-helper", "A_9-"):
        assert _code(built, tmux, name, FAST_EXIT="1") == 13


def test_what_macos_shows_of_it() -> None:
    info = plistlib.loads((SOURCE / "Info.plist").read_bytes())
    assert info["CFBundleIdentifier"] == "dev.muxtower.helper"
    assert info["CFBundleExecutable"] == info["CFBundleDisplayName"] == info["CFBundleName"] == "muxtower helper"
    assert info["CFBundleVersion"] == info["CFBundleShortVersionString"] == "1"
    assert info["LSUIElement"] and info["LSBackgroundOnly"] and info["LSMinimumSystemVersion"] == "11.0"
    folders = "DocumentsFolder DesktopFolder DownloadsFolder FileProviderDomain".split()
    others = (
        "RemovableVolumes NetworkVolumes LocalNetwork AppleEvents Microphone Camera Contacts Calendars "
        "CalendarsFullAccess CalendarsWriteOnlyAccess Reminders RemindersFullAccess PhotoLibrary PhotoLibraryAdd "
        "AppData BluetoothAlways SpeechRecognition AudioCapture Location SystemAdministration"
    ).split()
    assert {key: value for key, value in info.items() if key.startswith("NS")} == {
        **{
            f"NS{n}UsageDescription": "Agents you start in muxtower need this to work on your projects here."
            for n in folders
        },
        **{f"NS{n}UsageDescription": "Programs you run in muxtower's sessions want to use this." for n in others},
    }


def test_its_files_are_as_they_were_frozen() -> None:
    assert {name: hashlib.sha256((SOURCE / name).read_bytes()).hexdigest() for name in FROZEN} == FROZEN


def test_the_app_is_here_with_its_digests_or_neither_is() -> None:
    file = SOURCE / bundle.ARCHIVE
    assert file.exists() == (bundle.HELPER is not None) == bool(ARCHIVE)
    if bundle.HELPER is not None:
        assert hashlib.sha256(file.read_bytes()).hexdigest() == bundle.HELPER.archive.sha256 == ARCHIVE
        info, _, _ = bundle.HELPER.verify(file.read_bytes())
        assert info == (SOURCE / "Info.plist").read_bytes()


def test_only_what_says_it_is_a_compiler_compiles(tmp_path: Path) -> None:
    def script(name: str, does: str) -> None:
        (tmp_path / name).write_text(f'#!/bin/sh\necho "{name} $*" >> {tmp_path}/called\n{does}\n')
        (tmp_path / name).chmod(0o755)

    script("cc", "echo 'clang version 1'")
    with pytest.raises(pytest.fail.Exception, match="gcc and clang is none"):
        compiler(str(tmp_path))
    assert not (tmp_path / "called").exists()
    script("gcc", "echo started something else")
    script("clang", "echo 'clang version 1'; exit 1")
    with pytest.raises(pytest.fail.Exception, match="nothing is compiled: .*/gcc, .*/clang is none"):
        compiler(str(tmp_path))
    assert (tmp_path / "called").read_text() == "gcc --version\nclang --version\n"  # asked that, and nothing else
    script("clang", "echo 'made-up clang version 1'")
    assert compiler(str(tmp_path)) == str(tmp_path / "clang")


def test_what_is_started_here_knows_of_no_tmux_and_no_folder_of_a_user() -> None:
    out = subprocess.run(["env"], capture_output=True, text=True, check=True).stdout  # noqa: S603, S607
    assert "TMUX" not in out and f"PATH={SYSTEM}\n" in out and str(Path.home()) not in SYSTEM


# --- its package ---------------------------------------------------------------------------------------------


def _app(folder: Path, program: bytes = b"made-up program", at: int = 1000) -> Path:
    for name, data in zip(
        (n for n, _ in MEMBERS), ((SOURCE / "Info.plist").read_bytes(), program, b"seal"), strict=True
    ):
        file = folder / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        os.utime(file, (at, at))
    return folder / APP / "Contents"


def _package(folder: Path) -> int:
    command = [sys.executable, "-I", SCRIPTS / "package.py", folder]
    return subprocess.run(command, capture_output=True, timeout=10, check=False).returncode  # noqa: S603


@pytest.mark.parametrize("bad", ["missing", "extra", "symlink", "directory link", "hardlink"])
def test_another_file_or_a_link_in_the_app_makes_no_package(tmp_path: Path, bad: str) -> None:
    contents = _app(tmp_path)
    file = contents / "Info.plist"
    if bad == "missing":
        file.unlink()
    elif bad == "extra":
        (contents / "extra").touch()
    elif bad == "hardlink":
        (tmp_path / "linked").hardlink_to(file)
    else:
        target = contents / "MacOS" if bad == "directory link" else file
        target.symlink_to(target.rename(tmp_path / "outside"))
    assert _package(tmp_path) != 0
    assert not (tmp_path / "helper.zip").exists() and not (tmp_path / "SHA256SUMS").exists()


def test_the_same_app_makes_the_same_package_and_the_daemon_takes_it(tmp_path: Path) -> None:
    for at, name in enumerate(("a", "b")):
        _app(tmp_path / name, at=1000 + at)
        assert _package(tmp_path / name) == 0
    for name in (bundle.ARCHIVE, "SHA256SUMS"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
    data = (tmp_path / "a" / bundle.ARCHIVE).read_bytes()
    info, program, seal = (SOURCE / "Info.plist").read_bytes(), b"made-up program", b"seal"
    manifest = Manifest(Pin.of(data), (Pin.of(info), Pin.of(program), Pin.of(seal)))
    assert manifest.verify(data) == (info, program, seal)
    sums = (tmp_path / "a/SHA256SUMS").read_text()
    assert (
        f"{manifest.archive.sha256}  {bundle.ARCHIVE}\n" in sums
        and f"{Pin.of(program).sha256}  {MEMBERS[1][0]}\n" in sums
    )
    for other in (data + b"x", data[:-1], data.replace(b"made-up", b"made_up"), b""):
        with pytest.raises(Unsafe):
            manifest.verify(other)
    for pins in (
        (Pin.of(info), Pin.of(b"MADE-up program"), Pin.of(seal)),
        (Pin.of(program), Pin.of(info), Pin.of(seal)),
    ):
        with pytest.raises(Unsafe):
            Manifest(Pin.of(data), pins).verify(data)


def test_the_same_files_by_another_name_or_mode_are_refused(tmp_path: Path) -> None:
    """Also where the digest of the zip is the one that is pinned."""
    parts = (b"info", b"program", b"seal")
    pins = (Pin.of(parts[0]), Pin.of(parts[1]), Pin.of(parts[2]))

    def taken(name: str = MEMBERS[1][0], mode: int = 0o755) -> bool:
        file = tmp_path / "made-up.zip"
        with zipfile.ZipFile(file, "w") as z:
            for (usual, right), data in zip(MEMBERS, parts, strict=True):
                program = usual == MEMBERS[1][0]
                entry = zipfile.ZipInfo(name if program else usual)
                entry.create_system, entry.external_attr = 3, (0o100000 | (mode if program else right)) << 16
                z.writestr(entry, data)
        data = file.read_bytes()
        try:
            return Manifest(Pin.of(data), pins).verify(data) == parts
        except Unsafe:
            return False

    assert taken()
    assert not taken(name="../muxtower helper") and not taken(name=f"{MEMBERS[1][0]}2")
    assert not taken(mode=0o777) and not taken(mode=0o4755)


# --- started, with a real tmux -------------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "darwin", reason="there the workflow runs it, without the stand-ins")
def test_what_is_tried_where_it_is_built(built: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """All of scripts/mac-helper/prove.py but macOS's own answers: its starter and whose doings count as whose are
    stood in for. Its tmux servers have a folder, a home and sockets of their own."""
    tmux = shutil.which("tmux", path=SYSTEM)
    if not tmux:
        pytest.skip("no tmux")
    prove = script("prove")
    folder = Path(tempfile.mkdtemp(prefix="mxh.", dir="/tmp")).resolve()  # noqa: S108 - a socket's path is short
    (folder / "build").mkdir()
    _app(folder / "build", (built / "helper").read_bytes())
    assert _package(folder / "build") == 0

    def responsible(pid: int) -> int:
        """The nearest helper above it, or itself."""
        running, at = prove.processes(), pid
        while at in running:
            if running[at][1].startswith(str(folder / APP)):
                return int(at)
            at = running[at][0]
        return pid

    proof = prove.Proof(
        folder, folder / "build/helper.zip", tmux, sys.executable, FIXTURES / "start_here.py", responsible
    )
    try:
        assert proof.all() == 0, capsys.readouterr().out
    finally:
        shutil.rmtree(folder)


def test_without_macos_the_starter_starts_nothing(built: Path) -> None:
    if sys.platform == "darwin":
        pytest.skip("there it starts")
    command = [sys.executable, "-I", "-S", SCRIPTS / "start.py", built / "helper", built / "child", "box"]
    done = subprocess.run(command, capture_output=True, timeout=10, check=False)  # noqa: S603
    assert (done.returncode, done.stdout, done.stderr) == (3, b"", b"")


def test_the_starter_says_when_it_started_one_but_cannot_say_which() -> None:
    made_up = """import runpy, sys
main = runpy.run_path(sys.argv[1])["main"]
def start(args, lib):
    if args == ["refused"]:
        raise PermissionError("made up")
    return 4242
main.__globals__["start"] = start
sys.exit(main(sys.argv[2:], object()))"""

    def answer(out: int, arg: str = "helper") -> tuple[int, bytes]:
        command = [sys.executable, "-I", "-S", "-c", made_up, SCRIPTS / "start.py", arg]
        done = subprocess.run(command, stdout=out, stderr=subprocess.DEVNULL, timeout=10, check=False)  # noqa: S603
        return done.returncode, done.stdout

    assert answer(subprocess.PIPE) == (0, b"4242\n")
    assert answer(subprocess.PIPE, "refused") == (1, b"")
    reader, writer = os.pipe()
    os.close(reader)
    assert answer(writer)[0] == 4  # nobody reads it
    os.close(writer)


# --- the workflow --------------------------------------------------------------------------------------------


def test_the_workflow_is_started_by_hand_and_can_only_read() -> None:
    text = WORKFLOW.read_text()
    assert re.search(r"^on:\n  workflow_dispatch:\n\n", text, re.M)
    assert re.findall(r"^ *permissions:\n((?: +\S+: \S+\n)+)", text, re.M) == ["  contents: read\n"]
    for word in ("secrets", "id-token", "attest", "GITHUB_TOKEN", "write"):
        assert word not in text
    assert "name: mac-helper-test-build" in text and re.findall(r"retention-days: (\d+)", text) == ["1"]
    uses = re.findall(r"uses: (\S+)", text)
    assert uses and all(re.fullmatch(r"actions/[a-z-]+@[0-9a-f]{40}", u) for u in uses)
    assert text.count("persist-credentials: false") == text.count("actions/checkout@")
