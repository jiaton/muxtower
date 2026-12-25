"""A choice of a list without numbers (a rule's `choice_label`) is confirmed only once the cursor is seen on it: an
arrow stops at a choice the rule does not name too. Nothing is pressed after a stop, by muxtower itself either."""

import asyncio
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.approval import auto as auto_approve
from muxtower.approval.auto import AutoApprover
from muxtower.errors import Conflict
from muxtower.sessions.models import UpdateSession
from muxtower.teamtrust import service as team_trust
from muxtower.teamtrust.decide import Decision
from muxtower.terminal.ports import PaneRef
from tests import screens
from tests.codex_captures import EDIT_100X45
from tests.fakes import FakePane, FakeTmux
from tests.screen_proof import redrawn

QUOTA = screens.AGY_QUOTA_DIALOG
LABELS = ["Upgrade your plan", "Switch model", "Not now"]
ACME = """name = "acme"
binary = "acme"
auto_approve_states = ["needs_permission"]
[menu]
cursor = ">"
[approve]
default = ["^Yes"]
[[rules]]
name = "ask"
state = "needs_permission"
pattern = '(?m)^Run this[?]\\n[^\\n]*\\n\\n(?P<choices>[> ] \\S[^\\n]*(?:\\n[> ] \\S[^\\n]*)*)\\Z'
choice_label = '[> ] (?:No thanks|Yes please)'
detail = ['(?m)^Run this[?]\\n +([^\\n]*)$']
"""
ASK = "Run this?\n  made-up --go\n\n> No thanks\n  Stop here\n  Yes please\n  Go on with it"


