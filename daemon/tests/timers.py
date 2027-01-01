"""A hub with timers for tests: a set clock, sessions whose state a test sets, and no loop running."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import Session
from muxtower.teams.ports import Task
from muxtower.triggers.models import DeliverAction, Origin, Trigger, TriggerSpec
from muxtower.triggers.plan_store import PlanRow
from muxtower.triggers.plans import Ends, Every, RunResult, Tell, TriggerRun, When
from tests.fakes import FakeTmux
from tests.test_triggers_pipeline import Rig

NOON = datetime(2027, 1, 4, 12, tzinfo=UTC)  # a Monday
TEN = timedelta(minutes=10)


class Hub(Rig):
    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path, zone: str = "Europe/Berlin") -> None:
        super().__init__(app, tmux)
        self.folder = folder
        self.clock = NOON
        self.engine, self.store = app.state.timer_engine, app.state.triggers
        self.service.planner.setting, self.service.planner.system = lambda: zone, lambda: None
        self.seconds = 0.0
        self.engine.clock = lambda: self.seconds
        self.said: dict[str, dict[str, Any]] = {}  # what a session is told as, over what it is
        self.unlisted: set[str] = set()
        directory = app.state.directory
        find, listed = directory.find, directory.list

        def told(session: Session) -> Session:
            return session.model_copy(update={"state": AgentState.IDLE, **self.said.get(session.id, {})})

        def finds(session_id: str) -> Session | None:
            found = None if session_id in self.unlisted else find(session_id)
            return told(found) if found else None

        directory.find = finds
        directory.list = lambda *a, **k: [told(s) for s in listed(*a, **k) if s.id not in self.unlisted]

    def agent(self, name: str = "builder", role: str | None = None) -> str:
        return self.session(name, self.folder, role).id

    def says(self, session_id: str, **fields: Any) -> None:
        self.said[session_id] = fields

    def timer(self, to: str, name: str = "check-ci", /, **plan: Any) -> str:
        """The owner's, made by route."""
        plan = {"when": {"kind": "every", "seconds": 600}, **plan}
        made = self.client.post("/v1/triggers", headers=self.auth, json={
            "name": name, "instruction": "Look at the CI", "action": {"kind": "deliver", "to": to}, "plan": plan,
        })  # fmt: skip
        assert made.status_code == 201, made.text
        assert made.json()["secret"] is None
        return str(made.json()["trigger"]["id"])

    def own_timer(self, session_id: str, name: str = "own-check", when: When | None = None, **ends: Any) -> str:
        """An agent's for itself."""
        spec = TriggerSpec(name=name, instruction="Look at the CI", action=DeliverAction(to=session_id))
        row = PlanRow(
            when or Every(seconds=600), "Europe/Berlin", Ends(**ends), Tell.ALWAYS, "agent", self.clock,
            self.clock + TEN,
        )  # fmt: skip
        return str(self.store.create(spec, Origin(kind="agent", session_id=session_id), plan=row)[0].id)

    def at(self, minutes: float) -> datetime | None:
        """A round, that long after noon."""
        self.clock = NOON + timedelta(minutes=minutes)
        following: datetime | None = self.engine.round()
        return following

    def get(self, trigger_id: str) -> Trigger:
        found: Trigger = self.store.get(trigger_id)
        return found

    def runs(self, trigger_id: str) -> list[tuple[Any, ...]]:
        """Oldest first: number, state, result, reason, times."""
        return [(r.number, str(r.state), r.result and str(r.result), r.reason and str(r.reason), r.times)
                for r in reversed(self.store.runs.of(trigger_id))]  # fmt: skip

    def run(self, trigger_id: str) -> TriggerRun:
        found: TriggerRun = self.store.runs.of(trigger_id)[0]
        return found

    def held(self) -> list[Task]:
        found: list[Task] = self.app.state.team_tasks.repo.held()
        return found

    def taken(self) -> int:
        """Every task that waits was delivered; how many."""
        held = self.held()
        for task in held:
            task.status = "delivered"
            self.app.state.team_tasks.repo.update(task)
        return len(held)

    def over(self, trigger_id: str, result: RunResult = RunResult.FINISHED) -> bool:
        """Its run went in and ended."""
        self.taken()
        run = self.store.runs.open_of(trigger_id)
        assert run is not None and self.engine.end(run, result)
        return True

    def patch(self, trigger_id: str, status: int = 200, **body: Any) -> dict[str, Any]:
        said = self.client.patch(f"/v1/triggers/{trigger_id}", headers=self.auth, json=body)
        assert said.status_code == status, said.text
        answer: dict[str, Any] = said.json()
        return answer

    def press(self, trigger_id: str, status: int = 201, **body: Any) -> dict[str, Any]:
        """Run now."""
        said = self.client.post(f"/v1/triggers/{trigger_id}/run", headers=self.auth, json=body or None)
        assert said.status_code == status, said.text
        answer: dict[str, Any] = said.json()
        return answer
