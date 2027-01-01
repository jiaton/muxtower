"""When the owner last wrote to a session's agent (`sessions/owner_words.py`): every prompt that no head of muxtower's
opens, but for what this daemon typed by itself. Made-up data only."""

import json
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.inbox.models import HandTarget
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.failures import FailedTurn
from muxtower.sessions.models import LimitWait, Session
from muxtower.terminal.models import Sender, SendInput
from tests import screens
from tests.fakes import FakeTmux
from tests.test_fresh_start import Clock, _auth, _hook, _launch
from tests.test_teams import _tool

START = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)


class Desk:
    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path) -> None:
        self.app = app
        self.sid, self.pane, self.headers = _launch(app, tmux, folder, Clock())
        self.words = app.state.sessions.owner_words
        self.now = datetime.now(UTC) + timedelta(hours=1)
        self.words.clock = lambda: self.now

    def prompt(self, text: str | None) -> None:
        said = {"prompt": text} if text is not None else {}
        _hook(self.app, self.headers, hook_event_name="UserPromptSubmit", **said)

    @property
    def at(self) -> datetime | None:
        found: Session = self.app.state.directory.get(self.sid)
        return found.owner_wrote_at

    def moves(self, text: str | None) -> bool:
        """Whether this prompt is taken for the owner's."""
        before, self.now = self.at, self.now + timedelta(minutes=5)
        self.prompt(text)
        assert self.at in (before, self.now)
        return self.at == self.now


@pytest.fixture
def desk(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Desk:
    return Desk(app, tmux, tmp_path)


def test_a_new_session_counts_from_its_start(desk: Desk) -> None:
    assert desk.at == desk.app.state.sessions.repo.get(desk.sid).created_at


@pytest.mark.parametrize(
    ("text", "owners"),
    [
        ("Look at the build", True), (None, True), ("", True), ("[WIP] look at it", True),
        ("[trigger] is a word", True),
        ("[trigger check-ci] Run 1, planned 13:10. The owner's trigger, every 10 min.\nLook", False),
        ("[muxtower task from Builder (dev) · ab12] Look", False),
        ("[muxtower message from Builder (dev) · ab12]\nLook", False),
        ("[muxtower event #3 · 2027-01-04 12:00 UTC] It is done", False), ("[muxtower events] Two", False),
        ("[muxtower resume] The usage limit is over.", False), ("[muxtower] fix this", True),
    ],
)  # fmt: skip
def test_a_prompt_that_no_head_of_muxtowers_opens_is_the_owners(desk: Desk, text: str | None, owners: bool) -> None:
    assert desk.moves(text) is owners


def test_what_this_daemon_just_typed_by_itself_is_not_the_owners(desk: Desk) -> None:
    handover = "You start fresh. Your role is builder. Ask my_team who else is here."
    before = desk.at
    desk.app.state.directory.send_input(desk.sid, SendInput(text=handover, enter=True), sender=Sender.MUXTOWER)
    assert desk.at == before
    assert not desk.moves(handover.replace(". ", ".\n"))  # as the agent tells it, however it wraps
    assert desk.moves(handover)  # the same words once more: nobody else typed them


def test_a_fresh_starts_handover_is_not_the_owners(desk: Desk) -> None:
    app, before = desk.app, desk.at
    starts = app.state.sessions.fresh_starts
    said = starts.start(desk.sid, "You start fresh.")
    starts.clock.advance(1)
    desk.prompt("/clear")
    _hook(app, desk.headers, hook_event_name="SessionStart", source="clear", session_id="conv-b")
    app.state.monitor.tick()
    starts.tick()
    assert ("text", said) in desk.pane.sent
    desk.prompt(said)
    assert desk.at == before


def test_what_the_owner_sends_in_muxtower_counts_where_the_agent_says_nothing_of_it(desk: Desk) -> None:
    client, auth = TestClient(desk.app), _auth(desk.app)
    answer = client.post(f"/v1/sessions/{desk.sid}/input", headers=auth, json={"text": "Look", "enter": True})
    assert answer.status_code < 300, answer.text
    assert desk.at == desk.now


def test_it_never_goes_back_and_outlives_a_restart(desk: Desk) -> None:
    desk.prompt("Look")
    repo, late = desk.app.state.sessions.repo, desk.now
    repo.owner_wrote(desk.sid, late - timedelta(hours=1))
    record = repo.get(desk.sid)
    assert record.owner_wrote_at == late
    record.name, record.owner_wrote_at = "renamed", None  # a stale copy saved again
    repo.upsert(record)
    assert repo.get(desk.sid).owner_wrote_at == late


def test_none_where_its_agent_does_not_say_what_is_typed(desk: Desk) -> None:
    record = desk.app.state.sessions.repo.get(desk.sid)
    record.hook_token_hash = None
    desk.app.state.sessions.repo.upsert(record)
    assert desk.at is None


def test_sessions_from_before_start_with_their_last_activity() -> None:
    sql = (Path(__file__).parents[1] / "src/muxtower/infra/migrations/078_fresh_runs.sql").read_text()
    old = sqlite3.connect(":memory:")
    old.execute("CREATE TABLE sessions (id TEXT, created_at TEXT, activity_at TEXT)")
    old.execute("CREATE TABLE trigger_runs (id INTEGER)")
    old.execute("INSERT INTO sessions VALUES ('a', '2027-01-01', '2027-01-03'), ('b', '2027-01-02', NULL)")
    old.executescript(sql)
    assert dict(old.execute("SELECT id, owner_wrote_at FROM sessions")) == {"a": "2027-01-03", "b": "2027-01-02"}


def test_a_hub_reads_it_of_its_nodes_sessions_and_none_of_an_older_one(desk: Desk) -> None:
    told: dict[str, Any] = json.loads(desk.app.state.directory.get(desk.sid).model_dump_json())
    assert Session.model_validate(told).owner_wrote_at == desk.at
    del told["owner_wrote_at"]
    assert Session.model_validate(told).owner_wrote_at is None


# --- who sent it --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("sender", "owners"), [(Sender.TEAM, False), (Sender.MUXTOWER, False), (Sender.OWNER, True),
                                                (Sender.HELD, True)])  # fmt: skip
