"""The owner's tap that has a session resumed after its usage limit (`sessions/resume_routes.py`): who may, what is
taken, and what a card that is no longer true gets. Stand-in agents. Made-up data only."""

import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from muxtower.auth.deps import CLI_WRITES, require_owner_device
from muxtower.errors import Conflict
from muxtower.nodes.protocol import HUB_METHODS
from muxtower.runtimes.models import AgentState
from muxtower.sessions.limit_resume import LINE
from muxtower.sessions.limits_over import continues_of
from muxtower.sessions.models import CreateSession, LimitWait, Session
from muxtower.sessions.resume_routes import router
from muxtower.sources.codex.thread import CodexThread, to_session
from tests.command_client import command_client
from tests.fakes import FakeTmux
from tests.test_limit_resume import Resuming, headless, lines
from tests.test_limit_resume import at_limit as at_limit  # noqa: PLC0414 - a fixture
from tests.test_limits_over import AT, MINUTE, START
from tests.test_linked_answers import server as server  # noqa: PLC0414 - a fixture
from tests.test_resume_in_app import clock
from tests.test_resume_rounds import Hub
from tests.test_resumes import DUE, asked, at_work, stuck

SECOND = timedelta(seconds=1)
HOUR = 60 * MINUTE


class Taps(Hub):
    """The rounds with nothing set yet."""

    def find(self, sid: str) -> Session | None:
        """With its agent's own word, as the directory gives it."""
        found = self.sessions.get(sid)
        return found and found.model_copy(update={"continues": continues_of(found, self.now)})

    def tap(self, when: Any = "reset", since: datetime = START, sid: str = "a") -> Any:
        """What it shows after it, or the code it was refused with."""
        return self._told(lambda: self.rounds.ask(sid, when, since), sid)

    def cancel(self, since: datetime = START, sid: str = "a") -> Any:
        return self._told(lambda: self.rounds.cancel(sid, since), sid)

    def _told(self, call: Any, sid: str) -> Any:
        try:
            call()
        except Conflict as exc:
            return exc.response.code
        return self.shows(sid)


@pytest.fixture
def hub(tmp_path: Path) -> Taps:
    made = Taps(tmp_path)
    made.sets(stuck())
    return made


CHANGED = "limit_changed"
WAITS = ("waits", "muxtower", None, False, ["cancel"])


# --- set, and now ---------------------------------------------------------------------------------------------


def test_set_at_its_reset_it_goes_three_minutes_after(hub: Taps) -> None:
    assert hub.tap() == WAITS
    [row] = hub.resumes.store.all()
    assert (row.due_at, row.resets_at, row.failed_since, row.at_once, row.tapped_at) == (DUE, AT, START, False, START)
    hub.at(DUE - SECOND)
    assert hub.typed == []
    hub.at(DUE)
    assert hub.typed == ["a"]


def test_its_plan_says_later(hub: Taps) -> None:
    hub.plan = AT + HOUR
    assert hub.tap() == WAITS
    assert hub.resumes.rows()[0].due_at == DUE + HOUR
    hub.now = AT + HOUR - SECOND
    assert hub.tap("now") == CHANGED
    hub.now = AT + HOUR
    hub.tap("now")
    assert hub.resumes.rows()[0].due_at == AT + HOUR


@pytest.mark.parametrize("is_set", [False, True])
def test_now_is_taken_at_its_reset_and_not_a_second_before(hub: Taps, is_set: bool) -> None:
    if is_set:
        hub.tap()
    before = hub.resumes.rows()
    hub.at(AT - SECOND)
    assert hub.tap("now") == CHANGED and hub.resumes.rows() == before and hub.typed == []
    hub.now = AT
    assert hub.tap("now") == WAITS
    hub.rounds.round()
    assert hub.typed == ["a"] and hub.resumes.rows()[0].at_once


def test_at_its_reset_is_no_tap_any_more_once_that_passed(hub: Taps) -> None:
    hub.now = AT
    assert hub.tap() == CHANGED and hub.resumes.rows() == []


@pytest.mark.parametrize("wait", ["stale", "waits"])
def test_now_on_one_whose_agent_did_not_go_on(hub: Taps, wait: LimitWait) -> None:
    hub.sets(stuck(wait=wait, at=AT, resets=None if wait == "stale" else AT))
    hub.now = AT + 10 * MINUTE
    assert hub.tap("now") == WAITS
    hub.rounds.round()
    assert hub.typed == ["a"]


