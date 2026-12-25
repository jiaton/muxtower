"""Nothing is typed, and no key pressed, but in the session's own pane: there, its process alive, on the tmux server the
session runs in. After another server started, its number may be another pane's before a tick has noticed."""

import logging
import signal
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict
from muxtower.runtimes.spec import Step
from muxtower.sessions.held import HeldInput
from muxtower.sessions.held_rows import sent_as
from muxtower.terminal.models import SendInput
from muxtower.terminal.ports import PaneRef
from tests import screens
from tests.fakes import FakePane, FakeTmux
from tests.test_stop_escalation import PANE_PID, FakeReaper, _escalating
from tests.test_submit import Clock, after, box, given_up, launch
from tests.test_suggestion import PLAIN
from tests.test_typed_answers import LONG, SNACK, Dialog

SOCKET = "muxtower"
WORDS = SendInput(text="Fix it.", enter=True)
PASTED = SendInput(text="Fix it.\nThen say so.", enter=True)
GONE = ["dead", "number taken"]


def _lose(tmux: FakeTmux, pane: FakePane, how: str) -> None:
    """Its agent ends (tmux does not say how yet), or its number is another pane's, on a new server, that looks
    the same: no tick has seen it."""
    if how == "dead":
        tmux.die_untold(PaneRef(SOCKET, pane.info.pane_id))
        return
    other = tmux.add_pane(SOCKET, "work", "claude")
    other.screen, other.ansi, other.cursor = pane.screen, pane.ansi, pane.cursor
    del tmux.panes[(SOCKET, other.info.pane_id)]
    other.info = replace(other.info, pane_id=pane.info.pane_id)
    tmux.panes[(SOCKET, pane.info.pane_id)] = other
    tmux.servers[SOCKET] = "4343:1700009999"


def _forbid(tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch) -> None:
    def never(pane: PaneRef, what: str) -> None:
        pytest.fail(f"{what!r} went into a pane that is not its own")

    for write in ("send_key", "send_text", "paste"):
        monkeypatch.setattr(tmux, write, never)


@pytest.fixture
def clock(app: FastAPI) -> Clock:
    fake = Clock()
    app.state.terminal.submits.clock = fake
    return fake


@pytest.fixture
def started(client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path) -> tuple[str, FakePane]:
    return launch(client, auth, tmux, tmp_path)


WAYS: dict[str, tuple[str, Callable[[FastAPI, str], object]]] = {
    "message": (box(""), lambda app, sid: app.state.directory.send_or_hold(sid, WORDS)),
    "pasted": (box(""), lambda app, sid: app.state.directory.send_or_hold(sid, PASTED)),
    "key": (box(""), lambda app, sid: app.state.directory.send_or_hold(sid, SendInput(key="Escape"))),
    "plain send": (box(""), lambda app, sid: app.state.directory.send_input(sid, WORDS)),
    "a teammate's": (box(""), lambda app, sid: app.state.directory.send_if_no_dialog(sid, WORDS)),
    "suggestion": (
        screens.SUGGESTION_ANSI,
        lambda app, sid: app.state.directory.accept_suggestion(sid, "yes, open it"),
    ),
    "send now": (screens.QUEUED_TOOL, lambda app, sid: app.state.directory.send_now(sid)),
    "approve": (screens.PERMISSION, lambda app, sid: app.state.directory.approve(sid, "1")),
    "auto-approve": (screens.PERMISSION, lambda app, sid: app.state.approvals.approve(sid, None, True)),
    "deny": (screens.PERMISSION, lambda app, sid: app.state.directory.deny(sid)),
    "interrupt": (screens.BUSY, lambda app, sid: app.state.directory.interrupt(sid)),
}


@pytest.mark.parametrize("gone", ["", *GONE])
@pytest.mark.parametrize("way", WAYS)
def test_nothing_goes_into_a_pane_that_is_not_its_own(
    app: FastAPI, tmux: FakeTmux, started: tuple[str, FakePane], monkeypatch: pytest.MonkeyPatch, way: str, gone: str
) -> None:
    sid, pane = started
    shown, go = WAYS[way]
    pane.screen, pane.ansi = PLAIN.sub("", shown), shown
    app.state.monitor.tick()
    if not gone:  # it does go into its own
        go(app, sid)
        assert pane.sent
        return
    _lose(tmux, pane, gone)
    _forbid(tmux, monkeypatch)
    with pytest.raises(Conflict, match="its agent has ended"):
        go(app, sid)


