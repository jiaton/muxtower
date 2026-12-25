import hashlib
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict
from muxtower.hooks.events import HookEvent, HookResult
from tests import screens
from tests.fakes import FakePane, FakeTmux


def _adopt(app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux) -> tuple[str, FakePane]:
    pane = tmux.add_pane("default", "work", "claude")
    app.state.monitor.tick()
    return client.get("/v1/sessions", headers=auth).json()[0]["id"], pane


def test_approve_prefers_session_wide_option(app: FastAPI, client: TestClient, auth: dict[str, str],
                                             tmux: FakeTmux) -> None:  # fmt: skip
    sid, pane = _adopt(app, client, auth, tmux)
    pane.screen = screens.PERMISSION
    res = client.post(f"/v1/sessions/{sid}/approve", json={}, headers=auth)
    assert res.status_code == 200 and res.json()["option"] == "2"
    assert pane.sent == [("key", "Down"), ("key", "Enter")]


def test_explicit_option_and_deny(app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux) -> None:
    sid, pane = _adopt(app, client, auth, tmux)
    pane.screen = screens.QUESTION
    assert client.post(f"/v1/sessions/{sid}/approve", json={"option": "9"}, headers=auth).status_code == 400
    assert client.post(f"/v1/sessions/{sid}/approve", json={}, headers=auth).status_code == 409  # a human decides
    assert client.post(f"/v1/sessions/{sid}/approve", json={"option": "2"}, headers=auth).json()["option"] == "2"
    assert pane.sent == [("key", "Down"), ("key", "Enter")]
    assert client.post(f"/v1/sessions/{sid}/deny", headers=auth).status_code == 200
    assert pane.sent[-1] == ("key", "Escape")


