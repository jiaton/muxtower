"""The one call that resumes a session after its usage limit (`sessions/limit_resume.py`): what its computer looks at,
and that it types its one line once or not at all. Through the real hooks, screens and input lock; made-up data only."""

import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI

from muxtower.errors import Invalid, NotSent, Unavailable, nothing_typed
from muxtower.infra.tmux import TmuxError
from muxtower.nodes.protocol import HUB_METHODS, METHOD_SINCE, METHODS, OLDEST, PROTOCOL, REACH_TOOLS, TEAM_TOOLS
from muxtower.runtimes.models import AgentState
from muxtower.sessions import limit_resume
from muxtower.sessions.held import HeldInput
from muxtower.sessions.limit_resume import LINE, RESUME_SECONDS, Resumed
from muxtower.sessions.models import CreateSession
from muxtower.sources.codex.ports import Message
from muxtower.teams.heads import read_head
from muxtower.terminal.models import SendInput
from tests import screens
from tests.fakes import EMPTY_BOX, FakePane, FakeTmux
from tests.test_codex_pictures import TUI, Pane
from tests.test_codex_source import THREAD, FakeAppServer, _client
from tests.test_limit_waits import Limited, box, soon, waiting
from tests.test_linked_answers import Server, _up
from tests.test_linked_answers import server as server  # noqa: PLC0414 - a fixture
from tests.test_linked_state import RUNTIME, created, ev, status
from tests.test_node_sender import Linked

READY, SENT = Resumed(result="ready"), Resumed(result="sent")


def not_now(why: str) -> Resumed:
    return Resumed(result="not_now", why=why)  # type: ignore[arg-type]


def lines(pane: FakePane) -> list[str]:
    return [text for kind, text in pane.sent if kind in ("text", "paste")]