class Listed:
    """A dialog in a pane whose cursor goes over `choices`, as its agent's would, and is drawn some looks later."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, text: str, choices: list[str], width: int, command: str) -> None:
        self.app, self.tmux, self.text, self.choices = app, tmux, text, choices
        self.at, self.late = 0, 0
        self.moved: Callable[[], None] = lambda: None  # called once, when the arrows are in
        self.looks: list[int] = []  # by look: how many keys were sent before it
        self.pane: FakePane = tmux.add_pane("default", "work", command)
        self.pane.width = width
        self.draw()
        app.state.monitor.tick()
        [record] = app.state.sessions.repo.list()
        self.sid = record.id
        self._send, self._capture, self._waits = tmux.send_key, tmux.capture_sized, 0
        tmux.send_key, tmux.capture_sized = self.key, self.capture  # type: ignore[method-assign]
        self.now = 0.0
        app.state.approvals.clock, app.state.approvals.sleep = lambda: self.now, self.sleep

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def draw(self) -> None:
        text = self.text.replace("> " + self.choices[0] + "\n", "  " + self.choices[0] + "\n", 1)
        text = text.replace(f"\n  {self.choices[self.at]}\n", f"\n> {self.choices[self.at]}\n", 1)
        self.pane.screen = redrawn(text + "\n", self.pane.width or 80).rstrip("\n")

    def key(self, pane: PaneRef, key: str) -> None:
        self._send(pane, key)
        self.at = min(max(self.at + {"Down": 1, "Up": -1}.get(key, 0), 0), len(self.choices) - 1)
        self._waits = self.late

    def capture(self, pane: PaneRef) -> tuple[str, int | None, bool | None] | None:
        self.looks.append(len(self.pane.sent))
        if self.pane.sent:
            if self._waits:
                self._waits -= 1
            else:
                self.draw()
            moved, self.moved = self.moved, lambda: None
            moved()
        return self._capture(pane)

    @property
    def keys(self) -> list[str]:
        return [key for _, key in self.pane.sent]

    def pick(self, option: str) -> None:
        self.app.state.approvals.approve(self.sid, option)


def quota(app: FastAPI, tmux: FakeTmux, width: int, text: str = QUOTA, choices: list[str] = LABELS) -> Listed:
    return Listed(app, tmux, text, choices, width, "agy")


def filling(width: int) -> str:
    """A choice of one word that fills its line: with its description, it reads as a wrapped one of the choice above."""
    return ("Buy-" + "more-credits-" * 9)[: width - 2]


@pytest.mark.parametrize("width", [25, 28, 31])
@pytest.mark.parametrize(("before", "option", "sent"), [
    ("Switch model", "2", ["Down"]), ("Switch model", "3", ["Down", "Down"]), ("Not now", "3", ["Down", "Down"]),
])  # fmt: skip
def test_no_enter_where_an_arrow_stopped_at_a_choice_not_known(
    app: FastAPI, tmux: FakeTmux, width: int, before: str, option: str, sent: list[str]
) -> None:
    new = filling(width)
    text = QUOTA.replace(f"  {before}\n", f"  {new}\n  Pay as you go\n  {before}\n")
    choices = [*LABELS]
    choices.insert(LABELS.index(before), new)
    listed = quota(app, tmux, width, text, choices)
    with pytest.raises(Conflict, match="nothing was confirmed"):
        listed.pick(option)
    assert listed.keys == sent
    assert 3 < listed.now < 6  # looked for as long as it may still be drawn


def test_after_a_stop_on_a_known_choice_a_second_tap_goes_right(app: FastAPI, tmux: FakeTmux) -> None:
    new = filling(28)
    text = QUOTA.replace("  Switch model\n", f"  {new}\n  Pay as you go\n  Switch model\n")
    listed = quota(app, tmux, 28, text, [LABELS[0], new, *LABELS[1:]])
    with pytest.raises(Conflict):
        listed.pick("3")
    app.state.monitor.tick()
    pending = app.state.directory.get(listed.sid).pending
    assert [o.label.split(" · ")[0] for o in pending.options] == LABELS
    listed.pick("3")
    assert listed.keys == ["Down", "Down", "Down", "Enter"] and listed.choices[listed.at] == "Not now"


@pytest.mark.parametrize("width", [35, 45, 80, 120])
@pytest.mark.parametrize("start", [0, 1, 2])
@pytest.mark.parametrize("to", [0, 1, 2])
def test_enter_goes_last_once_the_cursor_is_seen_there(
    app: FastAPI, tmux: FakeTmux, width: int, start: int, to: int
) -> None:
    listed = quota(app, tmux, width)
    listed.at = start
    listed.draw()
    listed.pick(str(to + 1))
    arrows = ["Down" if to > start else "Up"] * abs(to - start)
    assert listed.keys == [*arrows, "Enter"]
    assert listed.looks == ([0, len(arrows)] if arrows else [0])  # there already: the look just made is the one


@pytest.mark.parametrize(("late", "goes"), [(2, True), (10, True), (99, False)])
def test_a_slow_redraw_is_waited_for_a_few_seconds(app: FastAPI, tmux: FakeTmux, late: int, goes: bool) -> None:
    listed = quota(app, tmux, 80)
    listed.late = late
    if goes:
        listed.pick("3")
    else:
        with pytest.raises(Conflict, match="nothing was confirmed"):
            listed.pick("3")
    assert listed.keys == ["Down", "Down"] + ["Enter"] * goes and listed.now < 5


@pytest.mark.parametrize(("width", "goes"), [(100, True), (60, True), (12, False)])
def test_a_pane_resized_meanwhile_is_read_as_it_is_now(app: FastAPI, tmux: FakeTmux, width: int, goes: bool) -> None:
    listed = quota(app, tmux, 80)

    def resized() -> None:
        listed.pane.width = width
        listed.draw()

    listed.moved = resized
    if goes:
        listed.pick("2")
    else:
        with pytest.raises(Conflict):
            listed.pick("2")
    assert listed.keys == ["Down"] + ["Enter"] * goes


def test_no_enter_into_what_shows_in_its_place(app: FastAPI, tmux: FakeTmux) -> None:
    listed = quota(app, tmux, 80)
    for screen in (screens.AGY_QUOTA_CLOSED, screens.AGY_COMMAND, screens.AGY_BUSY):
        listed.pane.sent.clear()
        listed.text, listed.at = QUOTA, 0
        listed.draw()
        listed.moved = lambda shown=screen: setattr(listed, "text", shown) or listed.draw()  # type: ignore[misc]
        with pytest.raises(Conflict):
            listed.pick("2")
        assert listed.keys == ["Down"], screen


@pytest.mark.parametrize("why", ["gone", "guarded"])
def test_a_pane_not_to_type_in_any_more_stops_it_at_once(
    app: FastAPI, tmux: FakeTmux, why: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    listed = quota(app, tmux, 80)
    listed.moved = lambda: _lost(listed, why, monkeypatch)
    with pytest.raises(Conflict):
        listed.pick("2")
    assert listed.keys == ["Down"] and listed.now < 1


def _lost(listed: Listed, why: str, monkeypatch: pytest.MonkeyPatch) -> None:
    if why == "gone":
        monkeypatch.setattr(listed, "_capture", lambda pane: None)
    elif why == "guarded":
        monkeypatch.setattr(listed.app.state.approvals, "guarded", lambda record: True)
    else:
        listed.at = 0  # a key it did not take
        listed.draw()


@pytest.fixture
def asked(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> Listed:
    """An owner's runtime with such a list for a permission, and a session of it with auto-approve on."""
    (tmp_path / "config" / "runtimes").mkdir(parents=True)
    (tmp_path / "config" / "runtimes" / "acme.toml").write_text(ACME)
    app = make_app()
    listed = Listed(app, tmux, ASK, ["No thanks", "Yes please"], 80, "acme")
    app.state.directory.local.update(listed.sid, UpdateSession(auto_approve=True))
    return listed


@pytest.mark.parametrize("to", ["  made-up --all", "  made-up --go now"])
def test_the_same_choices_of_another_command_get_no_enter(asked: Listed, to: str) -> None:
    asked.moved = lambda: setattr(asked, "text", ASK.replace("  made-up --go", to)) or asked.draw()  # type: ignore[func-returns-value]
    with pytest.raises(Conflict, match="nothing was confirmed"):
        asked.pick("2")
    assert asked.keys == ["Down"] and "> Yes please" in asked.pane.screen