def test_a_bare_command_is_whose_it_is(desk: Desk, sender: Sender, owners: bool) -> None:
    desk.now += timedelta(minutes=5)
    before = desk.at
    desk.app.state.directory.send_input(desk.sid, SendInput(text="/compact", enter=True), sender=sender)
    desk.prompt("/compact")
    assert (desk.at == desk.now) is owners and (desk.at == before) is not owners


def test_the_owners_same_words_count_where_an_agents_were_never_reported(desk: Desk) -> None:
    """An answer to a dialog, say, of which its program reports no prompt."""
    send = desk.app.state.directory.send_input
    send(desk.sid, SendInput(text="1", enter=True), sender=Sender.TEAM)
    desk.now += timedelta(minutes=1)
    send(desk.sid, SendInput(text="1", enter=True))
    assert desk.at == desk.now


@pytest.mark.parametrize("text", ["/compact", "Look at it"])
def test_what_a_device_sends_through_mcp_is_not_the_owners(desk: Desk, text: str) -> None:
    """Bare (a command), as well as under its head."""
    before = desk.at
    desk.now += timedelta(minutes=5)
    _, token = desk.app.state.tokens.create("speaker")
    said = _tool(TestClient(desk.app), token, "send_message", session_id=desk.sid, text=text)
    assert said.startswith("Typed into"), said
    [typed] = [t for kind, t in desk.pane.sent if kind != "key"]  # a head and its text are pasted
    assert typed.startswith("[") is (text != "/compact")
    desk.prompt(typed)
    assert desk.at == before


