"""Enter, pressed by tmux only while the pane is as a look at it found it (`press_enter_at`). A real tmux, on a private
socket in a folder of the test's own."""

import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from muxtower.infra.tmux import TmuxError
from muxtower.terminal.ports import PaneRef
from tests.integration.test_tmux_formats import PrivateTmux
from tests.integration.test_tmux_formats import scratch as scratch  # noqa: PLC0414 - a fixture


class Pane:
    """A program that shows a line with the cursor behind it, and keeps what it is given."""

    def __init__(self, root: Path) -> None:
        self.tmux, self.socket, self.got = PrivateTmux(), str(root / "a.sock"), root / "got"
        script = 'stty raw -echo; printf "> a made-up line"; exec cat > "$0"'
        self.ref: PaneRef = self.tmux.new_session(
            self.socket, "s", str(root), ["/bin/sh", "-c", script, str(self.got)], {}, 80, 24
        )
        self.until(lambda: "made-up line" in (self.tmux.capture(self.ref) or "") and self.got.exists())
        self.tty = self.run("display-message", "-p", "-t", self.ref.pane_id, "#{pane_tty}")

    def run(self, *args: str) -> str:
        return subprocess.run(  # noqa: S603
            ["tmux", "-S", self.socket, *args],  # noqa: S607
            capture_output=True, text=True, check=True,
        ).stdout.strip()  # fmt: skip

    def until(self, what: Callable[[], bool]) -> None:
        deadline = time.monotonic() + 5
        while not what():
            assert time.monotonic() < deadline, "never came"
            time.sleep(0.02)

    def draws(self, text: str) -> None:
        with open(self.tty, "w") as out:
            out.write(text)

    def place(self) -> str | None:
        captured = self.tmux.capture_box_sized(self.ref)
        return captured[3] if captured is not None else None


@pytest.fixture
def pane(scratch: Path) -> Pane:  # noqa: F811
    return Pane(scratch)


def test_unchanged_it_is_pressed_and_comes_once(pane: Pane) -> None:
    place = pane.place()
    assert place == "16 0 1 80 24 0"
    pane.draws("\x1b[H> a made-up line")  # drawn again the same
    time.sleep(0.2)
    assert pane.tmux.press_enter_at(pane.ref, place) is True
    pane.until(lambda: pane.got.read_bytes() != b"")
    time.sleep(0.2)
    assert pane.got.read_bytes() == b"\r"


CHANGES: dict[str, Callable[[Pane], object]] = {
    "one more letter": lambda p: p.draws("x"),
    "the cursor hidden": lambda p: p.draws("\x1b[?25l"),
    "the other screen": lambda p: p.draws("\x1b[?1049h\x1b[1;17H"),
    "scrolled back": lambda p: p.run("copy-mode", "-t", p.ref.pane_id),
    "another size": lambda p: p.tmux.resize(p.ref, 80, 20),
}


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_changed_it_is_not_pressed(pane: Pane, change: Callable[[Pane], object]) -> None:
    place = pane.place()
    assert place is not None
    change(pane)
    time.sleep(0.3)
    assert pane.tmux.press_enter_at(pane.ref, place) is False
    time.sleep(0.2)
    assert pane.got.read_bytes() == b""


def test_scrolled_back_at_the_look_already_it_is_not_pressed(pane: Pane) -> None:
    pane.run("copy-mode", "-t", pane.ref.pane_id)
    place = pane.place()
    assert place is not None and pane.tmux.press_enter_at(pane.ref, place) is False


def test_its_pane_gone_it_is_not_pressed_nor_in_another_just_like_it(pane: Pane, scratch: Path) -> None:  # noqa: F811
    place, other = pane.place(), scratch / "other"
    assert place is not None
    script = f'stty raw -echo; printf "> a made-up line"; exec cat > {other}'
    beside = pane.run("new-session", "-d", "-P", "-F", "#{pane_id}", "-s", "other", "-x", "80", "-y", "24", script)
    pane.until(lambda: other.exists() and pane.tmux.press_enter_at(PaneRef(pane.socket, beside), place))
    pane.until(lambda: other.read_bytes() == b"\r")
    pane.run("kill-pane", "-t", pane.ref.pane_id)
    assert pane.tmux.press_enter_at(pane.ref, place) is False
    time.sleep(0.2)
    assert other.read_bytes() == b"\r"


def test_its_tmux_gone_it_is_not_known(pane: Pane) -> None:
    place = pane.place()
    assert place is not None
    pane.run("kill-server")
    with pytest.raises(TmuxError):
        pane.tmux.press_enter_at(pane.ref, place)


@pytest.mark.parametrize(
    "place", ["", "1 2 3", "1 2 1 80 24 0}", "1 2 1 80 24 #(touch x)", "1  2 1 80 24 0", "1 2 1 80 24 0\n"]
)
def test_only_numbers_go_into_the_question(place: str) -> None:
    with pytest.raises(ValueError, match="no place"):
        PrivateTmux().press_enter_at(PaneRef("none", "%0"), place)