class Resuming(Limited):
    """Its turn failed on a usage limit, and its agent waits for nothing."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(app, tmux, folder, monkeypatch)
        self.tmux, self.patch = tmux, monkeypatch
        self.fails()
        self.shows(box())
        self.passes(12)
        assert self.wait == "none"
        self.ahead += 60  # since it was started, which counts as the owner's words
        app.state.sessions.owner_words.clock = lambda: datetime.now(UTC) + timedelta(seconds=self.ahead)
        monkeypatch.setattr(app.state.directory, "sent_after", lambda *_: True)
        self.pane.sent.clear()

    @property
    def since(self) -> datetime:
        assert self.error is not None and self.error.since is not None
        return self.error.since

    def check(self, since: datetime | None = None) -> Resumed:
        said: Resumed = self.app.state.directory.resume_after_limit(self.sid, since or self.since, check_only=True)
        return said

    def go(self, since: datetime | None = None) -> Resumed:
        said: Resumed = self.app.state.directory.resume_after_limit(self.sid, since or self.since, check_only=False)
        return said

    def refuses(self, why: str, since: datetime | None = None) -> None:
        """Both times alike, and nothing typed."""
        assert (self.check(since), self.go(since)) == (not_now(why), not_now(why))
        assert self.pane.sent == []

    def before_the_keys(self, happens: Callable[[], None]) -> None:
        """Something happens after the look, right before the box is read for the last time."""
        terminal = self.app.state.terminal
        looked = terminal._check_box

        def late(*args: Any, **kwargs: Any) -> Any:
            happens()
            return looked(*args, **kwargs)

        self.patch.setattr(terminal, "_check_box", late)


@pytest.fixture
def one(app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Resuming:
    return Resuming(app, tmux, tmp_path, monkeypatch)


# --- the line ------------------------------------------------------------------------------------------------


def test_looking_types_nothing_and_resuming_types_its_line_once(one: Resuming) -> None:
    assert one.check() == READY and one.pane.sent == []
    assert one.go() == SENT
    assert one.pane.sent == [("text", LINE), ("key", "Enter")]


def test_the_line_is_muxtowers_and_not_the_owners() -> None:
    head = read_head(LINE)
    assert head is not None and (head.kind, head.name) == ("event", "muxtower")
    assert LINE[head.body_at :] == (
        "Your usage limit has reset. Continue where you stopped, unless you were given something else since. Files may "
        "have changed."
    )


def test_the_owners_hour_of_quiet_begins_once_it_is_typed_and_not_before(one: Resuming) -> None:
    wrote = lambda: one.app.state.sessions.repo.get(one.sid).owner_wrote_at  # noqa: E731
    before = wrote()
    one.check()
    one.shows(box(typed="a draft"))
    one.go()
    assert wrote() == before
    one.shows(box())
    one.go()
    typed = wrote()
    assert typed is not None and typed != before
    one.hook("UserPromptSubmit", prompt=LINE)  # its agent says it back: muxtower's words, no newer ones of theirs
    assert wrote() == typed


def test_it_is_typed_as_no_words_of_the_owners(one: Resuming) -> None:
    said: list[str] = []
    one.patch.setattr(one.app.state.sessions.owner_words, "itself", lambda _sid, text: said.append(text))
    one.go()
    assert said == [LINE]


def test_left_in_the_box_is_said_as_unsent(one: Resuming) -> None:
    one.patch.setattr(one.app.state.directory, "sent_after", lambda *_: False)
    assert one.go() == Resumed(result="unsent")


def test_no_verdict_is_no_answer(one: Resuming) -> None:
    """Typed, and nobody can tell whether it went: never said as sent, nor as not typed."""
    one.patch.setattr(one.app.state.directory, "sent_after", lambda *_: None)
    with pytest.raises(Unavailable) as said:
        one.go()
    assert not isinstance(said.value, NotSent)


def test_the_verdict_is_waited_for_without_the_input_lock(one: Resuming) -> None:
    """The check that proves it takes that lock."""
    held: list[bool] = []
    lock = one.app.state.directory.input_lock(one.sid)
    one.patch.setattr(one.app.state.directory, "sent_after", lambda *_: held.append(lock.locked()) is None)
    one.go()
    assert held == [False]


def test_a_terminal_that_fails_while_typing_is_not_known(one: Resuming) -> None:
    def broken(*_: Any) -> None:
        raise TmuxError("gone")

    one.patch.setattr(one.tmux, "send_text", broken)
    assert one.check() == READY
    before = one.app.state.sessions.repo.get(one.sid).owner_wrote_at
    with pytest.raises(TmuxError) as said:
        one.go()
    assert not nothing_typed(said.value)
    assert one.app.state.sessions.repo.get(one.sid).owner_wrote_at == before


def test_an_enter_that_failed_is_told_by_its_check(one: Resuming) -> None:
    def broken(*_: Any) -> None:
        raise TmuxError("gone")

    one.patch.setattr(one.tmux, "send_key", broken)
    one.patch.setattr(one.app.state.directory, "sent_after", lambda *_: False)
    assert one.go() == Resumed(result="unsent") and lines(one.pane) == [LINE]


# --- what it looks at ----------------------------------------------------------------------------------------


def test_another_failure_than_the_one_tapped_for(one: Resuming) -> None:
    one.refuses("gone", one.since - timedelta(seconds=1))


def test_its_turn_went_on(one: Resuming) -> None:
    since = one.since
    one.hook("UserPromptSubmit", prompt="go on")
    one.refuses("busy", since)


def test_a_turn_that_ended_well_is_no_failure_any_more(one: Resuming) -> None:
    since = one.since
    one.hook("UserPromptSubmit", prompt="go on")
    one.hook("Stop")
    one.refuses("gone", since)


def test_another_kind_of_failure_is_not_resumed(one: Resuming) -> None:
    one.hook("UserPromptSubmit", prompt="go on")
    one.hook("StopFailure", error="authentication_failed", last_assistant_message="Please run /login")
    assert one.error is not None and one.error.kind != "usage_limit"
    one.refuses("gone")


def test_archived_or_never_there(one: Resuming) -> None:
    directory, since = one.app.state.directory, one.since
    assert directory.resume_after_limit("nobody", since, check_only=True) == not_now("gone")
    assert directory.resume_after_limit("nobody", since, check_only=False) == not_now("gone")
    one.app.state.archiver.archive(one.sid)
    assert directory.resume_after_limit(one.sid, since, check_only=False) == not_now("gone")
    assert one.pane.sent == []


def test_its_pane_is_gone(one: Resuming) -> None:
    since = one.since
    one.tmux.panes.clear()
    assert one.app.state.directory.resume_after_limit(one.sid, since, check_only=False) == not_now("gone")


def test_a_fresh_start_under_way_goes_first(one: Resuming) -> None:
    one.patch.setattr(one.app.state.sessions.fresh_starts, "phase", lambda _sid: "clearing")
    one.refuses("busy")


@pytest.mark.parametrize("wait", ["looking", "waits"])
def test_its_agent_may_go_on_by_itself(one: Resuming, wait: str) -> None:
    one.hook("UserPromptSubmit", prompt="go on")
    one.fails()
    if wait == "waits":
        one.shows(waiting(soon()[0]))
    assert one.wait == wait
    one.refuses("agent_waits")


def test_its_own_wait_keeps_ten_minutes_and_not_one_more(one: Resuming) -> None:
    said, at = soon()
    one.shows(waiting(said))
    assert (one.wait, one.until) == ("waits", at)
    one.ahead = (at - datetime.now(UTC)).total_seconds() + 9 * 60
    one.refuses("agent_waits")
    one.ahead += 61
    one.refuses("unseen")  # lines that say how to cancel it read as a dialog's: its box is not told empty under them
    one.pane.screen = box(f"  Continuing automatically at {said}")
    assert one.wait == "waits" and one.check() == READY and one.go() == SENT


def test_its_lines_on_the_screen_count_before_they_were_read(one: Resuming) -> None:
    """It waits by what shows now, whatever was said of it last."""
    one.pane.screen = waiting(soon()[0])
    assert one.wait == "none"
    one.refuses("agent_waits")


def test_its_lines_without_a_time_count_by_the_one_known_else_as_waiting(one: Resuming) -> None:
    one.pane.screen = box("  Usage limit reached\n  Continuing shortly")
    one.refuses("agent_waits")


def test_the_time_its_lines_say_counts(one: Resuming) -> None:
    """Nothing else names one: ten minutes past it they are no wait any more."""
    said, at = soon()
    one.pane.screen = box(f"  Continuing automatically at {said}")
    one.refuses("agent_waits")
    one.ahead = (at - datetime.now(UTC)).total_seconds() + 11 * 60
    assert one.wait == "none" and one.check() == READY


@pytest.mark.parametrize(
    ("changed", "why"), [({"state": AgentState.IDLE}, "gone"), ({"login_terminal": True}, "unseen")]
)
def test_one_that_is_not_at_its_failure_or_is_a_sign_in(one: Resuming, changed: dict[str, Any], why: str) -> None:
    directory, since = one.app.state.directory, one.since
    shown = directory.get(one.sid).model_copy(update=changed)
    one.patch.setattr(directory, "get", lambda _sid: shown)
    one.refuses(why, since)


def test_one_known_by_remote_control_alone(one: Resuming) -> None:
    """It has no pane here: nobody can see what is in its input box."""
    sent: list[str] = []
    shown = one.app.state.directory.get(one.sid)

    class Remote:
        def send_text(self, _sid: str, text: str, _images: object) -> None:
            sent.append(text)

    since = one.since
    one.patch.setattr(one.app.state.directory, "get", lambda _sid: shown)
    one.patch.setattr(one.app.state.directory, "source_of", lambda _sid: Remote())
    one.refuses("unseen", since)
    assert sent == []


@pytest.mark.parametrize(
    ("screen", "why"),
    [
        (box(typed="half a thought"), "draft"),
        (screens.PERMISSION, "menu"),
        ("● A view without a box", "unseen"),
        ("", "unseen"),
    ],
)
def test_what_shows_there_stands_in_the_way(one: Resuming, screen: str, why: str) -> None:
    one.pane.screen = screen or " "
    one.refuses(why)


def test_a_box_in_shell_mode(one: Resuming) -> None:
    one.pane.screen = box().replace("❯ ", "! ")
    one.refuses("shell")


def test_a_pane_scrolled_back_takes_no_keys(one: Resuming) -> None:
    """Its keys would go to the scrolling. What shows of it is the screen under that, box and all."""
    one.pane.scrolled = True
    one.refuses("unseen")
    one.pane.scrolled = False
    assert one.go() == SENT


def test_it_is_muxtowers_to_send_again_only_from_its_enter_on(one: Resuming, monkeypatch: pytest.MonkeyPatch) -> None:
    """A daemon that stops between the text and the Enter leaves it in the box: the next one must not send it."""
    submits, tmux, kept = one.app.state.terminal.submits, one.app.state.sessions.tmux, []
    press = tmux.send_key

    def pressed(pane: Any, key: str) -> None:
        kept.append([row.session_id for row in submits.store.load()])
        press(pane, key)

    monkeypatch.setattr(tmux, "send_key", pressed)
    assert one.go() == SENT
    assert kept == [[]] and [row.session_id for row in submits.store.load()] == [one.sid]


def test_a_screen_at_work_is_busy(one: Resuming) -> None:
    one.pane.screen = screens.BUSY
    one.refuses("busy")


def holds(directory: Any, sid: str, *, by_itself: bool) -> None:
    item = HeldInput(directory.held_message(SendInput(text="look here first")), by_itself)
    directory._held.setdefault(sid, {})[uuid4().hex] = item


def test_a_message_that_goes_in_by_itself_goes_first(one: Resuming) -> None:
    holds(one.app.state.directory, one.sid, by_itself=True)
    one.refuses("busy")


@pytest.mark.parametrize("by_itself", [(False,), (False, True), (True, False)])
def test_one_that_waits_for_the_owner_is_said_to(one: Resuming, by_itself: tuple[bool, ...]) -> None:
    for each in by_itself:
        holds(one.app.state.directory, one.sid, by_itself=each)
    one.refuses("held")


def test_what_keeps_both_out_is_said_before_the_one_that_waits(one: Resuming) -> None:
    """That message would not go in either: busy would never end, and never say why."""
    holds(one.app.state.directory, one.sid, by_itself=True)
    one.pane.screen = box(typed="half a thought")
    one.refuses("draft")
    one.pane.screen = "● A view without a box"
    one.refuses("unseen")


def test_the_owner_wrote_a_moment_ago(one: Resuming) -> None:
    """A command of theirs begins no turn, and a message may not show as one yet."""
    one.app.state.sessions.owner_words.tapped(one.sid)
    one.refuses("just_wrote")
    one.ahead += 28
    one.refuses("just_wrote")
    one.ahead += 3
    assert one.go() == SENT


def test_a_clock_set_back_does_not_hold_it_for_ever(one: Resuming) -> None:
    one.app.state.sessions.owner_words.tapped(one.sid)
    one.ahead -= 3600
    assert one.check() == READY


def test_a_screen_that_cannot_be_read_types_nothing(one: Resuming) -> None:
    def broken(*_: Any) -> None:
        raise TmuxError("gone")

    one.patch.setattr(one.tmux, "capture_sized", broken)
    one.refuses("unseen")


# --- between the look and the keys ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("screen", "why"),
    [
        (box(typed="x"), "draft"),
        (box().replace("❯ ", "! "), "shell"),
        (screens.PERMISSION, "unseen"),
        ("● A view without a box", "unseen"),
    ],
)
def test_what_comes_up_between_the_look_and_the_keys(one: Resuming, screen: str, why: str) -> None:
    one.before_the_keys(lambda: setattr(one.pane, "screen", screen))
    assert one.go() == not_now(why) and one.pane.sent == []


def test_a_dialog_told_of_between_the_look_and_the_keys_is_never_answered(one: Resuming) -> None:
    """What answers a dialog goes in where no box shows: this line never does."""
    directory, looked = one.app.state.directory, limit_resume.in_the_way

    def then_asks(*args: Any) -> Any:
        said = looked(*args)
        one.hook("PermissionRequest", tool_name="Bash", tool_input={"command": "ls"})
        one.pane.screen = screens.PERMISSION
        one.app.state.monitor.tick()
        assert directory.get(one.sid).state is AgentState.NEEDS_PERMISSION
        return said

    one.patch.setattr(limit_resume, "in_the_way", then_asks)
    assert one.go().result == "not_now" and one.pane.sent == []


def test_it_looks_and_types_under_one_hold_of_the_input_lock(one: Resuming) -> None:
    """The owner's own message, sent meanwhile, comes after it or before its look: never between."""
    directory = one.app.state.directory
    looked, theirs = limit_resume.in_the_way, []

    def then_sends(*args: Any) -> Any:
        said = looked(*args)
        sends = threading.Thread(target=directory.send_or_hold, args=(one.sid, SendInput(text="mine")), daemon=True)
        theirs.append(sends)
        sends.start()
        sends.join(0.2)
        assert sends.is_alive() and one.pane.sent == []
        return said

    one.patch.setattr(limit_resume, "in_the_way", then_sends)
    assert one.go() == SENT
    theirs[0].join(5)
    assert lines(one.pane) == [LINE, "mine"]