def test_refuses_when_nothing_is_on_screen(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    sid, pane = _adopt(app, client, auth, tmux)
    pane.screen = screens.BUSY
    assert client.post(f"/v1/sessions/{sid}/approve", json={}, headers=auth).status_code == 409
    assert pane.sent == []


def test_hook_only_dialog_waits_until_settled(app: FastAPI, tmux: FakeTmux) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    app.state.monitor.tick()
    record = app.state.sessions.repo.list()[0]
    record.hook_token_hash = hashlib.sha256(b"t").hexdigest()
    with app.state.sessions.repo.db.connect() as conn:
        conn.execute("UPDATE sessions SET hook_token_hash = ? WHERE id = ?", (record.hook_token_hash, record.id))
    app.state.sessions.apply_hook(record.id, "t", HookEvent(hook_event_name="PermissionRequest", tool_name="Bash"))
    pane.screen = "a custom theme no rule recognises\n ❯ Yes\n   No\n"

    approvals = app.state.approvals
    with pytest.raises(Conflict, match="not on screen"):
        approvals.approve(record.id, None)
    app.state.sessions.live[record.id].hook.at = time.monotonic() - 2
    assert approvals.approve(record.id, None).option == "1"  # settled, rules miss, menu readable -> allowed
    with pytest.raises(Conflict, match="not on screen"):
        approvals.approve(record.id, None, strict=True)  # auto-approve never acts on hooks alone


def test_pending_marks_the_recommended_option(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    sid, pane = _adopt(app, client, auth, tmux)
    pane.screen = screens.PERMISSION
    app.state.monitor.tick()
    pending = client.get(f"/v1/sessions/{sid}", headers=auth).json()["pending"]
    assert pending["recommended"] == "2"


@pytest.mark.parametrize("screen", [screens.UNKNOWN_DIALOG_STATUS, screens.OLD_LIST_ABOVE_UNKNOWN_DIALOG])
def test_a_dialog_whose_choices_cannot_be_read_is_never_answered_for_the_owner(
    app: FastAPI, tmux: FakeTmux, screen: str
) -> None:
    """Told by its interaction area alone, with no choices read: even a runtime that auto-approves its state has
    nothing to pick, so approve refuses (409) and nothing is typed. An older list above it gives it none."""
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screen
    app.state.monitor.tick()
    record = app.state.sessions.repo.list()[0]
    effective = app.state.sessions.effective(record)
    assert effective.state.value == "needs_answer" and effective.pending.options == []
    for option in (None, "1"):  # nothing approves, nor picks a choice the owner named
        with pytest.raises(Conflict, match="cannot read the choices"):
            app.state.approvals.approve(record.id, option, strict=True)
    assert pane.sent == []


def test_back_to_back_permission_dialogs_refresh_after_busy_hook(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    sid, pane = _adopt(app, client, auth, tmux)
    record = app.state.sessions.repo.list()[0]
    record.hook_token_hash = hashlib.sha256(b"t").hexdigest()
    with app.state.sessions.repo.db.connect() as conn:
        conn.execute("UPDATE sessions SET hook_token_hash = ? WHERE id = ?", (record.hook_token_hash, record.id))

    pane.screen = screens.PERMISSION
    assert sid in app.state.monitor.tick().attention

    # A BUSY hook arrives after the first prompt is approved; unchanged screen stays BUSY.
    app.state.sessions.apply_hook(record.id, "t", HookEvent(hook_event_name="PostToolUse", tool_name="Bash"))
    app.state.monitor.tick()
    assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["state"] == "busy"

    # A second distinct permission dialog appears without an intermediate idle/busy tick: it must surface.
    pane.screen = screens.PERMISSION.replace("rm -rf build/", "rm -rf dist/")
    assert sid in app.state.monitor.tick().attention
    assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["state"] == "needs_permission"


class Clocked:
    """One adopted session, its hooks and its monitor, on a clock moved by hand."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app, self.pane, self.ahead = app, tmux.add_pane("default", "work", "claude"), 0.0
        real = time.monotonic
        monkeypatch.setattr(time, "monotonic", lambda: real() + self.ahead)
        app.state.monitor.tick()
        self.sid = app.state.sessions.repo.list()[0].id
        with app.state.sessions.repo.db.connect() as conn:
            conn.execute("UPDATE sessions SET hook_token_hash = ?", (hashlib.sha256(b"t").hexdigest(),))
        self.raised = 0

    def look(self, after: float) -> str:
        self.ahead += after
        self.raised += self.app.state.monitor.tick().attention.count(self.sid)
        return self.state()

    def hook(self, name: str, command: str = "rm -rf build/", description: str = "Remove the build directory") -> str:
        asked = {"command": command, "description": description}
        event = HookEvent(hook_event_name=name, tool_name="Bash", tool_input=asked)
        told = self.app.state.sessions.apply_hook(self.sid, "t", event)
        self.raised += told == HookResult.ATTENTION
        return self.state()

    def state(self) -> str:
        return str(self.app.state.sessions.live[self.sid].effective.state.value)


@pytest.mark.parametrize("hooked", [False, True])
@pytest.mark.parametrize("seen_first", [False, True])
def test_one_dialog_rings_once_however_many_hooks_come(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, hooked: bool, seen_first: bool
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    if hooked:
        session.hook("PermissionRequest")
    if seen_first or not hooked:
        session.pane.screen = screens.PERMISSION
        assert session.look(0.5) == "needs_permission"
    states = []
    for _ in range(5):  # a parallel tool's, every 5 s, while the permission waits
        session.hook("PostToolUse")
        session.pane.screen = screens.PERMISSION
        states += [session.look(0.5), session.look(4.5)]
    assert states[1:] == ["needs_permission"] * 9  # hidden at most once, for the first hook's redraw
    assert session.raised == 1

    session.pane.screen = screens.BUSY  # answered; the same command asked for again is another prompt
    assert session.look(5) == "busy"
    session.pane.screen = screens.PERMISSION
    assert session.look(5) == "needs_permission" and session.raised == 2


OTHER = screens.PERMISSION.replace("rm -rf build/", "npm test").replace("Remove the build directory", "Run the tests")


@pytest.mark.parametrize("seen_under_the_first", [False, True])
@pytest.mark.parametrize("later", [0.5, 10])
def test_another_permission_behind_the_first_rings_too(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, later: float, seen_under_the_first: bool
) -> None:
    """Two parallel tools ask; the first is approved within a tick, so its own dialog is never read."""
    session = Clocked(app, tmux, monkeypatch)
    session.hook("PermissionRequest")
    session.ahead += 0.2
    session.hook("PermissionRequest", "npm test", "Run the tests")
    assert session.raised == 1
    session.pane.screen = OTHER
    if seen_under_the_first:
        session.look(0.2)
    session.hook("PostToolUse")
    session.look(later)
    assert session.look(5) == "needs_permission" and session.raised == 2


def test_a_permission_no_hook_told_of_rings_after_one_a_hook_did(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    session.hook("PermissionRequest")
    session.hook("PostToolUse")  # answered
    session.pane.screen = screens.BUSY
    assert session.look(1) == "busy" and session.raised == 1
    session.pane.screen = OTHER
    assert session.look(5) == "needs_permission" and session.raised == 2


def test_a_dialog_that_took_the_place_of_another_unsaid_rings_at_once_and_only_then(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    session.pane.screen = screens.PERMISSION
    session.look(1)
    session.pane.screen = OTHER  # answered and the next one drawn between two looks: no change of state
    session.look(1)
    assert session.raised == 2
    session.hook("PostToolUse")  # the first's, late
    session.look(0.5)
    assert session.look(5) == "needs_permission" and session.raised == 2


@pytest.mark.parametrize(
    ("command", "description"),
    [
        ("rm -rf", "Remove the build directory"),
        ("rm -rf build/", ""),
        ("rm -rf build/ dist/", "Remove the build directory"),
    ],
)
def test_a_dialog_only_like_what_the_hook_asked_rings(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, command: str, description: str
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    session.hook("PermissionRequest", command, description)
    session.hook("PostToolUse")
    session.pane.screen = screens.PERMISSION
    session.look(0.5)
    assert session.look(5) == "needs_permission" and session.raised == 2


def test_a_quoted_list_being_written_is_no_permission(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    rows = ["  ❯ 1. Yes", "    2. Yes, and don't ask again", "    3. No", "    4. Maybe", "    5. Later"]
    for n in [1, 2, 3, 4, 5, 5, 5]:
        quoted = "\n".join(["● Bash(cat notes.md)", "  Do you want to proceed?", *rows[:n]])
        session.pane.screen = f"{quoted}\n\n✢ Misting… (22s · ↓ 1.9k tokens)\n"
        if n == 1:
            session.look(0.1)
            session.raised = 0
            session.hook("PreToolUse")
        assert session.look(5) == "busy", n
    assert session.raised == 0
