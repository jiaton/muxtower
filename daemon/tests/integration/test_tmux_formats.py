"""tmux expands the folder a session starts in as a format: whatever a folder is called, a session starts in it, and its
name runs nothing. A real tmux, on a private socket in a folder of the test's own."""

import subprocess
import tempfile
import textwrap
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


@pytest.mark.parametrize("was", ["a long text stood there", "it was wider"])
def test_a_full_row_over_one_that_wrapped_is_joined_to_the_next(scratch: Path, was: str) -> None:
    """Why what stands under an agent's box is read by its rows (`sessions/limit_resume.py`): `capture-pane -J` may give
    the rule and the box as one line. Where the agent clears a row before it draws there, it does not."""
    tmux, socket = PrivateTmux(), str(scratch / "a.sock")
    wide = 80 if was == "it was wider" else 35
    first = "\r\n".join(["─" * 80, "❯ ", "─" * 80, "  foot"]) if was == "it was wider" else "x" * 70
    for n, clear in enumerate(["", "\x1b[2K"]):
        box = "\x1b[H" + "\r\n".join(clear + row + "\x1b[K" for row in ["─" * 35, "❯ ", "─" * 35, "  bar"]) + "\x1b[J"
        (scratch / f"first{n}").write_text("\x1b[H" + first)
        (scratch / f"box{n}").write_text(box)
        script = (
            'stty raw -echo; cat "$0"; echo > "$2"; while [ ! -e "$3" ]; do sleep .02; done; cat "$1"; exec sleep 30'
        )
        files = [str(scratch / f"{name}{n}") for name in ("first", "box", "out", "go")]
        pane = tmux.new_session(socket, f"s{n}", str(scratch), ["/bin/sh", "-c", script, *files], {}, wide, 12)
        _said(Path(files[2]))
        time.sleep(0.2)
        tmux.resize(pane, 35, 12)
        time.sleep(0.2)
        Path(files[3]).touch()
        deadline = time.monotonic() + 5
        while "bar" not in (tmux.capture(pane) or ""):
            assert time.monotonic() < deadline, "the box never showed"
            time.sleep(0.02)
        joined, rows = tmux.capture_sized(pane), tmux.capture_box(pane)
        both = tmux.capture_rows(pane)
        assert joined is not None and rows is not None and both is not None
        assert (both[0], both[2], both[3]) == joined
        plain_rows = tmux._run(socket, "capture-pane", "-p", "-t", pane.pane_id).stdout
        assert both[1] == plain_rows.rstrip("\n")
        assert any("─" in line and "❯" in line for line in joined[0].splitlines()) is (not clear)
        assert [line.rstrip() for line in rows[0].splitlines()][:3] == ["─" * 35, "❯", "─" * 35]


def test_a_screen_is_told_from_its_own_rows_whatever_stands_on_it(scratch: Path) -> None:
    """Full, empty, or with the very words tmux says of its size in its last rows."""
    tmux, socket = PrivateTmux(), str(scratch / "a.sock")
    sizes = "20 1 6"
    shown = {
        "its size's words": "\n".join([sizes] * 6),
        "a long line": "x" * 50 + "\nlast",
        "nothing": "",
        "blank rows, then its size's words": "\n\n\n\n" + sizes,
    }
    for n, (what, text) in enumerate(shown.items()):
        (scratch / f"text{n}").write_text(text.replace("\n", "\r\n"))
        script = 'stty raw -echo; cat "$0"; echo > "$1"; exec sleep 30'
        files = [str(scratch / f"{name}{n}") for name in ("text", "out")]
        pane = tmux.new_session(socket, f"s{n}", str(scratch), ["/bin/sh", "-c", script, *files], {}, 20, 6)
        _said(Path(files[1]))
        time.sleep(0.2)
        both = tmux.capture_rows(pane)
        assert both is not None, what
        rows = [part for line in text.split("\n") for part in textwrap.wrap(line, 20) or [""]]
        assert both == (text, "\n".join(rows), 20, True), what
    tmux.kill_pane(pane)
    assert tmux.capture_rows(pane) is None


def test_a_last_visible_row_that_wraps_is_read_whole_in_both(scratch: Path) -> None:
    """Under a scroll region the line goes on nowhere: its row is marked as wrapped, and nothing stands below it."""
    tmux, socket = PrivateTmux(), str(scratch / "a.sock")
    (scratch / "text").write_text("top\x1b[1;3r\x1b[6;1H" + "x" * 20 + "y" * 20)
    script = 'stty raw -echo; cat "$0"; echo > "$1"; exec sleep 30'
    argv = ["/bin/sh", "-c", script, str(scratch / "text"), str(scratch / "out")]
    pane = tmux.new_session(socket, "s", str(scratch), argv, {}, 20, 6)
    _said(scratch / "out")
    time.sleep(0.2)
    whole = "top\n\n\n\n\n" + "y" * 20
    assert tmux.capture_rows(pane) == (whole, whole, 20, True)
