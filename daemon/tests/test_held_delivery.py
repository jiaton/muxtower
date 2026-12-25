"""What is held goes in after each tick (`SessionDirectory.deliver_held`), session by session."""

import threading

import pytest
from fastapi import FastAPI

from muxtower.infra.tmux import TmuxTimeout
from muxtower.terminal.models import SendInput
from muxtower.terminal.ports import PaneRef
from tests import screens
from tests.fakes import FakeTmux
from tests.test_first_message import Started, _arrived_once
from tests.test_held_persisted import _client, _held_on_a_dialog, _kept


def test_one_whose_tmux_gives_no_answer_holds_up_no_other(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    stuck, other = Started(app, tmux), Started(app, tmux)
    of_stuck, real = app.state.sessions.record(stuck.id).pane, tmux.capture_box

    def capture_box(pane: PaneRef) -> tuple[str, tuple[int, int] | None] | None:
        if pane == of_stuck:
            raise TmuxTimeout("tmux capture-pane: no answer in 5 s")
        return real(pane)

    stuck.pane.screen = other.pane.screen = screens.IDLE_BOX
    with monkeypatch.context() as patched:
        patched.setattr(tmux, "capture_box", capture_box)
        for _ in range(2):  # the queue alone: a tick reads every pane itself
            app.state.directory.deliver_held()
    assert stuck.pane.sent == [] and [h["delivery"] for h in stuck.held()] == ["auto"]
    _arrived_once(other)
    stuck.ready()
    _arrived_once(stuck)


def test_one_whose_tmux_keeps_failing_is_logged_once_until_it_answers_again(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    one, other = Started(app, tmux), Started(app, tmux)
    for s in (one, other):
        s.pane.screen = "still starting"

    def capture_box(pane: PaneRef) -> None:
        raise TmuxTimeout("tmux capture-pane: no answer in 5 s")

    def failing_looks(count: int) -> list[str]:
        caplog.clear()
        with monkeypatch.context() as patched:
            patched.setattr(tmux, "capture_box", capture_box)
            for _ in range(count):
                app.state.directory.deliver_held()
        return [r.getMessage() for r in caplog.records if "could not be looked at" in r.getMessage()]

    said = [f"what is held for {s.id} could not be looked at: TmuxTimeout" for s in (one, other)]
    assert failing_looks(3) == said  # once each, and nothing of the message
    assert failing_looks(2) == []
    app.state.directory.deliver_held()  # it answers
    assert failing_looks(2) == said
    app.state.directory.forget_input(one.id)
    app.state.directory.deliver_held()
    assert app.state.directory._look_failed == set()


@pytest.mark.parametrize(
    "body", [{"text": "words", "enter": True}, {"text": "two\nlines", "enter": True}, {"key": "Escape"}]
)
def test_nothing_is_typed_to_an_agent_that_has_ended(app: FastAPI, tmux: FakeTmux, body: dict[str, object]) -> None:
    """Its pane can stay, an empty box on it, until tmux says how it ended (`reconcile.UNTOLD_SECONDS`)."""
    s = Started(app, tmux, images=[])
    s.ready()
    tmux.die_untold(app.state.sessions.record(s.id).pane)
    refused = s.client.post(f"/v1/sessions/{s.id}/input", headers=s.auth, json=body)
    assert refused.status_code == 409 and "ended" in refused.json()["detail"]
    assert s.pane.sent == []


def test_what_is_held_stays_held_when_its_agent_has_ended(app: FastAPI, tmux: FakeTmux) -> None:
    sid = _held_on_a_dialog(app, tmux, "first", "second")
    [pane] = tmux.panes.values()
    pane.screen, app.state.monitor.after_tick = screens.IDLE_BOX, []
    app.state.monitor.tick()  # it sees the dialog gone; the agent ends before what is held goes in
    tmux.die_untold(app.state.sessions.record(sid).pane)
    app.state.directory.deliver_held()
    kept = [(item.body.text, item.deliver_after) for _, item in _kept(app)[sid].items]
    assert kept == [("first", True), ("second", True)]
    assert pane.sent == []


def test_a_held_message_the_owner_sends_to_an_agent_that_has_ended_is_kept(app: FastAPI, tmux: FakeTmux) -> None:
    sid = _held_on_a_dialog(app, tmux, "into the dialog")
    client, auth = _client(app)
    [pane] = tmux.panes.values()
    tmux.die_untold(app.state.sessions.record(sid).pane)
    [held] = client.get(f"/v1/sessions/{sid}", headers=auth).json()["held_inputs"]
    refused = client.post(f"/v1/sessions/{sid}/held-inputs/{held['id']}/type-now", headers=auth)
    assert refused.status_code == 409 and "ended" in refused.json()["detail"]
    assert [h["id"] for h in client.get(f"/v1/sessions/{sid}", headers=auth).json()["held_inputs"]] == [held["id"]]
    assert pane.sent == []


def test_a_held_message_that_cannot_be_typed_into_the_dialog_is_kept_for_the_owner(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tmux fails under it: kept in its place, never sent again by itself."""
    sid = _held_on_a_dialog(app, tmux, "first", "second", "third")
    client, auth = _client(app)
    held = [h["id"] for h in client.get(f"/v1/sessions/{sid}", headers=auth).json()["held_inputs"]]

    def broken(*_: object, **__: object) -> None:
        raise RuntimeError("tmux: made-up failure, second")

    with monkeypatch.context() as broke:
        broke.setattr(tmux, "send_text", broken)
        refused = client.post(f"/v1/sessions/{sid}/held-inputs/{held[1]}/type-now", headers=auth)
    assert refused.status_code == 409 and "still held" in refused.json()["detail"]
    assert "second" not in refused.json()["detail"]
    kept = [(key, item.body.text, item.deliver_after) for key, item in _kept(app)[sid].items]
    assert kept == [(held[0], "first", True), (held[1], "second", False), (held[2], "third", True)]
    [pane] = tmux.panes.values()
    pane.sent.clear()
    again = client.post(f"/v1/sessions/{sid}/held-inputs/{held[1]}/type-now", headers=auth)
    assert again.status_code == 204 and ("text", "second") in pane.sent
    assert [item.body.text for _, item in _kept(app)[sid].items] == ["first", "third"]


def test_a_held_message_whose_enter_alone_fails_is_in_the_dialog_and_not_held_again(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its words are in: put back, they would be typed there a second time (`TerminalService._type`)."""
    sid = _held_on_a_dialog(app, tmux, "into the dialog")
    client, auth = _client(app)
    [held] = client.get(f"/v1/sessions/{sid}", headers=auth).json()["held_inputs"]

    def broken(*_: object) -> None:
        raise RuntimeError("tmux: made-up failure")

    with monkeypatch.context() as broke:
        broke.setattr(tmux, "send_key", broken)
        sent = client.post(f"/v1/sessions/{sid}/held-inputs/{held['id']}/type-now", headers=auth)
    assert sent.status_code == 204
    [pane] = tmux.panes.values()
    assert pane.sent == [("text", "into the dialog")]
    assert _kept(app) == {}


def test_one_that_is_typed_into_now_holds_up_no_other(app: FastAPI, tmux: FakeTmux) -> None:
    """A pick can take seconds (`ApprovalService`), and this runs in the monitor's tick."""
    lock, deliver = app.state.directory.input_lock, app.state.directory.deliver_held
    typed, other = Started(app, tmux), Started(app, tmux)
    typed.pane.screen = other.pane.screen = screens.IDLE_BOX
    with lock(typed.id):
        for _ in range(2):  # it goes in once the box is seen ready twice
            tick = threading.Thread(target=deliver, daemon=True)
            tick.start()
            tick.join(5)
            assert not tick.is_alive()
        _arrived_once(other)
        assert typed.pane.sent == []
    for _ in range(2):
        deliver()
    _arrived_once(typed)


def test_the_owners_message_waits_for_no_other_session(app: FastAPI, tmux: FakeTmux) -> None:
    """A pick in one can take seconds. The two are such as once shared a lock: one of 32, by the id's hash."""
    by_lock: dict[int, str] = {}
    pair: tuple[str, str] | None = None
    while pair is None:  # at the 33rd at the latest
        pane = tmux.add_pane("default", f"work-{len(by_lock)}", "claude")
        pane.screen = screens.IDLE_BOX
        app.state.monitor.tick()
        sid = next(r.id for r in app.state.sessions.repo.list() if r.pane.pane_id == pane.info.pane_id)
        first = by_lock.setdefault(hash(sid) % 32, sid)
        pair = (first, sid) if first != sid else None
    directory = app.state.directory
    with directory.input_lock(pair[0]):
        send = threading.Thread(target=directory.send_or_hold, args=(pair[1], SendInput(text="Go on")), daemon=True)
        send.start()
        send.join(5)
        assert not send.is_alive()
        assert ("text", "Go on") in pane.sent