def test_a_fresh_start_the_owner_presses_is_no_word_of_theirs(desk: Desk) -> None:
    """Also gone ahead with past an input box that is not seen, where it is typed as their command."""
    desk.now += timedelta(minutes=5)
    before = desk.at
    desk.app.state.sessions.fresh_starts.start(desk.sid, "You start fresh.", box_unseen_ok=True)
    desk.prompt("/clear")
    assert desk.at == before


def _todo(desk: Desk, **more: Any) -> int:
    client = TestClient(desk.app)
    made = client.post("/v1/inbox", headers=_auth(desk.app), json={"text": "Look at the build", **more})
    assert made.status_code == 201, made.text
    return int(made.json()["id"])


def test_a_todo_item_the_owner_hands_over_is_their_word(desk: Desk) -> None:
    desk.now += timedelta(minutes=5)
    to = {"project": desk.app.state.teams.find(desk.sid).project, "session_id": desk.sid}
    url = f"/v1/inbox/{_todo(desk)}/hand"
    assert TestClient(desk.app).post(url, headers=_auth(desk.app), json=to).status_code == 200
    assert desk.at == desk.now


def test_one_handed_over_by_its_time_or_by_an_agent_is_not(desk: Desk) -> None:
    app, before = desk.app, desk.at
    desk.now += timedelta(minutes=5)
    to = {"project": app.state.teams.find(desk.sid).project, "session_id": desk.sid}
    _todo(desk, due="2027-01-01T08:00:00+00:00", on_due="hand_off", due_target=to)
    inbox = app.state.inbox
    assert app.state.inbox_work.fire_due(datetime(2027, 1, 2, tzinfo=UTC)) == 1
    inbox.hand(_todo(desk), HandTarget.model_validate(to), "session x", by_owner=False)
    assert len(app.state.team_tasks.repo.held()) == 2 and desk.at == before


# --- answers ------------------------------------------------------------------------------------------------


def _asks(desk: Desk) -> None:
    desk.pane.screen = screens.PERMISSION
    desk.app.state.monitor.tick()
    assert desk.app.state.directory.get(desk.sid).on_prompt
    desk.now += timedelta(minutes=5)


@pytest.mark.parametrize("how", ["approve", "deny", "input"])
def test_an_answer_the_owner_gives_is_their_word(desk: Desk, how: str) -> None:
    _asks(desk)
    body = {"key": "Enter"} if how == "input" else {}
    answer = TestClient(desk.app).post(f"/v1/sessions/{desk.sid}/{how}", headers=_auth(desk.app), json=body)
    assert answer.status_code < 300, answer.text
    assert desk.at == desk.now


@pytest.mark.parametrize("who", ["agent approves", "agent denies", "auto", "team trust"])
def test_an_answer_anyone_else_gives_is_not(desk: Desk, who: str) -> None:
    before, state = desk.at, desk.app.state
    _asks(desk)
    if who == "agent approves":
        state.directory.approve(desk.sid, None, restricted=True)
    elif who == "agent denies":
        state.directory.deny(desk.sid)
    else:  # as auto-approve and team trust do it, each by itself
        state.directory.approvals.approve(desk.sid, None, True)
    assert desk.pane.sent and desk.at == before


def test_a_key_pressed_where_nothing_asks_is_no_word(desk: Desk) -> None:
    before = desk.at
    desk.now += timedelta(minutes=5)
    desk.app.state.directory.send_input(desk.sid, SendInput(key="Up"))
    assert desk.at == before


# --- an agent that goes on by itself after its usage limit ------------------------------------------------------


def _waits(desk: Desk, wait: LimitWait = "waits") -> None:
    svc = desk.app.state.sessions
    live, record = svc.live_of(desk.sid), svc.record(desk.sid)
    until = datetime.now(UTC) + timedelta(hours=1) if wait == "waits" else None
    live.failure = FailedTurn(ErrorKind.USAGE_LIMIT, time.monotonic(), wait=wait, wait_until=until)
    svc.refresh(record, live, AgentState.IDLE)