def test_one_that_waits_by_itself_is_not_resumed_before_its_ten_minutes(hub: Taps) -> None:
    hub.sets(stuck(wait="waits", at=AT))
    hub.now = AT + 9 * MINUTE
    assert hub.tap("now") == CHANGED and hub.tap() == CHANGED and hub.resumes.rows() == []


@pytest.mark.parametrize("state", ["typed", "late"])
def test_now_after_it_did_not_go_on_is_a_new_try(hub: Taps, state: Any) -> None:
    typed = DUE if state == "typed" else None
    hub.resumes.put(asked(stuck(), state=state, typed_at=typed, told=frozenset({"over"}), away_at=AT))
    hub.now = DUE + 13 * HOUR
    assert hub.tap("now") == WAITS
    [row] = hub.resumes.store.all()
    assert (row.state, row.due_at, row.typed_at, row.told, row.away_at) == ("set", hub.now, None, frozenset(), None)
    hub.rounds.round()
    assert hub.typed == ["a"]


def test_typed_and_not_sent_takes_now_only_while_its_box_is_empty(hub: Taps) -> None:
    hub.resumes.put(asked(stuck(), state="unsent", typed_at=DUE, told=frozenset({"unsent"})))
    hub.now = DUE + MINUTE
    assert (hub.tap(), hub.tap("now"), hub.cancel()) == (CHANGED, CHANGED, CHANGED)
    hub.rounds.round()
    assert hub.typed == [] and hub.tap("now") == WAITS
    [row] = hub.resumes.store.all()
    assert (row.state, row.typed_at, row.told) == ("set", None, frozenset())
    hub.rounds.round()
    assert hub.typed == ["a"] and hub.state() == "typed"


# --- twice, two devices, and too late --------------------------------------------------------------------------


def test_twice_is_nothing_new(hub: Taps) -> None:
    hub.tap()
    [row], changes = hub.resumes.rows(), hub.changes
    hub.now += MINUTE
    assert hub.tap() == WAITS and hub.resumes.rows() == [row] and hub.changes == changes
    hub.now = AT
    hub.tap("now")
    [row] = hub.resumes.rows()
    hub.now += SECOND
    assert hub.tap("now") == WAITS and hub.resumes.rows() == [row]
    assert hub.cancel()[0] == "offered" and hub.cancel()[0] == "offered" and hub.resumes.store.all() == []


def test_nothing_is_taken_while_it_is_typed_or_not_known(hub: Taps) -> None:
    for state in ("typing", "typed", "not_known"):
        hub.resumes.put(asked(stuck(), state=state, typed_at=DUE))
        hub.now = DUE + SECOND
        before = hub.resumes.rows()
        assert (hub.tap(), hub.tap("now"), hub.cancel()) == (CHANGED, CHANGED, CHANGED)
        assert hub.resumes.rows() == before


def test_a_dialog_over_it_shows_no_card_and_takes_no_tap(hub: Taps) -> None:
    hub.tap()
    hub.sets(at_work(stuck(), AgentState.NEEDS_PERMISSION))
    assert (hub.shows(), hub.tap(), hub.tap("now"), hub.cancel()) == (None, CHANGED, CHANGED, CHANGED)
    assert len(hub.resumes.rows()) == 1


def test_each_change_is_told_and_looked_at_at_once(hub: Taps) -> None:
    woken: list[int] = []
    hub.rounds._wake = lambda: woken.append(hub.changes)
    hub.tap()
    hub.cancel()
    assert woken == [1, 2] and hub.changes == 2


def test_cancelled_it_never_goes(hub: Taps) -> None:
    hub.tap()
    hub.at(DUE - SECOND)
    hub.cancel()
    hub.at(DUE + HOUR)
    assert hub.typed == [] and hub.shows()[0] == "offered"


@pytest.mark.parametrize("messages", [1, 2])
def test_cancelled_while_a_message_of_theirs_is_on_its_way_it_never_comes_back(hub: Taps, messages: int) -> None:
    """The row makes way for the message, and is put back where that did not go in: not one that was cancelled."""
    hub.tap()
    ways = [hub.rounds.way_for("a") for _ in range(messages)]
    for way in ways:
        way.__enter__()
    changes = hub.changes
    assert hub.cancel()[0] == "offered" and hub.changes == changes + 1
    assert hub.cancel()[0] == "offered" and hub.changes == changes + 1  # twice: nothing new
    for way in ways:
        way.__exit__(Conflict, Conflict("no"), None)
        hub.at(DUE)
        assert hub.resumes.rows() == hub.resumes.store.all() == []
    hub.at(DUE + HOUR)
    assert hub.typed == []