def no_answer(*_: Any) -> Any:
    raise Unavailable("no answer")


# --- agents without a pane to read ---------------------------------------------------------------------------


NAMES_A_LIMIT = """
[[errors.text]]
name = "usage-limit"
kind = "usage_limit"
pattern = "used up its limit"
"""


@pytest.fixture
def at_limit(
    make_app: Callable[..., FastAPI],
    tmux: FakeTmux,
    tmp_path: Path,
    server: Server,  # noqa: F811
) -> tuple[Any, str, Any, datetime]:
    """A linked session whose turn failed on its limit: the app's directory, its id, its link, and since when. OpenCode
    itself, the one agent linked today, names no usage limit: a made-up one does."""
    (tmp_path / "config" / "runtimes").mkdir(parents=True)
    (tmp_path / "config" / "runtimes" / "linked.toml").write_text(RUNTIME + NAMES_A_LIMIT)
    app = make_app()
    sid, link = _up(app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"))
    error = {"name": "APIError", "data": {"message": "used up its limit"}}
    link.on_event(ev("session.error", sessionID="ses_a", error=error))
    link.on_event(status("ses_a", "idle"))
    app.state.sessions.owner_words.clock = lambda: datetime.now(UTC) + timedelta(minutes=1)
    pending = app.state.directory.get(sid).pending
    assert pending is not None and pending.error is not None and pending.error.kind == "usage_limit"
    return app.state.directory, sid, link, pending.error.since


def test_a_session_linked_to_its_agents_server_takes_it_whole(
    at_limit: tuple[Any, str, Any, datetime],
    server: Server,  # noqa: F811
) -> None:
    directory, sid, _, since = at_limit
    assert directory.resume_after_limit(sid, since, check_only=True) == READY and server.posts() == []
    assert directory.resume_after_limit(sid, since, check_only=False) == SENT
    assert server.posts() == [("/session/ses_a/prompt_async", {"parts": [{"type": "text", "text": LINE}]})]


def test_a_message_its_server_never_answered_may_be_in(
    at_limit: tuple[Any, str, Any, datetime],
    server: Server,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory, sid, _, since = at_limit
    now = directory.local.owner_words.clock()
    directory.local.owner_words.clock = lambda: now
    prompt = directory.local.linker.prompt
    monkeypatch.setattr(directory.local.linker, "prompt", no_answer)
    with pytest.raises(Unavailable):
        directory.send_input(sid, SendInput(text="look here first", enter=True))
    monkeypatch.setattr(directory.local.linker, "prompt", prompt)
    now += timedelta(seconds=29)
    assert directory.resume_after_limit(sid, since, check_only=False) == not_now("just_wrote") and server.posts() == []
    now += timedelta(seconds=2)
    assert directory.resume_after_limit(sid, since, check_only=False) == SENT and len(server.posts()) == 1


def test_one_sent_before_it_still_waits_for_its_turn(
    at_limit: tuple[Any, str, Any, datetime],
    server: Server,  # noqa: F811
) -> None:
    directory, sid, _, since = at_limit
    directory.local.linker.typed(sid)
    assert directory.resume_after_limit(sid, since, check_only=False) == not_now("busy") and server.posts() == []


def test_a_linked_one_sends_nothing_it_holds_while_its_turn_has_failed(
    at_limit: tuple[Any, str, Any, datetime],
    server: Server,  # noqa: F811
) -> None:
    directory, sid, _, since = at_limit
    assert directory.send_or_hold(sid, SendInput(text="look here first")) is True
    directory.deliver_held()
    assert server.posts() == [] and directory.held(sid) == 1
    assert directory.resume_after_limit(sid, since, check_only=False) == not_now("held") and server.posts() == []


def test_a_linked_one_that_is_typed_into_needs_its_box(
    at_limit: tuple[Any, str, Any, datetime],
    server: Server,  # noqa: F811
    tmux: FakeTmux,
) -> None:
    """After a command in its terminal its messages are typed there: this agent's box cannot be told empty."""
    directory, sid, _, since = at_limit
    directory.local.linker.typed_slash(sid)
    [pane] = tmux.panes.values()
    pane.sent.clear()
    assert directory.resume_after_limit(sid, since, check_only=False) == not_now("unseen")
    assert pane.sent == [] and server.posts() == []


def headless(tmp_path: Path) -> tuple[Any, FakeAppServer, datetime]:
    app_server = FakeAppServer()
    client, source, auth = _client(tmp_path, app_server)
    body = {"runtime": "codex", "cwd": str(tmp_path), "headless": True}
    assert client.post("/v1/sessions", headers=auth, json=body).status_code == 201
    error = {"message": "Usage limit.", "codexErrorInfo": "usageLimitExceeded"}
    turn = {"id": "t1", "status": "failed", "error": error}
    source.apply(Message(method="turn/completed", params={"threadId": THREAD, "turn": turn}))
    directory = client.app.state.directory  # type: ignore[attr-defined]
    pending = directory.get(THREAD).pending
    assert pending is not None and pending.error.kind == "usage_limit"
    app_server.calls.clear()
    return directory, app_server, pending.error.since


def test_a_headless_thread_takes_it_as_a_turn(tmp_path: Path) -> None:
    directory, app_server, since = headless(tmp_path)
    assert directory.resume_after_limit(THREAD, since, check_only=True) == READY and app_server.calls == []
    assert directory.resume_after_limit(THREAD, since, check_only=False) == SENT
    [(method, params)] = app_server.calls
    assert method == "turn/start" and params["input"] == [{"type": "text", "text": LINE}]


def test_a_headless_thread_takes_what_is_held_also_after_a_turn_that_failed(tmp_path: Path) -> None:
    """None is held for one today, as it shows no dialog. Were one, it would not be busy for ever."""
    directory, app_server, since = headless(tmp_path)
    holds(directory, THREAD, by_itself=True)
    assert directory.resume_after_limit(THREAD, since, check_only=False) == not_now("busy") and app_server.calls == []
    directory.deliver_held()
    [(method, params)] = app_server.calls
    assert method == "turn/start" and params["input"] == [{"type": "text", "text": "look here first"}]
    assert directory.held(THREAD) == 0


def test_a_server_that_does_not_answer_is_not_known(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    directory, app_server, since = headless(tmp_path)
    monkeypatch.setattr(app_server, "request", no_answer)
    with pytest.raises(Unavailable):
        directory.resume_after_limit(THREAD, since, check_only=False)


def fails(sessions: Any, sid: str) -> None:
    """Its turn in its pane, on a usage limit."""
    from muxtower.runtimes.errors import ErrorKind
    from muxtower.sessions.failures import FailedTurn

    live = sessions.live_of(sid)
    live.failure = FailedTurn(ErrorKind.USAGE_LIMIT, 0.0, source="hook", since=datetime.now(UTC))
    sessions.refresh(sessions.record(sid), live, AgentState.IDLE)


def test_codex_in_a_pane(app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its box is read as any other's; it says nothing of a wait of its own."""
    session = app.state.sessions.create(CreateSession(runtime="codex", cwd=str(tmp_path)))
    [pane] = tmux.panes.values()
    pane.screen, pane.cursor = EMPTY_BOX["codex"], (2, 1)
    app.state.monitor.tick()
    fails(app.state.sessions, session.id)
    app.state.sessions.owner_words.clock = lambda: datetime.now(UTC) + timedelta(minutes=1)
    shown = app.state.directory.get(session.id)
    assert shown.state is AgentState.ERROR and shown.pending.error.wait is None
    since = shown.pending.error.since
    monkeypatch.setattr(app.state.directory, "sent_after", lambda *_: True)
    pane.sent.clear()
    assert app.state.directory.resume_after_limit(session.id, since, check_only=True) == READY
    assert app.state.directory.resume_after_limit(session.id, since, check_only=False) == SENT
    assert lines(pane) == [LINE]


@pytest.mark.parametrize("by", ["pane", "thread"])
def test_a_codex_pane_that_is_a_thread_of_its_server_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, by: str
) -> None:
    """A message of the owner's whose answer never came may be in, though no time of it is kept as theirs."""
    joined = Pane(tmp_path, thread=TUI, screen=EMPTY_BOX["codex"])
    joined.pane.cursor = (2, 1)
    directory = joined.client.app.state.directory  # type: ignore[attr-defined]
    fails(directory.local, sid := joined.view()["id"])
    found = directory.get(sid)
    assert found.remote_id == TUI and found.pending is not None and found.pending.error is not None
    since, now = found.pending.error.since, datetime.now(UTC) + timedelta(minutes=1)
    directory.local.owner_words.clock = lambda: now
    assert directory.resume_after_limit(found.id, since, check_only=True) == READY
    with monkeypatch.context() as silent:
        silent.setattr(joined.source, "send_text", no_answer)
        with pytest.raises(Unavailable):
            directory.send_input(TUI if by == "thread" else sid, SendInput(text="look here first", enter=True))
    now += timedelta(seconds=29)
    for check_only in (True, False):
        assert directory.resume_after_limit(found.id, since, check_only=check_only) == not_now("just_wrote")
    assert joined.server.calls == [] and joined.pane.sent == []
    now += timedelta(seconds=2)
    assert directory.resume_after_limit(found.id, since, check_only=False) == SENT
    [(method, params)] = joined.server.calls
    assert method == "turn/start" and params["input"] == [{"type": "text", "text": LINE}] and joined.pane.sent == []


# --- over the link -------------------------------------------------------------------------------------------


@pytest.fixture
def linked(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> Linked:
    return Linked(make_app, tmp_path, tmux)


def test_the_call_is_new_and_no_computer_has_to_update() -> None:
    assert "resume_after_limit" in METHODS and METHOD_SINCE["resume_after_limit"] == PROTOCOL == 17 and OLDEST == 1


def test_no_agent_has_a_way_to_ask_for_it() -> None:
    assert "resume_after_limit" not in HUB_METHODS | TEAM_TOOLS | REACH_TOOLS


def test_it_crosses_the_link_without_its_words(linked: Linked, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[str, datetime, bool]] = []

    def resume(sid: str, since: datetime, *, check_only: bool) -> Resumed:
        asked.append((sid, since, check_only))
        return READY if check_only else not_now("draft")

    monkeypatch.setattr(linked.node.state.directory, "resume_after_limit", resume)
    since = datetime(2027, 1, 4, 13, 5, 6, 789, tzinfo=UTC)
    hub = linked.hub.state.directory
    assert linked.over(lambda: hub.resume_after_limit(linked.id, since, check_only=True)) == READY
    assert linked.over(lambda: hub.resume_after_limit(linked.id, since, check_only=False)) == not_now("draft")
    assert asked == [(linked.sid, since, True), (linked.sid, since, False)]
    sent = [params for method, params in linked.asked if method == "resume_after_limit"]
    assert all(params.keys() == {"session_id", "since", "check_only"} for params in sent) and len(sent) == 2


def test_an_older_computer_is_never_asked(linked: Linked) -> None:
    hub = linked.hub.state.directory
    with pytest.raises(Exception) as refused:  # noqa: B017, PT011 - which one is looked at below
        linked.over(lambda: hub.resume_after_limit(linked.id, datetime.now(UTC), check_only=False), protocol=16)
    assert nothing_typed(refused.value) and linked.asked == []


@pytest.mark.parametrize(
    ("said", "check_only", "read"),
    [
        ({"result": "not_now", "why": "asleep"}, False, not_now("unseen")),
        ({"result": "not_now", "why": "asleep"}, True, not_now("unseen")),
        ({"result": "not_now"}, False, not_now("unseen")),
        ({"result": "sent", "why": "draft"}, False, SENT),
        ({"result": "later"}, True, not_now("unseen")),
        ("nonsense", True, not_now("unseen")),
        ({"result": "later"}, False, None),
        ({"result": "ready"}, False, None),
        ({"result": ["sent"]}, False, None),
        (None, False, None),
    ],
)
def test_a_word_not_known_here_never_reads_as_not_typed(said: Any, check_only: bool, read: Resumed | None) -> None:
    """After a real call only `not_now` says so."""
    if read is None:
        with pytest.raises(Unavailable) as unknown:
            Resumed.read(said, check_only)
        assert not isinstance(unknown.value, NotSent)
    else:
        assert Resumed.read(said, check_only) == read


@pytest.mark.parametrize("since", [None, "", "yesterday", "2027-01-04T13:05:00", 7])
def test_a_call_without_its_failure_is_refused(linked: Linked, since: Any) -> None:
    params = {"session_id": linked.sid, "since": since, "check_only": False}
    with pytest.raises(Invalid):
        linked.api.handle("resume_after_limit", params)
    assert lines(linked.pane) == []


@pytest.mark.parametrize("said", [None, "no", 0, False])
def test_only_a_plain_no_types(linked: Linked, monkeypatch: pytest.MonkeyPatch, said: Any) -> None:
    """Anything else about `check_only` only looks."""
    asked: list[bool] = []

    def resume(_sid: str, _since: datetime, *, check_only: bool) -> Resumed:
        asked.append(check_only)
        return READY

    monkeypatch.setattr(linked.node.state.directory, "resume_after_limit", resume)
    params = {"session_id": linked.sid, "since": datetime.now(UTC).isoformat(), "check_only": said}
    linked.api.handle("resume_after_limit", params)
    assert asked == [said is not False]


def test_only_what_may_type_is_audited(linked: Linked) -> None:
    def audited() -> int:
        with linked.node.state.audit.db.connect() as conn:
            rows = conn.execute("SELECT actor FROM audit_log WHERE action = 'resume_after_limit'")
            return len(rows.fetchall())

    params = {"session_id": linked.sid, "since": datetime.now(UTC).isoformat()}
    linked.api.handle("resume_after_limit", {**params, "check_only": True})
    assert audited() == 0
    linked.api.handle("resume_after_limit", {**params, "check_only": False})
    assert audited() == 1


def test_the_hub_waits_longer_than_any_verdict_takes(app: FastAPI) -> None:
    assert app.state.directory.longest_verdict() + 5 < RESUME_SECONDS


def test_a_computer_of_an_older_link_offers_none(linked: Linked) -> None:
    told = linked.api.sessions()
    next(s for s in told if s["id"] == linked.sid)["capabilities"]["resumes_limit"] = True

    def seen() -> bool:
        linked.hub.state.nodes.on_event(linked.name, "sessions", told)
        able: bool = linked.hub.state.directory.get(linked.id).capabilities.resumes_limit
        return able

    assert linked.over(seen) is True and linked.over(seen, protocol=16) is False