@pytest.mark.parametrize("gone", GONE)
def test_what_is_held_stays_held(
    app: FastAPI, tmux: FakeTmux, started: tuple[str, FakePane], monkeypatch: pytest.MonkeyPatch, gone: str
) -> None:
    sid, pane = started
    app.state.monitor.tick()
    _lose(tmux, pane, gone)
    _forbid(tmux, monkeypatch)
    directory = app.state.directory
    for body in (WORDS, PASTED):
        for first in (False, True):
            for login in (False, True):  # another pane without one is no sign that its login ended
                kept = {"h1": HeldInput(sent_as(body), True, first=first), "h2": HeldInput(sent_as(WORDS), True)}
                directory._held[sid] = dict(kept)
                directory._held_login = {sid} if login else set()
                for _ in range(3):
                    directory.deliver_held()
                assert directory._held[sid] == kept


@pytest.mark.parametrize("first", [False, True])
@pytest.mark.parametrize("gone", GONE)
def test_a_held_one_the_owner_sends_stays_held(
    app: FastAPI, tmux: FakeTmux, started: tuple[str, FakePane], monkeypatch: pytest.MonkeyPatch, gone: str, first: bool
) -> None:
    sid, pane = started
    pane.screen = box("") if first else screens.PERMISSION
    app.state.monitor.tick()
    _lose(tmux, pane, gone)
    _forbid(tmux, monkeypatch)
    directory = app.state.directory
    kept = {"h1": HeldInput(sent_as(WORDS), False, first=first)}
    directory._held[sid] = dict(kept)
    with pytest.raises(Conflict, match="its agent has ended"):
        directory.resolve_held(sid, "h1", type_now=True)
    assert directory._held[sid] == kept


@pytest.mark.parametrize("box_shows", ["it", "nothing"])
@pytest.mark.parametrize("gone", GONE)
def test_an_unsent_message_stays_unsent(
    app: FastAPI, tmux: FakeTmux, started: tuple[str, FakePane], monkeypatch: pytest.MonkeyPatch, clock: Clock,
    gone: str, box_shows: str,
) -> None:  # fmt: skip
    sid, pane = started
    app.state.directory.send_or_hold(sid, WORDS)
    pane.screen = box("Fix it.")
    given_up(app, clock)
    unsent = app.state.directory.get(sid).unsent
    assert unsent is not None
    if box_shows == "nothing":
        pane.screen = box("")
    _lose(tmux, pane, gone)
    _forbid(tmux, monkeypatch)
    with pytest.raises(Conflict, match="its agent has ended"):
        app.state.directory.resolve_unsent(sid, unsent.id, send=True)
    with pytest.raises(Conflict, match="its agent has ended"):  # an agent's next message would send it first
        app.state.directory.send_if_no_dialog(sid, WORDS)
    assert app.state.directory.get(sid).unsent == unsent


@pytest.mark.parametrize("box_shows", ["it", "nothing"])
@pytest.mark.parametrize("gone", GONE)
def test_enter_is_not_pressed_again_nor_the_message_taken_for_sent(
    app: FastAPI, tmux: FakeTmux, started: tuple[str, FakePane], monkeypatch: pytest.MonkeyPatch, clock: Clock,
    gone: str, box_shows: str,
) -> None:  # fmt: skip
    sid, pane = started
    submits = app.state.terminal.submits
    app.state.directory.send_or_hold(sid, WORDS)
    pane.screen = box("Fix it.")
    after(app, clock, 0.1)
    verdicts: list[bool | None] = []
    drop = submits._drop
    monkeypatch.setattr(submits, "_drop", lambda *a, verdict: (verdicts.append(verdict), drop(*a, verdict=verdict)))
    if box_shows == "nothing":
        pane.screen = box("")
    _lose(tmux, pane, gone)
    _forbid(tmux, monkeypatch)
    clock.now += 1.6
    submits.check()
    assert verdicts == [] and sid in submits._typed
    clock.now += 60
    submits.check()
    assert verdicts == [None]  # not known: neither sent nor in its box


def test_no_key_follows_once_its_pane_goes_while_its_dialog_is_read(
    app: FastAPI, tmux: FakeTmux, started: tuple[str, FakePane], monkeypatch: pytest.MonkeyPatch
) -> None:
    sid, pane = started
    pane.screen = screens.PERMISSION
    app.state.monitor.tick()
    read = tmux.capture_sized

    def then_gone(ref: PaneRef) -> tuple[str, int | None, bool | None] | None:
        shown = read(ref)
        _lose(tmux, pane, "number taken")
        return shown

    monkeypatch.setattr(tmux, "capture_sized", then_gone)
    _forbid(tmux, monkeypatch)
    with pytest.raises(Conflict, match="its agent has ended"):
        app.state.approvals.approve(sid, "1")


