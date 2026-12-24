"""tmux expands the folder a session starts in as a format: whatever a folder is called, a session starts in it, and its
name runs nothing. A real tmux, on a private socket in a folder of the test's own."""

import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from muxtower.infra import tmux as tmux_module
from muxtower.infra.login_tmux import LoginTmux
from muxtower.infra.tmux import TmuxCli, plain

NAMES = [
    "plain name",
    "d#(touch $MXT_MARK)",
    "d##(touch $MXT_MARK)",
    "d###(touch $MXT_MARK)",
    "C#{pid}",
    "C##{pid}",
    "n #S",
    "n ##S #S",
    "#[fg=red]x",
    "##[x",
    "###[x #(touch $MXT_MARK)",
    "#",
    "a###",
    "a#;",
    "a;",
    "a\\;",
    "#{?1,a,b}",
    "100% %H",
]


class PrivateTmux(TmuxCli):
    def _base(self, socket: str) -> list[str]:
        return [self.binary, "-S", socket, "-f", "/dev/null"]


@pytest.fixture
def scratch(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Short enough for a socket's path. A command in a folder's name would make `mark` there."""
    if not TmuxCli().installed():
        pytest.skip("tmux is not installed")
    with tempfile.TemporaryDirectory(prefix="mxt-") as folder:
        root = Path(folder).resolve()
        monkeypatch.setitem(tmux_module._ENV, "MXT_MARK", str(root / "mark"))
        monkeypatch.setitem(tmux_module._ENV, "HOME", str(root))  # where a folder tmux cannot find ends up
        yield root
        for socket in root.glob("*.sock"):
            subprocess.run(["tmux", "-S", str(socket), "kill-server"], capture_output=True)  # noqa: S603, S607


def _said(out: Path) -> str:
    deadline = time.monotonic() + 5
    while not (out.exists() and out.read_text().endswith("\n")):
        assert time.monotonic() < deadline, "the session never started"
        time.sleep(0.02)
    return out.read_text()[:-1]


def test_a_session_starts_in_its_folder_whatever_its_name(scratch: Path) -> None:
    tmux, socket = PrivateTmux(), str(scratch / "a.sock")
    for n, name in enumerate(NAMES):
        folder, out = scratch / name, scratch / f"out{n}"
        folder.mkdir()
        argv = ["/bin/sh", "-c", 'pwd -P > "$0"; exec sleep 30', str(out)]
        tmux.new_session(socket, f"s{n}", str(folder), argv, {}, 80, 24)
        assert _said(out) == str(folder), name
    time.sleep(0.3)  # a command tmux started would be done
    assert not (scratch / "mark").exists()


def test_a_login_starts_in_its_home_whatever_its_name(scratch: Path) -> None:
    for n, name in enumerate(["d#(touch $MXT_MARK)", "C#{pid}", "a;"]):
        home, out = scratch / name, scratch / f"out{n}"
        home.mkdir()
        LoginTmux().start(str(scratch / f"{n}.sock"), home, f"pwd -P > {out}; sleep 30", {}, ())
        assert _said(out) == str(home), name
    time.sleep(0.3)
    assert not (scratch / "mark").exists()


@pytest.mark.parametrize("name", NAMES)
def test_a_format_made_of_a_text_is_that_text(scratch: Path, name: str) -> None:
    tmux, socket = PrivateTmux(), str(scratch / "a.sock")
    tmux.new_session(socket, "s", str(scratch), ["sleep", "30"], {}, 80, 24)
    # As `-c` is expanded: `display-message` expands times too, so its "%" is doubled.
    shown = tmux._run(socket, "display-message", "-p", plain(name.replace("%", "%%"))).stdout
    assert shown.removesuffix("\n").replace("\\$", "$") == name  # it prints "$" as "\\$", in any text
    assert not (scratch / "mark").exists()
