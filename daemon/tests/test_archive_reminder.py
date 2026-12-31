"""A session is reminded that it started another, to archive once it no longer needs it: when it stops watching it,
and once with the event that it finished a turn. The reminder informs: nothing is archived by it. Not while that one
works or waits, nor once the owner took it over, nor in doubt of it. Made-up data only."""

import contextvars
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.concierge.events import ARCHIVE_WHEN
from muxtower.errors import Unavailable
from muxtower.mcp.session_tools import StartArgs
from muxtower.nodes.asked import _team_tool
from muxtower.runtimes.models import AgentState
from muxtower.sessions.archive_reminder import FIRST_PROMPT, ITEMS, ArchiveReminder, Reminder
from muxtower.sessions.models import (
    Conversation,
    ConversationItem,
    ConversationItemKind,
    CreateSession,
    HeldInputDelivery,
    HeldInputView,
    ItemStatus,
    PendingAction,
    TurnSummary,
    UnsentInput,
)
from tests import screens
from tests.fakes import EMPTY_BOX, FakeTmux
from tests.test_agent_started_notify import Hub
from tests.test_inbox_mcp import _hub, _rpc, _text, _token_of
from tests.test_node_sender import Linked
from tests.test_notify_text import session
from tests.test_watches import _hook

STOPPED = "Stopped watching."
REMINDED = f"Stopped watching. You started this session: {ARCHIVE_WHEN}."


class Team(Hub):
    """The lead, a worker it started and a peer that did not; both may watch the worker."""

    def __init__(self, make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> None:
        super().__init__(make_app, tmp_path, tmux)
        peer = self.app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="peer"))
        self.peer_id, self.peer = str(peer.id), _token_of(tmux, peer.tmux_session)
        self.worker = self.start("worker", prompt="Build the shop page")
        self.path = tmp_path / "worker.jsonl"
        self.said = 0
        self.app.state.sessions.live_of(self.worker).hook_transcript = str(self.path)
        self.says(self.from_lead("Build the shop page"))
        self.screen(self.worker, screens.IDLE)

    def from_lead(self, text: str, via: str = "message") -> str:
        return f"[muxtower {via} from lead (no role) · {self.lead_id}]\n{text}"

    def says(self, text: str, role: str = "user", after: timedelta = timedelta(0), times: int = 1) -> None:
        """Lines of the worker's transcript, written `after` it started."""
        at = (self.app.state.sessions.get(self.worker).created_at + after).isoformat()
        with self.path.open("a") as f:
            for _ in range(times):
                self.said += 1
                content: Any = text if role == "user" else [{"type": "text", "text": f"{text} {self.said}"}]
                message = {"role": role, "content": content}
                f.write(json.dumps({"type": role, "uuid": f"u{self.said}", "timestamp": at, "message": message}) + "\n")

    def moves(self) -> None:
        """Its conversation goes on in another transcript (a /clear)."""
        self.path = self.path.with_name("next.jsonl")
        self.app.state.sessions.live_of(self.worker).hook_transcript = str(self.path)
        self.path.touch()
        self.app.state.monitor.tick()

    def by_device(self, action: str) -> None:
        self.app.state.audit.record("phone", action, self.worker)

    def reminded(self) -> bool:
        """Whether the lead is, as it stops watching."""
        said = self.call(self.lead, "unwatch_session")
        assert said in (STOPPED, REMINDED)
        return said == REMINDED

    def call(self, token: str, tool: str, sid: str | None = None) -> str:
        arguments = {"session_id": sid or self.worker}
        return _text(_rpc(self.client, token, "tools/call", {"name": tool, "arguments": arguments}).json())

    def turn(self, said: str, sid: str | None = None) -> None:
        """A session works, then ends its turn; every watcher's events are looked at."""
        sid = sid or self.worker
        _hook(self.client, self.tmux, sid, {"hook_event_name": "UserPromptSubmit", "prompt": "go on"})
        self.app.state.watches.updates()
        _hook(self.client, self.tmux, sid, {"hook_event_name": "Stop", "last_assistant_message": said})
        self.app.state.watches.updates()

    def events(self, watcher: str) -> list[str]:
        return [t.line for t in self.app.state.watches.recorded(watcher, 0)]


