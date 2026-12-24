"""An agent that ignores keys just after it draws a dialog: auto-approve waits, and looks again after its press."""

import asyncio
import hashlib
import time
from collections.abc import Callable

import pytest
from fastapi import FastAPI

from muxtower.approval import auto as auto_module
from muxtower.approval.auto import AutoApprover
from muxtower.hooks.events import HookEvent
from muxtower.infra.bus import EventBus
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
        if self.enters > self.lost and time.monotonic() - self.drawn >= self.deaf:
            self.taken += 1
            self.draw(self.then.pop(0) if self.then else WORKING)
        self.on_enter()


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

    async def run(self, done: Callable[[], bool], after: float = 0.0) -> bool:
        """The monitor and auto-approve as the daemon runs them, till `done` (and `after` seconds more)."""
        loop = asyncio.create_task(self.approver.run_loop(self.bus))
        await asyncio.sleep(0)
        end, met = time.monotonic() + 5, None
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


@pytest.mark.parametrize("lost", [1, 2])
async def test_a_lost_press_is_made_again(world: World, lost: int) -> None:
    agent = world.agent("work", lost=lost)
    agent.draw(FIRST)
    before: list[list[str]] = []
    agent.on_enter = lambda: before.append(world.audit(agent))
    assert await world.run(lambda: agent.taken == 1 and world.audit(agent) == ["approve"], after=0.3)
    assert agent.enters == lost + 1
    assert before == [[]] * (lost + 1)  # nothing is said to be approved while the dialog is up


async def test_a_dialog_that_stays_is_left_to_the_owner(world: World, caplog: pytest.LogCaptureFixture) -> None:
    agent = world.agent("work", lost=99)
    agent.draw(FIRST)
    agent.on_enter = lambda: world.bus.publish(f"attention:{agent.sid}", None)  # told of the same one meanwhile
    assert await world.run(lambda: world.audit(agent) != [], after=0.6)
    assert (agent.enters, world.audit(agent)) == (3, ["approve-gave-up"])
    assert "left to the owner" in caplog.text


async def test_the_next_dialog_right_after_is_approved_too(world: World) -> None:
    agent = world.agent("work", SECOND, deaf=0.05)
    agent.draw(FIRST)
    assert await world.run(lambda: world.audit(agent) == ["approve", "approve"], after=0.2)
    assert (agent.enters, agent.taken) == (2, 2)
    assert world.attention == [agent.sid]  # nothing told of the second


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


@pytest.mark.parametrize("when", ["before the first press", "after a lost one"])
async def test_turned_off_it_presses_no_more(world: World, when: str) -> None:
    agent = world.agent("work", lost=99)
    agent.draw(FIRST)

    off: list[bool] = []

    def turn_off() -> None:
        off.append(True)
        world.app.state.directory.local.update(agent.sid, UpdateSession(auto_approve=False))

    if when == "after a lost one":
        agent.on_enter = turn_off
        expected = 1
    else:
        real = world.approver._dialog

        def dialog(session_id: str) -> object:
            turn_off()
            return real(session_id)

        world.approver._dialog = dialog  # type: ignore[method-assign, assignment]
        expected = 0
    await world.run(lambda: bool(off), after=0.4)
    assert (agent.enters, world.audit(agent)) == (expected, [])


async def test_one_that_stays_holds_up_no_other_session(world: World) -> None:
    stuck, other = world.agent("stuck", lost=99), world.agent("other")
    stuck.draw(FIRST)
    other.draw(SECOND)
    assert await world.run(lambda: world.audit(other) == ["approve"])
    assert world.audit(stuck) == []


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
    assert agent.enters == 3


async def test_watchers_stop_with_the_daemon(world: World) -> None:
    agent = world.agent("work", lost=99)
    agent.draw(FIRST)
    assert await world.run(lambda: agent.enters == 1)  # then the loop is cancelled, as the daemon does
    assert watchers() == []
    await asyncio.sleep(0.4)
    assert (agent.enters, world.audit(agent)) == (1, [])