@pytest.mark.parametrize("words", ["fig jam", LONG])  # typed, pasted
@pytest.mark.parametrize("gone", ["", *GONE])
def test_the_owners_words_are_not_typed_once_its_pane_goes_while_its_question_is_read(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, started: tuple[str, FakePane],
    monkeypatch: pytest.MonkeyPatch, gone: str, words: str,
) -> None:  # fmt: skip
    sid, pane = started
    dialog = Dialog([SNACK])
    asked = {"question": SNACK.question, "header": SNACK.header, "options": [{"label": o.label} for o in SNACK.options]}
    hook = {"Authorization": f"Bearer {pane.env['MUXTOWER_HOOK_TOKEN']}", "X-Muxtower-Session": sid}
    body = {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion", "tool_input": {"questions": [asked]}}
    assert client.post("/v1/hooks/claude-code", json=body, headers=hook).status_code == 200
    expected = client.get(f"/v1/sessions/{sid}", headers=auth).json()["pending"]["request_id"]

    def press(_: PaneRef, key: str) -> None:
        dialog.key(Step(key=key))
        if gone and dialog.cursor == len(SNACK.options):  # on the row the words go into, looked for before them
            _lose(tmux, pane, gone)
            _forbid(tmux, monkeypatch)

    monkeypatch.setattr(tmux, "capture", lambda *_, **__: dialog.screen())
    monkeypatch.setattr(tmux, "send_key", press)
    for write in ("send_text", "paste"):
        monkeypatch.setattr(tmux, write, lambda _, text: dialog.write(text))
    answer = {"typed": [words], "expected": expected}
    said = client.post(f"/v1/sessions/{sid}/approve", json=answer, headers=auth)
    if gone:
        assert said.status_code == 409 and "its agent has ended" in said.json()["detail"]
        assert dialog.keys == ["Down"] * 3
    else:
        assert said.status_code == 200 and dialog.sent == [[words]]


@pytest.mark.parametrize("gone", ["", *GONE])
def test_only_its_own_pane_is_resized(
    client: TestClient, auth: dict[str, str], tmux: FakeTmux, started: tuple[str, FakePane], gone: str
) -> None:
    sid, pane = started
    if gone:
        _lose(tmux, pane, gone)
    there = tmux.panes[(SOCKET, pane.info.pane_id)]
    there.sent.clear()
    fitted = client.post(f"/v1/sessions/{sid}/resize", json={"cols": 60, "rows": 40}, headers=auth)
    released = client.post(f"/v1/sessions/{sid}/resize/release", headers=auth)
    assert released.status_code == 204  # a viewer that leaves has nothing to be told
    if gone:
        assert fitted.status_code == 409 and "its agent has ended" in fitted.json()["detail"]
        assert there.sent == []
    else:
        assert fitted.status_code == 204 and [kind for kind, _ in there.sent] == ["resize", "release"]


@pytest.mark.parametrize("escalate", [False, True])
@pytest.mark.parametrize("gone", ["", "number taken"])
@pytest.mark.parametrize("source", ["adopted", "launched"])
def test_archiving_never_ends_what_runs_in_another_pane(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path,
    caplog: pytest.LogCaptureFixture, source: str, gone: str, escalate: bool,
) -> None:  # fmt: skip
    reaper = FakeReaper({PANE_PID: "ignores"})
    _escalating(app, reaper, escalate)
    if source == "launched":
        sid, pane = launch(client, auth, tmux, tmp_path)
    else:
        pane = tmux.add_pane(SOCKET, "mine", "claude")
        app.state.monitor.tick()
        [sid] = [s.id for s in app.state.sessions.list()]
    pane.info = replace(pane.info, pid=PANE_PID)
    ref = PaneRef(SOCKET, pane.info.pane_id)
    if gone:
        _lose(tmux, pane, gone)
        tmux.panes[(SOCKET, ref.pane_id)].info = replace(tmux.panes[(SOCKET, ref.pane_id)].info, pid=PANE_PID)
    there = tmux.panes[(SOCKET, ref.pane_id)]
    with caplog.at_level(logging.INFO, "muxtower"):
        assert client.post(f"/v1/sessions/{sid}/archive", headers=auth).status_code == 204
    assert app.state.sessions.repo.get(sid) is None
    if gone:
        assert tmux.panes.get((SOCKET, ref.pane_id)) is there
        assert reaper.sent == []
        assert f"session {sid}: its pane is gone" in caplog.text
    else:
        assert (SOCKET, ref.pane_id) not in tmux.panes
        assert reaper.sent == [(PANE_PID, signal.SIGTERM), (PANE_PID, signal.SIGKILL)]  # its own agent, either way