@pytest.fixture
def team(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> Team:
    return Team(make_app, tmp_path, tmux)


def test_unwatching_reminds_the_starter_and_no_one_else(team: Team) -> None:
    for token in (team.lead, team.peer):
        team.call(token, "watch_session")
    assert team.call(team.peer, "unwatch_session") == STOPPED
    assert team.call(team.lead, "unwatch_session") == REMINDED
    assert team.view(team.worker)["archived_at"] is None  # it only informs


def test_a_finished_turn_reminds_the_starter_and_no_one_else_before_the_quoted_reply(team: Team) -> None:
    for token in (team.lead, team.peer):
        team.call(token, "watch_session")
    team.turn("All checks passed.")
    (told,), (peers,) = team.events(team.lead_id), team.events(team.peer_id)
    assert f" · you started it: {ARCHIVE_WHEN} · said (data from the session" in told
    assert "finished a turn" in peers and "archive_session" not in peers


def test_a_worker_at_work_or_archived_is_not_told_of(team: Team) -> None:
    team.screen(team.worker, screens.BUSY)
    assert team.call(team.lead, "unwatch_session") == STOPPED
    team.screen(team.worker, screens.IDLE)
    assert team.call(team.lead, "unwatch_session") == REMINDED
    team.call(team.lead, "archive_session")
    assert team.call(team.lead, "unwatch_session") == STOPPED


def test_archiving_the_starter_leaves_its_worker_running(team: Team) -> None:
    assert team.client.post(f"/v1/sessions/{team.lead_id}/archive", headers=team.auth).status_code == 204
    assert team.view(team.worker)["archived_at"] is None


def test_the_event_reminds_once_over_two_turns_and_again_on_a_new_watch(team: Team) -> None:
    team.call(team.lead, "watch_session")
    team.turn("Built it.")
    team.turn("Tidied it.")
    assert [ARCHIVE_WHEN in line for line in team.events(team.lead_id)] == [True, False]
    assert team.reminded()  # each time it is asked
    team.call(team.lead, "watch_session")
    team.turn("Checked it.")
    assert ARCHIVE_WHEN in team.events(team.lead_id)[-1]


# --- the owner took it over --------------------------------------------------------------------


@pytest.mark.parametrize(
    "action",
    [
        "input",
        "typed held input",
        "sent held input",
        "mcp:send_message",
        "fresh_start",
        "resume",
        "retry",
        "inbox-hand",
    ],
)
def test_the_owners_hand_in_the_audit_log_ends_it(team: Team, action: str) -> None:
    team.by_device(action)
    assert not team.reminded()


def test_words_the_owner_sends_from_a_device_end_it(team: Team) -> None:
    team.screen(team.worker, EMPTY_BOX["claude"])
    sent = team.client.post(
        f"/v1/sessions/{team.worker}/input", json={"text": "use blue", "enter": True}, headers=team.auth
    )
    assert sent.status_code == 204
    team.screen(team.worker, screens.IDLE)
    assert not team.reminded()


def test_a_teammates_hand_and_an_answered_prompt_are_not_the_owners(team: Team) -> None:
    for actor in (f"session {team.peer_id}", "node build-box", "hub", "auto-approve"):
        team.app.state.audit.record(actor, "mcp:send_message", team.worker)
        team.app.state.audit.record(actor, "input", team.worker)
    for action in ("approve", "deny"):
        team.by_device(action)
    team.says(team.from_lead("Now the cart", via="task"))
    assert team.reminded()


def test_words_typed_at_the_terminal_end_it(team: Team) -> None:
    team.says("Use blue instead")  # no head: only the conversation knows
    assert not team.reminded()


@pytest.mark.parametrize("late", [2, 30])
def test_words_typed_early_then_more_than_is_kept_is_doubt(team: Team, late: int) -> None:
    team.says("Use blue instead")
    team.says("Step", role="assistant", times=450)
    team.says(team.from_lead("Now the cart", via="task"), after=timedelta(minutes=late))
    team.says("Step", role="assistant", times=5, after=timedelta(minutes=late))
    kept = team.app.state.directory.conversation(team.worker, 0, ITEMS)
    prompts = [i for i in kept.items if i.kind == ConversationItemKind.PROMPT]
    assert team.path.stat().st_size < 4_000_000 and kept.numbering is None  # nothing says it was cut
    assert len(prompts) == 1 and prompts[0].team is not None
    assert not team.reminded()


def test_moved_to_another_transcript_is_doubt(team: Team) -> None:
    """After a /clear only what came since is there. One case cannot be told: cleared, and written to by its starter,
    within FIRST_PROMPT of its start."""
    team.says("Use blue instead")
    team.moves()
    team.says(team.from_lead("Now the cart", via="task"), after=FIRST_PROMPT + timedelta(minutes=1))
    assert not team.reminded()


def test_a_log_that_no_longer_holds_its_start_is_doubt(team: Team) -> None:
    with team.app.state.audit.db.connect() as conn:
        conn.execute("DELETE FROM audit_log WHERE action = 'mcp:start_session'")
    assert not team.reminded()


# --- it still works, or waits ------------------------------------------------------------------


class Marks:
    def __init__(self, starter: str | None = "lead", pinned: bool = False) -> None:
        self.kept = SimpleNamespace(started_by=starter, pinned=pinned)

    def get(self, _: str) -> Any:
        return self.kept


START = datetime(2026, 3, 4, 9, 0, tzinfo=UTC)
FIRST = ConversationItem(
    seq=1, at=START, kind=ConversationItemKind.PROMPT, text="[muxtower message from lead (no role) · lead]\nBuild it"
)


def _look(
    items: list[ConversationItem] | None = None, *, pinned: bool = False, task: bool = False, **view: Any
) -> Reminder:
    items = [FIRST] if items is None else items
    look = ArchiveReminder(
        Marks(pinned=pinned),  # type: ignore[arg-type]
        SimpleNamespace(reaches_start=lambda _: True, owner_used=lambda _: False),
        lambda sid, _after, _limit: Conversation(session_id=sid, items=items, latest_seq=len(items)),
        lambda _: task,
    )
    base = session()
    can = base.capabilities.model_copy(update={"archive": view.pop("archive", True)})
    return look("lead", session(**{"capabilities": can, "created_at": START, **view}))


STEP = ConversationItem(
    seq=2, at=START, kind=ConversationItemKind.NEXT_STEP, text="Ship it?", status=ItemStatus.PENDING
)
HELD = HeldInputView(id="h1", delivery=HeldInputDelivery.OWNER)


@pytest.mark.parametrize(
    "waits",
    [
        {"pinned": True}, {"task": True}, {"items": [FIRST, STEP]}, {"items": []}, {"archive": False},
        {"state": "busy"}, {"state": "unknown"}, {"state": "error"}, {"needs_attention": True},
        {"held_inputs": [HELD]}, {"summary": TurnSummary(needs="Pick a colour")}, {"background_tasks": ["1 shell"]},
        {"fresh_start": "clearing"}, {"archived_at": START}, {"interrupted_at": START}, {"offline": True},
        {"terminal_closed": True},
        {"unsent": UnsentInput(id="u1", at=START, text="use blue")}, {"pending": PendingAction(state=AgentState.IDLE)},
    ],
    ids=lambda waits: "-".join(waits),
)  # fmt: skip
def test_one_that_works_or_waits_is_looked_at_again_later(waits: dict[str, Any]) -> None:
    assert _look() is Reminder.SAY
    assert _look(**waits) is Reminder.LATER


def test_a_task_still_queued_for_it_is_work_to_come(team: Team) -> None:
    tasks = team.app.state.team_tasks
    task, _, _ = tasks.send(team.lead_id, "lead", team.worker, "Now the cart", wait=False)
    assert not team.reminded()
    task.status = "delivered"
    tasks.repo.update(task)
    assert team.reminded()


@pytest.mark.parametrize(
    "first",
    [
        {"at": None}, {"at": START + FIRST_PROMPT + timedelta(seconds=1)}, {"at": START - timedelta(minutes=1)},
        {"text": "[muxtower message from peer (no role) · peer]\nBuild it"}, {"text": "Build it"},
    ],
    ids=["no time", "too late", "from before", "another's", "the owner's"],
)  # fmt: skip
def test_one_that_does_not_open_with_its_starters_prompt_is_never_told_of(first: dict[str, Any]) -> None:
    changed = ConversationItem.model_validate({**FIRST.model_dump(exclude={"team"}), **first})
    assert _look([changed]) is Reminder.NEVER


# --- the event goes out all the same, and the conversation is read last and seldom --------------


def _reads(team: Team, answer: Callable[[], Any] | None = None) -> list[str]:
    """What the check reads from now on."""
    reminder, asked = team.app.state.watches.reminder, []
    read = reminder.read

    def counted(sid: str, after: int, limit: int) -> Any:
        asked.append(sid)
        return answer() if answer else read(sid, after, limit)

    reminder.read = counted
    return asked


@pytest.mark.parametrize("error", [Unavailable("build-box did not answer"), RuntimeError("a bug")])
def test_a_check_that_fails_costs_only_the_reminder(team: Team, error: Exception) -> None:
    def fails() -> Any:
        raise error

    other = team.owners("other")
    team.call(team.lead, "watch_session")
    team.call(team.peer, "watch_session", other)
    _reads(team, fails)
    _hook(team.client, team.tmux, other, {"hook_event_name": "Stop", "last_assistant_message": "Other done."})
    team.turn("Built it.")
    (told,), (others,) = team.events(team.lead_id), team.events(team.peer_id)
    assert "Built it." in told and ARCHIVE_WHEN not in told
    assert "Other done." in others
    assert team.call(team.lead, "unwatch_session") == STOPPED


def test_one_the_owner_took_over_is_not_read_again(team: Team) -> None:
    team.says("Use blue instead")
    asked = _reads(team)
    team.call(team.lead, "watch_session")
    team.turn("Blue it is.")
    team.turn("Done.")
    assert len(team.events(team.lead_id)) == 2 and asked == [team.worker]


def test_the_conversation_is_read_last(team: Team) -> None:
    asked = _reads(team)
    team.app.state.directory.pin(team.worker, True)
    assert not team.reminded()
    team.app.state.directory.pin(team.worker, False)
    assert team.call(team.peer, "unwatch_session") == STOPPED
    team.by_device("input")
    assert not team.reminded()
    assert asked == []


# --- who started it ----------------------------------------------------------------------------


def test_its_starter_is_known_after_a_restart_and_once_resumed_under_its_id(
    team: Team, make_app: Callable[..., FastAPI]
) -> None:
    again = make_app().state
    again.sessions.live_of(team.worker).hook_transcript = str(team.path)
    again.monitor.tick()
    worker = again.directory.get(team.worker)
    # By its id alone: an archived starter resumed runs under the one it had (`recovery/service.py`).
    assert again.watches.reminder(team.lead_id, worker) is Reminder.SAY
    assert again.watches.reminder("another", worker) is Reminder.NEVER


@pytest.fixture
def far(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> Linked:
    """A worker on one node that a session on another ("desk~s1") started, through the hub."""
    linked = Linked(make_app, tmp_path, tmux)
    hub, starter = linked.hub.state, "desk~s1"
    hub.directory.marks.started_by_agent(linked.id, starter, "needs")
    hub.audit.record("node desk", "mcp:start_session", linked.id)
    text = f"[muxtower message from lead (no role) · {starter}]\nBuild it"
    first = ConversationItem(seq=1, at=datetime.now(UTC), kind=ConversationItemKind.PROMPT, text=text)
    said = Conversation(session_id=linked.sid, items=[first], latest_seq=1)
    linked.node.state.directory.conversation = lambda *_: said
    return linked


def _unwatch_from(far: Linked, node: str) -> str:
    params = {"tool": "unwatch_session", "arguments": {"session_id": far.id}, "session_id": "s1"}

    def asked() -> str:
        views = far.api.sessions()  # its node, linked now, reports it, with a conversation to read
        for view in views:
            view["capabilities"]["conversation"] = True
        far.hub.state.nodes.on_event(far.name, "sessions", views)
        # In a context of its own, as the hub runs it (a thread): the caller it sets goes no further.
        return contextvars.copy_context().run(_team_tool, far.hub.state.mcp, node, params)

    return str(far.over(asked))


def test_a_worker_and_a_starter_on_nodes_are_known_by_the_hubs_ids(far: Linked) -> None:
    assert _unwatch_from(far, "desk") == REMINDED
    assert [method for method, _ in far.asked] == ["conversation"]
    assert _unwatch_from(far, "attic") == STOPPED


def test_a_node_that_does_not_answer_costs_only_the_reminder(far: Linked) -> None:
    def silent(*_: Any) -> Any:
        raise Unavailable("build-box did not answer")

    far.node.state.directory.conversation = silent
    assert _unwatch_from(far, "desk") == STOPPED
    assert [method for method, _ in far.asked] == ["conversation"]


def test_one_a_trigger_or_the_owner_starts_has_no_starter(team: Team) -> None:
    by_trigger = team.app.state.mcp.session_tools.start_as(
        StartArgs(runtime="claude", cwd=str(team.tmp_path), name="nightly"), "trigger nightly"
    )
    for sid in (by_trigger, team.owners("mine")):
        assert team.app.state.directory.marks.get(sid).started_by is None
        assert team.call(team.lead, "unwatch_session", sid) == STOPPED


@pytest.mark.usefixtures("signed_in")
def test_the_concierge_is_not_reminded(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> None:
    """What it starts is the owner's."""
    app, concierge, _, worker = _hub(make_app, tmp_path, tmux)
    app.state.directory.marks.started_by_agent(worker, app.state.concierge.session_id, "needs")
    app.state.watches.reminder = lambda *_: Reminder.SAY
    client = TestClient(app)
    for tool in ("watch_session", "unwatch_session"):
        said = _text(_rpc(client, concierge, "tools/call", {"name": tool, "arguments": {"session_id": worker}}).json())
    assert said == STOPPED