def _fired(desk: Desk, kind: str = "quota_auto_resume_fired") -> None:
    _hook(desk.app, desk.headers, hook_event_name="Notification", notification_type=kind, message="Going on")


@pytest.mark.parametrize("prompt_first", [False, True])
@pytest.mark.parametrize(("apart", "own"), [(0, True), (9, True), (11, False)])
def test_its_own_prompt_after_the_limit_is_not_the_owners(
    desk: Desk, prompt_first: bool, apart: int, own: bool
) -> None:
    desk.prompt("Look")
    before = desk.at
    _waits(desk)
    desk.now += timedelta(hours=3)
    said = desk.now
    if prompt_first:
        desk.prompt("Continue")
        assert desk.at == said
        desk.now += timedelta(seconds=apart)
        _fired(desk)
    else:
        _fired(desk)
        desk.now += timedelta(seconds=apart)
        said = desk.now
        desk.prompt("Continue")
    assert desk.at == (before if own else said)


def test_what_the_owner_wrote_since_stays(desk: Desk) -> None:
    """Its prompt, then theirs, and only then the hook: nothing is put back."""
    _waits(desk)
    desk.prompt("Continue")
    desk.now += timedelta(seconds=2)
    desk.prompt("And the tests, please")
    desk.now += timedelta(seconds=2)
    _fired(desk)
    assert desk.at == desk.now - timedelta(seconds=2)


def test_an_answer_the_owner_tapped_since_stays(desk: Desk) -> None:
    _waits(desk)
    desk.prompt("Continue")
    desk.now += timedelta(seconds=2)
    desk.words.tapped(desk.sid)
    _fired(desk)
    assert desk.at == desk.now


def test_one_hook_is_for_one_prompt(desk: Desk) -> None:
    _waits(desk)
    _fired(desk)
    desk.prompt("Continue")
    desk.now += timedelta(seconds=2)
    desk.prompt("And the tests, please")
    assert desk.at == desk.now


def test_one_hook_told_twice_puts_back_one_prompt(desk: Desk) -> None:
    _waits(desk)
    desk.prompt("Continue")
    _fired(desk)
    desk.now += timedelta(seconds=2)
    desk.prompt("And the tests, please")
    _fired(desk)
    assert desk.at == desk.now


def test_a_prompt_from_an_earlier_wait_does_not_use_up_its_hook(desk: Desk) -> None:
    _waits(desk)
    desk.prompt("And the tests, please")  # the owner's, in its place: no hook comes
    written = desk.at
    desk.now += timedelta(hours=3)
    _waits(desk)
    _fired(desk)
    desk.now += timedelta(seconds=2)
    desk.prompt("Continue")
    assert desk.at == written


def test_without_its_hook_it_is_the_owners(desk: Desk) -> None:
    _waits(desk)
    desk.now += timedelta(hours=3)
    desk.prompt("Continue")
    assert desk.at == desk.now
    _fired(desk, "quota_auto_resume_stale")
    assert desk.at == desk.now


@pytest.mark.parametrize("wait", ["none", "stopped", "looking"])
@pytest.mark.parametrize("prompt_first", [False, True])
def test_the_hook_where_it_did_not_wait_counts_for_nothing(desk: Desk, wait: LimitWait, prompt_first: bool) -> None:
    _waits(desk, wait)
    desk.now += timedelta(hours=3)
    if not prompt_first:
        _fired(desk)
    desk.prompt("Look")
    if prompt_first:
        _fired(desk)
    assert desk.at == desk.now


def test_a_teammates_task_then_is_no_word_of_the_owners_and_stays_so(desk: Desk) -> None:
    before = desk.at
    _waits(desk)
    desk.now += timedelta(hours=3)
    desk.prompt("[muxtower task from Builder (dev) · ab12] Look")
    _fired(desk)
    assert desk.at == before
