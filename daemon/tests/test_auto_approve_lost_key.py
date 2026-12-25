"""An agent that ignores keys just after it draws a dialog: auto-approve waits, and presses once."""

import asyncio
import hashlib
import time
from collections.abc import Callable
from dataclasses import replace

import pytest
from fastapi import FastAPI

from muxtower.approval import auto as auto_module
from muxtower.approval.auto import AutoApprover
from muxtower.errors import Conflict
from muxtower.hooks.events import HookEvent
from muxtower.infra.bus import EventBus
from muxtower.infra.tmux import TmuxError
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.live import same_dialog
from muxtower.sessions.models import UpdateSession
from muxtower.terminal.ports import PaneRef
from tests import screens
from tests.fakes import FakeTmux
from tests.test_question_auto_approve import AS_DRAWN_NOW, GENERIC

SHIPPED_SETTLE = getattr(auto_module, "SETTLE_SECONDS", 0.0)  # as imported: tests wait less (`conftest.py`)
WORKING = "● Bash(make build)\n\n✻ Working… (3s · esc to interrupt)\n"
FIRST, SECOND = GENERIC, GENERIC.replace("notes.md", "other.md")
QUESTION = AS_DRAWN_NOW["one question, now"]


class Agent:
    """A session whose dialog takes Enter only `deaf` seconds after it is drawn, and not its first `lost` ones."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, name: str, *then: str, deaf: float = 0.0, lost: int = 0) -> None:
        self.app, self.then, self.deaf, self.lost = app, list(then), deaf, lost
        self.pane = tmux.add_pane("default", name, "claude")
        self.pane.screen = screens.IDLE_BOX
        self.drawn = 0.0
        self.enters = self.taken = 0
        self.frozen, self.unread = False, 0  # reads no keys now; those it has yet to read
        self.on_enter: Callable[[], None] = lambda: None
        app.state.monitor.tick()
        self.sid = next(r.id for r in app.state.sessions.repo.list() if r.pane.pane_id == self.pane.info.pane_id)
        app.state.directory.local.update(self.sid, UpdateSession(auto_approve=True))

    def draw(self, screen: str) -> None:
        self.pane.screen, self.drawn = screen, time.monotonic()

    def key(self, key: str) -> None:
        if key != "Enter":
            return
        self.enters += 1
        if self.frozen:
            self.unread += 1
        elif self.enters > self.lost and time.monotonic() - self.drawn >= self.deaf:
            self.taken += 1
            self.draw(self.then.pop(0) if self.then else WORKING)
        self.on_enter()

    def wake(self) -> None:
        self.frozen = False
        for _ in range(self.unread):
            self.taken += 1
            self.draw(self.then.pop(0) if self.then else WORKING)


class World:
    def __init__(self, app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app, self.tmux, self.agents = app, tmux, list[Agent]()
        self.attention: list[str] = []
        self.bus = EventBus()
        self.approver = AutoApprover(app.state.approvals, app.state.mcp.session_tools.audit)
        sent = tmux.send_key

        def send_key(pane: PaneRef, key: str) -> None:
            sent(pane, key)
            next(a for a in self.agents if a.pane.info.pane_id == pane.pane_id).key(key)

        monkeypatch.setattr(tmux, "send_key", send_key)

    def agent(self, name: str, *then: str, deaf: float = 0.0, lost: int = 0) -> Agent:
        self.agents.append(Agent(self.app, self.tmux, name, *then, deaf=deaf, lost=lost))
        return self.agents[-1]

    def audit(self, agent: Agent) -> list[str]:
        with self.app.state.sessions.repo.db.connect() as conn:
            rows = conn.execute(
                "SELECT action FROM audit_log WHERE actor = 'auto-approve' AND session_id = ? ORDER BY id", (agent.sid,)
            ).fetchall()
        return [row["action"] for row in rows]

    async def run(self, done: Callable[[], bool], after: float = 0.0, seconds: float = 5) -> bool:
        """The monitor and auto-approve as the daemon runs them, till `done` (and `after` seconds more)."""
        loop = asyncio.create_task(self.approver.run_loop(self.bus))
        await asyncio.sleep(0)
        end, met = time.monotonic() + seconds, None
        try:
            while time.monotonic() < end and (met is None or time.monotonic() < met + after):
                for sid in (await asyncio.to_thread(self.app.state.monitor.tick)).attention:
                    self.attention.append(sid)
                    self.bus.publish(f"attention:{sid}", None)
                await asyncio.sleep(0.01)
                if met is None and done():
                    met = time.monotonic()
        finally:
            loop.cancel()
            await asyncio.gather(loop, return_exceptions=True)
        return met is not None


@pytest.fixture
def world(app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch) -> World:
    for name, seconds in (("SETTLE_SECONDS", 0.1), ("CHECK_SECONDS", 0.1), ("RETRY_SECONDS", 0.02)):
        monkeypatch.setattr(auto_module, name, seconds, raising=False)
    monkeypatch.setattr(auto_module, "RETRY_FOR_SECONDS", 0.4)
    return World(app, tmux, monkeypatch)


def test_the_wait_is_longer_than_claude_code_ignores_keys() -> None:
    assert SHIPPED_SETTLE >= 2 * 0.15


async def test_a_dialog_is_pressed_once_it_takes_keys(world: World) -> None:
    agent = world.agent("work", deaf=0.05)
    agent.draw(FIRST)
    assert await world.run(lambda: world.audit(agent) == ["approve"], after=0.3)
    assert (agent.enters, agent.taken) == (1, 1)


async def test_nothing_is_said_to_be_approved_before_the_dialog_is_gone(world: World) -> None:
    agent = world.agent("work")
    agent.draw(FIRST)
    before: list[list[str]] = []
    agent.on_enter = lambda: before.append(world.audit(agent))
    assert await world.run(lambda: world.audit(agent) == ["approve"])
    assert before == [[]]


async def test_a_lost_press_is_not_made_again(world: World, caplog: pytest.LogCaptureFixture) -> None:
    agent = world.agent("work", lost=1)
    agent.draw(FIRST)
    agent.on_enter = lambda: world.bus.publish(f"attention:{agent.sid}", None)  # told of the same one meanwhile
    assert await world.run(lambda: world.audit(agent) != [], after=0.6)
    assert (agent.enters, agent.taken, world.audit(agent)) == (1, 0, ["approve-not-taken"])
    assert agent.pane.screen == FIRST and "left to the owner" in caplog.text
    assert world.app.state.sessions.live[agent.sid].effective.state == "needs_permission"  # the owner's to answer


async def test_an_agent_that_reads_nothing_for_a_while_then_gets_one_enter(world: World) -> None:
    """It takes all it was sent as it wakes: a second Enter would answer the question that comes next."""
    agent = world.agent("work", QUESTION)
    agent.draw(FIRST)
    agent.frozen = True
    asyncio.get_running_loop().call_later(3 * (auto_module.SETTLE_SECONDS + auto_module.CHECK_SECONDS), agent.wake)
    assert await world.run(lambda: agent.taken > 0, after=0.4)
    assert (agent.enters, agent.taken, agent.pane.screen) == (1, 1, QUESTION)
    assert world.audit(agent) == ["approve-not-taken"]


@pytest.mark.parametrize("how", ["no pane", "a dead pane", "tmux says nothing", "a tmux error", "a blank screen"])
async def test_a_screen_that_cannot_be_read_is_no_approval(world: World, how: str) -> None:
    agent = world.agent("work", lost=99)
    agent.draw(FIRST)
    world.app.state.monitor.tick()
    ref = PaneRef("default", agent.pane.info.pane_id)
    pressed: list[bool] = []

    def lose() -> None:
        pressed.append(True)
        if how == "no pane":
            del world.tmux.panes[(ref.socket, ref.pane_id)]
        elif how == "a dead pane":
            world.tmux.die_untold(ref)
        elif how == "a blank screen":
            agent.pane.screen = "\n\n"
        else:

            def capture(pane: PaneRef) -> None:
                if how == "a tmux error":
                    raise TmuxError("made up")

            world.approver.approvals.sessions.tmux.capture_sized = capture  # type: ignore[method-assign]

    agent.on_enter = lose
    await world.approver._approve(agent.sid)  # with no monitor beside it: that one reads the same screen
    assert pressed == [True]
    assert (agent.enters, world.audit(agent)) == (1, ["approve-unconfirmed"])


@pytest.mark.parametrize("first", ["approve-not-taken", "approve-unconfirmed"])
@pytest.mark.parametrize("then", ["told again", "a blank screen", "an idle box", "its top line cut off"])
async def test_a_dialog_once_pressed_is_never_pressed_again(world: World, first: str, then: str) -> None:
    """Its agent has still to read the first Enter: a second would answer the question that comes next."""
    agent = world.agent("work", QUESTION)
    agent.draw(FIRST)
    agent.frozen = True
    if first == "approve-unconfirmed":
        agent.on_enter = lambda: agent.draw("\n\n")
    assert await world.run(lambda: world.audit(agent) == [first])
    told = len(world.attention)
    if then in ("a blank screen", "an idle box"):
        agent.draw("\n\n" if then == "a blank screen" else screens.IDLE_BOX)
        world.app.state.monitor.tick()
    agent.draw(FIRST if then != "its top line cut off" else FIRST.split("\n", 2)[2])
    asyncio.get_running_loop().call_later(0.05, world.bus.publish, f"attention:{agent.sid}", None)
    await world.run(lambda: False, seconds=0.8)
    assert (agent.enters, world.audit(agent)) == (1, [first])
    assert (
        then in ("told again", "its top line cut off") or len(world.attention) > told
    )  # the monitor told of it once more too
    agent.wake()
    await world.run(lambda: False, seconds=0.4)
    assert (agent.enters, agent.taken, agent.pane.screen) == (1, 1, QUESTION)


async def test_another_dialog_after_one_not_taken_is_approved(world: World) -> None:
    agent = world.agent("work", lost=1)
    agent.draw(FIRST)
    assert await world.run(lambda: world.audit(agent) == ["approve-not-taken"])
    agent.draw(SECOND)
    asyncio.get_running_loop().call_later(0.05, world.bus.publish, f"attention:{agent.sid}", None)
    assert await world.run(lambda: world.audit(agent) == ["approve-not-taken", "approve"], after=0.2)
    assert (agent.enters, agent.taken) == (2, 1)


async def test_the_same_one_asked_again_after_it_was_approved_is_approved(world: World) -> None:
    agent = world.agent("work")
    for n in (1, 2):
        agent.draw(FIRST)
        assert await world.run(lambda n=n: world.audit(agent) == ["approve"] * n, after=0.1)  # type: ignore[misc]
    assert (agent.enters, agent.taken) == (2, 2)


async def test_one_refused_before_any_key_is_tried_again(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = world.agent("work")
    agent.draw(FIRST)
    approve, refused = world.app.state.approvals.approve, list[bool]()

    def not_yet(*args: object) -> object:
        if len(refused) < 2:
            refused.append(True)
            raise Conflict("the dialog is not on screen yet")
        return approve(*args)

    monkeypatch.setattr(world.app.state.approvals, "approve", not_yet)
    assert await world.run(lambda: world.audit(agent) == ["approve"])
    assert (agent.enters, len(refused)) == (1, 2)


async def test_a_press_that_fails_halfway_is_recorded_and_not_made_again(world: World) -> None:
    agent = world.agent("work", lost=99)
    agent.draw(FIRST)

    def fail() -> None:
        raise TmuxError("made up")

    agent.on_enter = fail
    assert await world.run(lambda: world.audit(agent) != [])
    asyncio.get_running_loop().call_later(0.05, world.bus.publish, f"attention:{agent.sid}", None)
    await world.run(lambda: False, seconds=0.6)
    assert (agent.enters, world.audit(agent)) == (1, ["approve-unconfirmed"])


def test_a_dialog_with_its_top_cut_off_may_be_the_one_pressed() -> None:
    dialog = load_runtimes(None)["claude-code"].classify(FIRST, width=70)
    assert dialog.asks is not None
    cut = replace(dialog, part=True, asks=("", dialog.asks[1]))
    assert not same_dialog(dialog, cut) and auto_module._may_be(dialog, cut)
    assert not auto_module._may_be(dialog, replace(cut, asks=("", "Doyouwanttoproceed?")))


def test_a_session_that_is_gone_is_no_approval(world: World) -> None:
    dialog = load_runtimes(None)["claude-code"].classify(FIRST, width=70)
    assert world.approver._stays("no-such-session", dialog) is None


def test_a_dialog_whose_other_words_change_is_not_another() -> None:
    dialog = load_runtimes(None)["claude-code"].classify(FIRST, width=70)
    assert dialog.asks is not None
    body, question = dialog.asks
    assert same_dialog(dialog, replace(dialog, asks=(body + "3s", question)))
    assert not same_dialog(dialog, replace(dialog, asks=(body, question + "x")))


async def test_the_next_dialog_right_after_is_approved_too(world: World) -> None:
    agent = world.agent("work", SECOND, deaf=0.05)
    agent.draw(FIRST)
    assert await world.run(lambda: world.audit(agent) == ["approve", "approve"], after=0.2)
    assert (agent.enters, agent.taken) == (2, 2)


async def test_many_edits_in_a_row_are_each_approved(world: World) -> None:
    edits = [GENERIC.replace("notes.md", f"file{n}.md") for n in range(4)]
    agent = world.agent("work", *edits, deaf=0.05)
    agent.draw(FIRST)
    assert await world.run(lambda: len(world.audit(agent)) == 5, after=0.2)
    assert (world.audit(agent), agent.enters, agent.taken) == (["approve"] * 5, 5, 5)


async def test_a_question_after_it_is_the_owner_s(world: World) -> None:
    agent = world.agent("work", QUESTION)
    agent.draw(FIRST)
    assert await world.run(lambda: world.audit(agent) == ["approve"], after=0.4)
    assert (agent.enters, agent.pane.screen) == (1, QUESTION)


async def test_another_dialog_while_it_waits_is_not_pressed_early(world: World) -> None:
    agent = world.agent("work", deaf=0.05)
    agent.draw(FIRST)
    looks, real = [0], world.approver._dialog

    def dialog(session_id: str) -> object:
        found = real(session_id)
        looks[0] += 1
        if looks[0] == 1:
            agent.draw(SECOND)  # right after the first look
        return found

    world.approver._dialog = dialog  # type: ignore[method-assign, assignment]
    assert await world.run(lambda: world.audit(agent) == ["approve"], after=0.2)
    assert (agent.enters, agent.taken) == (1, 1)


async def test_turned_off_while_it_waits_it_is_not_pressed(world: World) -> None:
    agent = world.agent("work")
    agent.draw(FIRST)
    real, off = world.approver._dialog, list[bool]()

    def dialog(session_id: str) -> object:
        off.append(True)
        world.app.state.directory.local.update(agent.sid, UpdateSession(auto_approve=False))
        return real(session_id)

    world.approver._dialog = dialog  # type: ignore[method-assign, assignment]
    assert await world.run(lambda: bool(off), after=0.4)
    assert (agent.enters, world.audit(agent)) == (0, [])


async def test_one_that_stays_holds_up_no_other_session(world: World) -> None:
    stuck, other = world.agent("stuck", lost=99), world.agent("other")
    lock = world.app.state.directory.input_lock
    while lock(other.sid) is lock(stuck.sid):  # one lock serves several sessions: a press then waits for the other's
        other = world.agent("other")
    stuck.draw(FIRST)
    other.draw(SECOND)
    settled: list[list[str]] = []
    other.on_enter = lambda: settled.append(world.audit(stuck))
    assert await world.run(lambda: world.audit(other) == ["approve"] and world.audit(stuck) != [])
    assert (stuck.enters, settled) == (1, [[]])  # pressed while the other's answer is still awaited
    assert world.audit(stuck) == ["approve-not-taken"]


async def test_a_hook_that_tells_before_it_is_drawn(world: World) -> None:
    agent = world.agent("work", deaf=0.05)
    sessions = world.app.state.sessions
    with sessions.repo.db.connect() as conn:
        conn.execute("UPDATE sessions SET hook_token_hash = ?", (hashlib.sha256(b"t").hexdigest(),))
    sessions.apply_hook(agent.sid, "t", HookEvent(hook_event_name="PermissionRequest", tool_name="Edit"))
    asyncio.get_running_loop().call_later(0.1, agent.draw, FIRST)
    asyncio.get_running_loop().call_later(0.02, world.bus.publish, f"attention:{agent.sid}", None)
    assert await world.run(lambda: world.audit(agent) == ["approve"], after=0.2)
    assert (agent.enters, agent.taken) == (1, 1)


def watchers() -> list[asyncio.Task[object]]:
    return [task for task in asyncio.all_tasks() if getattr(task.get_coro(), "__qualname__", "") == "AutoApprover._run"]


async def test_a_session_told_of_many_times_has_one_watcher(world: World) -> None:
    agent = world.agent("work", lost=99)
    agent.draw(FIRST)
    seen: list[int] = []

    def told() -> bool:
        for _ in range(20):
            world.bus.publish(f"attention:{agent.sid}", None)
        seen.append(len(watchers()))
        return world.audit(agent) != []

    assert await world.run(told)
    assert max(seen) == 1
    assert agent.enters == 1


async def test_watchers_stop_with_the_daemon(world: World) -> None:
    agent = world.agent("work", lost=99)
    agent.draw(FIRST)
    assert await world.run(lambda: agent.enters == 1)  # then the loop is cancelled, as the daemon does
    assert watchers() == []
    await asyncio.sleep(0.4)
    assert (agent.enters, world.audit(agent)) == (1, ["approve-unconfirmed"])  # the key it sent leaves a trace