def fails_once(hub: Taps, monkeypatch: pytest.MonkeyPatch) -> None:
    """The next write of a row does, and no other."""
    write, left = hub.resumes.store.write, [OSError("disk full")]

    def once(*args: Any) -> None:
        if left:
            raise left.pop()
        write(*args)

    monkeypatch.setattr(hub.resumes.store, "write", once)


def test_cancelled_where_its_making_way_was_not_written_a_restart_does_not_bring_it_back(
    hub: Taps, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub.tap()
    fails_once(hub, monkeypatch)
    with hub.rounds.way_for("a") as was_held:
        assert len(hub.resumes.store.all()) == 1
        assert hub.cancel()[0] == "offered"
        was_held()
    hub.restart()
    hub.at(DUE)
    assert hub.resumes.rows() == hub.resumes.store.all() == [] and hub.typed == []


@pytest.mark.parametrize("as_it_made_way_too", [False, True])
def test_a_cancel_that_cannot_be_written_is_none(
    hub: Taps, monkeypatch: pytest.MonkeyPatch, as_it_made_way_too: bool
) -> None:
    hub.tap()
    before = hub.resumes.rows()
    if as_it_made_way_too:
        fails_once(hub, monkeypatch)
    with pytest.raises(Conflict, match="refused"), hub.rounds.way_for("a"):
        fails_once(hub, monkeypatch)
        with pytest.raises(OSError, match="disk full"):
            hub.cancel()
        raise Conflict("refused")
    assert hub.resumes.rows() == hub.resumes.store.all() == before and hub.shows() == WAITS


def test_cancelled_then_their_message_is_held(hub: Taps) -> None:
    hub.tap()
    with hub.rounds.way_for("a") as was_held:
        hub.cancel()
        was_held()
    hub.at(DUE)
    assert hub.typed == [] and hub.resumes.rows() == []


def test_an_old_card_leaves_what_made_way_as_it_is(hub: Taps) -> None:
    hub.tap()
    with hub.rounds.way_for("a") as was_held:
        assert hub.cancel(START - MINUTE) == CHANGED
        was_held()
    assert len(hub.resumes.rows()) == 1


def test_made_way_with_its_line_on_its_way_it_is_not_cancelled(hub: Taps) -> None:
    hub.tap()
    said: list[Any] = []

    def passes() -> None:
        with hub.rounds.way_for("a"):
            said.append(hub.cancel())

    hub.before_keys = passes
    hub.at(DUE)
    assert said == [CHANGED] and hub.typed == ["a"]


def test_tapped_anew_and_cancelled_while_a_message_passes(hub: Taps) -> None:
    """Neither the new one nor the one that made way."""
    hub.tap()
    with hub.rounds.way_for("a") as was_held:
        hub.tap()
        hub.cancel()
        was_held()
    hub.at(DUE)
    assert hub.typed == [] and hub.resumes.rows() == []


def test_now_once_more_where_it_did_nothing(hub: Taps) -> None:
    """Sent off at once, and ten minutes later not gone: it is over, and Resume now is a new try."""
    hub.now = AT
    hub.tap("now")
    hub.resumes.put(replace(hub.resumes.rows()[0], told=frozenset({"over"})))
    hub.now = AT + 10 * MINUTE
    assert hub.shows()[0] == "over"
    assert hub.tap("now") == WAITS
    [row] = hub.resumes.store.all()
    assert (row.due_at, row.tapped_at, row.told, row.at_once) == (hub.now, hub.now, frozenset(), True)
    hub.now += SECOND
    assert hub.tap("now") == WAITS and hub.resumes.rows() == [row]


def test_offline_it_can_be_cancelled_and_not_set(hub: Taps) -> None:
    hub.sets(stuck(computer="mac"))
    hub.tap()
    hub.sets(stuck(computer="mac", offline=True))
    assert hub.tap("now") == CHANGED
    assert hub.cancel() is None and hub.resumes.rows() == []
    assert hub.tap() == CHANGED and hub.resumes.rows() == []


@pytest.mark.parametrize(
    "now_is",
    [
        stuck(since=START + 5 * MINUTE),
        at_work(stuck()),
        at_work(stuck(), AgentState.NEEDS_PERMISSION),
        stuck(able=False),
        stuck(resets=None),
        stuck(wait="looking"),
        stuck().model_copy(update={"archived_at": START}),
        stuck().model_copy(update={"fresh_start": "clearing"}),
    ],
)
def test_a_card_that_is_no_longer_true_sets_nothing(hub: Taps, now_is: Session) -> None:
    hub.sets(now_is)
    hub.now = AT - MINUTE
    assert hub.tap() == hub.tap("now") == CHANGED and hub.resumes.store.all() == []


def test_an_old_card_does_not_cancel_what_was_set_since(hub: Taps) -> None:
    hub.sets(stuck(since=START + 5 * MINUTE))
    hub.tap(since=START + 5 * MINUTE)
    assert hub.cancel() == CHANGED and len(hub.resumes.rows()) == 1


def test_many_at_once_leave_one_row_or_none(hub: Taps) -> None:
    hub.now = AT
    calls = [lambda: hub.tap("now"), hub.cancel] * 8
    taps = [threading.Thread(target=call) for call in calls]
    for one in taps:
        one.start()
    for one in taps:
        one.join()
    assert hub.resumes.rows() == hub.resumes.store.all() and len(hub.resumes.rows()) <= 1
    hub.at(AT)
    assert len(hub.typed) <= 1


# --- through the app -------------------------------------------------------------------------------------------


class Tapping(Resuming):
    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(app, tmux, folder, monkeypatch)
        clock(app, lambda: datetime.now(UTC) + timedelta(seconds=self.ahead))
        self.client = TestClient(app)
        self.auth = {"Authorization": f"Bearer {app.state.tokens.create('tablet')[1]}"}
        self.url = f"/v1/sessions/{self.sid}/resume-after-limit"

    @property
    def shown(self) -> Any:
        rows = self.client.get("/v1/sessions", headers=self.auth).json()
        return next(row for row in rows if row["id"] == self.sid)["continues"]

    def fails(self, text: str = "") -> None:
        at = (datetime.now() + timedelta(hours=2)).strftime("%I:%M%p").lstrip("0").lower()
        super().fails(text or f"You've hit your limit · resets {at}")

    def to(self, at: datetime) -> None:
        """Its clock is at `at`, and the hub looks."""
        now = at
        clock(self.app, lambda: now)
        self.app.state.resume_rounds.round()

    def audited(self) -> list[tuple[Any, ...]]:
        with self.app.state.audit.db.connect() as conn:
            said = conn.execute("SELECT actor, action, session_id, detail FROM audit_log ORDER BY id").fetchall()
        return [tuple(row) for row in said if str(row["action"]).startswith("resume_after_limit")]

    def post(self, when: str, since: str, **over: Any) -> Any:
        return self.client.post(self.url, json={"when": when, "failed_since": since}, **{"headers": self.auth, **over})


@pytest.fixture
def one(app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tapping:
    return Tapping(app, tmux, tmp_path, monkeypatch)


def test_from_the_card_to_the_line(one: Tapping) -> None:
    card = one.shown
    assert (card["state"], card["taps"]) == ("offered", ["at"])
    said = one.post("reset", card["failed_since"])
    assert said.status_code == 200 and said.json() == one.shown
    assert (said.json()["state"], said.json()["at"]) == ("waits", card["at"])
    one.to(datetime.fromisoformat(card["at"]) + 3 * MINUTE - SECOND)
    assert lines(one.pane) == []
    one.to(datetime.fromisoformat(card["at"]) + 3 * MINUTE)
    assert lines(one.pane) == [LINE]
    assert one.audited() == [("tablet", "resume_after_limit", one.sid, "when=reset")]


def test_now_from_the_card_once_its_limit_is_over(one: Tapping) -> None:
    card = one.shown
    assert one.post("now", card["failed_since"]).json()["code"] == "limit_changed"
    one.to(datetime.fromisoformat(card["at"]))
    assert one.shown["taps"] == ["now"]
    assert one.post("now", card["failed_since"]).status_code == 200
    one.app.state.resume_rounds.round()
    assert lines(one.pane) == [LINE]


def test_cancelled_from_the_card(one: Tapping) -> None:
    card = one.shown
    one.post("reset", card["failed_since"])
    gone = one.client.delete(one.url, params={"failed_since": card["failed_since"]}, headers=one.auth)
    assert gone.status_code == 200 and gone.json() == card == one.shown
    assert one.audited()[1:] == [("tablet", "resume_after_limit_cancel", one.sid, None)]


def test_an_old_card_is_told_so_by_a_code(one: Tapping) -> None:
    for said in (
        one.post("now", "2026-12-01T10:00:00+00:00"),
        one.client.delete(one.url, params={"failed_since": "2026-12-01T10:00:00+00:00"}, headers=one.auth),
    ):
        assert said.status_code == 409 and said.json()["code"] == "limit_changed"
    assert one.post("later", one.shown["failed_since"]).status_code == 422
    assert one.post("now", "2026-12-01T10:00:00").status_code == 422  # of no time zone
    unknown = one.url.replace(one.sid, "nobody")
    assert (
        one.client.delete(unknown, params={"failed_since": one.shown["failed_since"]}, headers=one.auth).status_code
        == 404
    )
    assert one.app.state.resume_rounds.resumes.rows() == []


def test_only_a_device_of_the_owners_may(one: Tapping) -> None:
    card = one.shown
    body = {"when": "now", "failed_since": card["failed_since"]}
    at = {"params": {"failed_since": card["failed_since"]}}
    hook = {"Authorization": f"Bearer {one.pane.env['MUXTOWER_HOOK_TOKEN']}"}
    assert (
        one.client.post(one.url, json=body).status_code == 401 and one.client.delete(one.url, **at).status_code == 401
    )
    assert one.client.post(one.url, json=body, headers=hook).status_code in (401, 403)
    command = command_client(one.app)
    assert command.post(one.url, json=body).status_code == 409 and command.delete(one.url, **at).status_code == 409
    assert one.app.state.resume_rounds.resumes.rows() == []


def test_both_ask_for_a_device_of_the_owners_by_themselves() -> None:
    """Not only by the command's own list (`CLI_WRITES`)."""
    both = [route for route in router.routes if isinstance(route, APIRoute)]
    assert {method for route in both for method in route.methods} == {"POST", "DELETE"}
    assert all(require_owner_device in [d.call for d in route.dependant.dependencies] for route in both)


def test_no_agent_tool_command_or_computer_reaches_it(app: FastAPI) -> None:
    mcp = app.state.mcp
    names = [*mcp.tools, *(t for t in mcp.concierge_tools), *HUB_METHODS, *(path for _, path in CLI_WRITES)]
    assert len(names) > 20 and not [name for name in names if "limit" in str(name).replace("-", "_")]
    source = Path(__file__).parents[1] / "src" / "muxtower"
    asks = [str(p.relative_to(source)) for p in source.rglob("*.py") if "rounds.ask(" in p.read_text("utf-8")]
    assert asks == ["sessions/resume_routes.py"]


def test_on_a_joined_computer_its_hub_does_it(one: Tapping, monkeypatch: pytest.MonkeyPatch) -> None:
    card = one.shown
    monkeypatch.setattr(one.app.state.resume_rounds.resumes, "joined", lambda: True)
    said = one.post("now", card["failed_since"])
    assert said.status_code == 409 and "its hub does this" in said.json()["detail"]
    assert one.app.state.resume_rounds.resumes.rows() == []


# --- which sessions can be ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("runtime", "can"), [("claude", True), ("codex", True), ("antigravity", False), ("shell", False)]
)
def test_a_pane_can_where_its_file_says_so(
    make_app: Callable[..., FastAPI], tmp_path: Path, runtime: str, can: bool
) -> None:
    (tmp_path / "config" / "runtimes").mkdir(parents=True)
    (tmp_path / "config" / "runtimes" / "shell.toml").write_text('name = "shell"\nbinary = "sh"\n')
    app = make_app()
    session = app.state.sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path)))
    assert app.state.directory.get(session.id).capabilities.resumes_limit is can


def test_a_session_linked_to_its_agents_server_can(at_limit: Any, server: Any) -> None:  # noqa: F811
    directory, sid, link, _ = at_limit
    assert directory.get(sid).capabilities.resumes_limit


def test_a_sign_in_cannot(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    session = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path)))
    record = app.state.sessions.record(session.id)
    record.login_terminal = True
    app.state.sessions.repo.upsert(record)
    assert not app.state.directory.get(session.id).capabilities.resumes_limit


def test_a_headless_thread_can(tmp_path: Path) -> None:
    from tests.test_codex_source import THREAD

    directory, _, _ = headless(tmp_path)
    assert directory.get(THREAD).capabilities.resumes_limit


def test_a_thread_of_codexs_own_server_cannot() -> None:
    thread = CodexThread({"id": "made-up", "cwd": "/w", "createdAt": 1, "status": {"type": "idle"}})
    able = [to_session(thread, shared=shared).capabilities.resumes_limit for shared in (False, True)]
    assert able == [True, False]