def test_a_choice_that_says_something_else_now_gets_no_enter(asked: Listed) -> None:
    asked.moved = lambda: setattr(asked, "text", ASK.replace("Go on with it", "Always")) or asked.draw()  # type: ignore[func-returns-value]
    with pytest.raises(Conflict, match="nothing was confirmed"):
        asked.pick("2")
    assert asked.keys == ["Down"]


class Audit:
    def __init__(self) -> None:
        self.rows: list[str] = []

    def record(self, _who: str, action: str, *_: object) -> None:
        self.rows.append(action)


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auto_approve, "RETRY_FOR_SECONDS", 0.3)
    monkeypatch.setattr(auto_approve, "RETRY_SECONDS", 0.05)
    monkeypatch.setattr(auto_approve, "SETTLE_SECONDS", 0.01)


@pytest.mark.parametrize("why", ["gone", "guarded", "not there"])
def test_auto_approve_never_presses_again_after_its_arrows(
    asked: Listed, quick: None, why: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    audit = Audit()
    auto = AutoApprover(asked.app.state.approvals, audit)  # type: ignore[arg-type]
    if why == "not there":
        asked.late = 99
    with monkeypatch.context() as lost:
        # As its press looks again, not as it looks for what to press.
        asked.moved = lambda: _lost(asked, why, lost)
        assert asyncio.run(auto._try(asked.sid)) is None
    assert asked.keys == ["Down"] and audit.rows == ["approve-unconfirmed"]
    asked.at, asked.late = 0, 0
    asked.draw()
    for _ in range(2):  # it is all there again, and told of again
        assert asyncio.run(auto._try(asked.sid)) is None
    assert asked.keys == ["Down"] and audit.rows == ["approve-unconfirmed"]


def test_auto_approve_presses_nothing_while_the_owner_picks(asked: Listed, quick: None) -> None:
    auto = AutoApprover(asked.app.state.approvals, Audit())  # type: ignore[arg-type]
    with asked.app.state.directory.input_lock(asked.sid):
        assert asyncio.run(auto._try(asked.sid)) is None
        assert asked.keys == []
    assert asyncio.run(auto._try(asked.sid)) is not None  # refused before any key: tried again
    assert asked.keys == ["Down", "Enter"]
    assert asked.app.state.directory.input_lock(asked.sid).acquire(blocking=False)  # and let go


def test_what_is_typed_into_one_session_holds_up_no_other(asked: Listed, quick: None) -> None:
    """Each has a lock of its own: with one for several, auto-approve would press nothing here for another's sake."""
    lock = asked.app.state.directory.input_lock
    others = [lock(f"made-up-{n}") for n in range(200)]
    assert len({id(each) for each in others}) == 200 and lock("made-up-7") is others[7]
    for each in others:
        each.acquire()
    auto = AutoApprover(asked.app.state.approvals, Audit())  # type: ignore[arg-type]
    assert asyncio.run(auto._try(asked.sid)) is not None
    assert asked.keys == ["Down", "Enter"]


def test_team_trust_presses_once_and_not_while_the_owner_picks(asked: Listed, monkeypatch: pytest.MonkeyPatch) -> None:
    from muxtower.errors import KeysSent

    monkeypatch.setattr(team_trust, "RETRY_FOR_SECONDS", 0.2)
    monkeypatch.setattr(team_trust, "RETRY_SECONDS", 0.05)
    approvals, tried = asked.app.state.approvals, []

    def approve(*_: object) -> None:
        tried.append(1)
        raise KeysSent("the cursor did not get there")

    monkeypatch.setattr(approvals, "approve", approve)
    trust = team_trust.TeamTrust(approvals, Audit(), lambda _sid: None, lambda *_: None)  # type: ignore[arg-type]
    monkeypatch.setattr(trust, "_on_dialog", lambda _sid: True)
    decision = Decision(True, "", folder="/made-up")
    monkeypatch.setattr(trust, "decide", lambda _sid: (decision, "demo"))
    with asked.app.state.directory.input_lock(asked.sid):
        asyncio.run(trust._try(asked.sid))
    assert tried == []
    asyncio.run(trust._try(asked.sid))
    assert tried == [1]


@pytest.mark.parametrize(("command", "screen"), [
    ("claude", screens.PERMISSION), ("agy", screens.AGY_COMMAND), ("codex", EDIT_100X45),
])  # fmt: skip
def test_a_numbered_list_is_picked_from_as_before(app: FastAPI, tmux: FakeTmux, command: str, screen: str) -> None:
    pane = tmux.add_pane("default", "work", command)
    pane.screen = screen
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    looks, real = [], tmux.capture_sized
    tmux.capture_sized = lambda ref: looks.append(len(pane.sent)) or real(ref)  # type: ignore[method-assign, func-returns-value]
    menu = app.state.sessions.runtime_of(record).classify(screen).menu
    app.state.approvals.approve(record.id, menu.options[-1].key)
    assert [key for _, key in pane.sent] == ["Down"] * (len(menu.options) - 1 - menu.cursor) + ["Enter"]
    assert looks == [0]
