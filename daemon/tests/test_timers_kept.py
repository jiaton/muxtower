"""How timers are kept: a plan beside the trigger and never in its spec, runs claimed once per planned time, and what
a daemon from before timers makes of the same database. Made-up data only."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict
from muxtower.infra.db import Database
from muxtower.nodes.protocol import TIMERS_SINCE
from muxtower.teams.ports import Task
from muxtower.teams.repository import SqliteTaskRepository
from muxtower.triggers import routes, run_store
from muxtower.triggers.models import Action, DeliverAction, NotifyAction, Origin, StartAction, TriggerPatch, TriggerSpec
from muxtower.triggers.plan_store import PlanRow
from muxtower.triggers.plans import EndReason, Ends, Every, PausedBy, RunBy, RunReason, RunResult, RunState, Tell
from muxtower.triggers.run_store import RunStore
from muxtower.triggers.store import TriggerStore, _content_of
from tests.fakes import FakeTmux
from tests.test_triggers_pipeline import Rig

NOON = datetime(2027, 1, 4, 12, tzinfo=UTC)
EVERY = Every(seconds=600)


def plan(whose: str = "owner", **more: object) -> PlanRow:
    row = PlanRow(EVERY, "Europe/Berlin", Ends(runs=50), Tell.ALWAYS, whose, NOON, NOON + timedelta(minutes=10))  # type: ignore[arg-type]
    return row if not more else PlanRow(**{**row.__dict__, **more})


@pytest.fixture
def db(tmp_path: Path) -> Database:
    db = Database(tmp_path / "state.db")
    db.migrate()
    return db


@pytest.fixture
def rig(app: FastAPI, tmux: FakeTmux) -> Rig:
    return Rig(app, tmux)


@pytest.fixture
def store(db: Database) -> TriggerStore:
    return TriggerStore(db)


def owners(store: TriggerStore, name: str = "check-ci", to: str = "builder1", timer: bool = True) -> str:
    spec = TriggerSpec(name=name, instruction="Look at it", action=DeliverAction(to=to))
    return store.create(spec, None, "phone", plan() if timer else None)[0].id


def agents(store: TriggerStore, name: str = "own-check", timer: bool = True) -> str:
    spec = TriggerSpec(name=name, instruction="Look at it", action=DeliverAction(to="builder1"))
    origin = Origin(kind="agent", session_id="builder1")
    return store.create(spec, origin, plan=plan("agent") if timer else None)[0].id


# --- the two traps, and the way back ----------------------------------------------------------------------


def test_nothing_of_a_plan_is_in_the_stored_spec(db: Database, store: TriggerStore) -> None:
    """An unknown source kind there makes a daemon from before fail to list any trigger, and the sessions with it."""
    plain, timer = owners(store, "plain", timer=False), owners(store)
    store.update(timer, TriggerPatch(instruction="Look again"))
    with db.connect() as conn:
        specs = {r["id"]: json.loads(r["spec"]) for r in conn.execute("SELECT id, spec FROM triggers")}
    assert specs[timer].keys() == specs[plain].keys()
    assert specs[timer]["source"] == {"kind": "webhook"}


def test_an_agents_own_timer_is_stored_pending_and_told_as_needing_no_approval(
    db: Database, store: TriggerStore
) -> None:
    tid = agents(store)
    asks = agents(store, "outside", timer=False)
    with db.connect() as conn:
        rows = conn.execute("SELECT approval, approval_by, approved_hash FROM triggers").fetchall()
    assert [tuple(r) for r in rows] == [("pending", None, None)] * 2
    timer = store.get(tid)
    assert (timer.approval.state, timer.needs_owner) == ("not_needed", None)
    assert [a.id for a in store.asks("builder1")] == [asks]  # no card for the timer
    assert {t.name: t.needs_owner for t in store.all()} == {"own-check": None, "outside": "approval"}
    with pytest.raises(Conflict, match="needs no approval"):
        store.decide(tid, "approved", "phone")
    assert store.settle_archived("builder1")[0].id == asks


@pytest.mark.parametrize(
    ("action", "kept"),
    [
        (DeliverAction(to="buyer@acme/deals"), "a380a7ae88862a715e07eee9c61b839b559fa6cdbe7848922eaa2a79ebed60f4"),
        (StartAction(message="look"), "185a3fc029483ecdb6e086d8f095fabc01fe0bcdfa43e74cf196a976757d4006"),
        (NotifyAction(), "146c90d44b01f697207f72e9d8a7681ca1efb330ee82114e739fb0c49328f404"),
    ],
)
def test_what_an_approval_binds_to_is_hashed_as_0_1_412_did(action: Action, kept: str) -> None:
    """Worked out by 0.1.412's own code. A field added to an action must count only once it is set: in the hash of every
    spec without it, each approved trigger would ask again."""
    assert _content_of(TriggerSpec(name="check", instruction="Look at it", action=action)) == kept


def test_a_daemon_from_before_lists_them_and_only_an_agents_timer_asks(
    db: Database, store: TriggerStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    owners(store), agents(store), owners(store, "plain", timer=False)
    older = TriggerStore(db)  # as one that reads the `triggers` table alone
    monkeypatch.setattr(older.plans, "all", dict)
    monkeypatch.setattr(older.plans, "get", lambda tid: None)
    states = {t.name: t.approval.state for t in older.all()}
    assert states == {"check-ci": "approved", "own-check": "pending", "plain": "approved"}
    assert [a.name for a in older.asks("builder1")] == ["own-check"]


def test_an_agents_timer_the_owner_rejected_on_such_a_daemon_stays_rejected(db: Database, store: TriggerStore) -> None:
    tid = agents(store)
    with db.connect() as conn:
        conn.execute("UPDATE triggers SET approval = 'rejected' WHERE id = ?", (tid,))
    assert store.get(tid).approval.state == "rejected"
    with db.connect() as conn:
        conn.execute("UPDATE triggers SET approval = 'approved' WHERE id = ?", (tid,))
    assert store.get(tid).approval.state == "not_needed"


def test_triggers_from_before_stay_as_they_were(db: Database, store: TriggerStore) -> None:
    tid = owners(store, "plain", timer=False)
    with db.connect() as conn:
        conn.execute("DROP TABLE trigger_plans")
        conn.execute("DROP TABLE trigger_runs")
        conn.execute("ALTER TABLE team_tasks DROP COLUMN run_id")
        conn.execute("DELETE FROM schema_migrations WHERE version = '076_timers'")
    db.migrate()
    kept = TriggerStore(db).get(tid)
    assert kept.approval.state == "approved" and kept.plan is None and kept.run is None


# --- plans ------------------------------------------------------------------------------------------------


def test_a_plan_comes_back_as_it_was_set(store: TriggerStore) -> None:
    tid = owners(store)
    told = store.get(tid).plan
    assert told is not None and store.by_name("check-ci").plan == told == store.all()[0].plan
    assert (told.when, told.zone, told.next_at) == (EVERY, "Europe/Berlin", NOON + timedelta(minutes=10))
    store.plans.save(tid, plan(paused_by=PausedBy.FAILURES, next_at=None))
    assert (store.get(tid).needs_owner, store.get(tid).paused_by) == ("failures", "failures")
    store.plans.end(tid, NOON, EndReason.DONE)
    ended = store.get(tid)
    assert ended.plan is not None and ended.plan.ended is not None
    assert ended.plan.ended.why is EndReason.DONE and ended.plan.next_at is None and ended.needs_owner is None


def test_a_trigger_and_its_plan_are_made_together_or_not_at_all(
    store: TriggerStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store.plans, "save", full)
    with pytest.raises(OSError, match="disk full"):
        owners(store)
    assert store.all() == []  # never a timer without its plan: it would be a trigger for outside events


# --- runs -------------------------------------------------------------------------------------------------


def test_one_planned_time_is_claimed_once(db: Database) -> None:
    def claim(_: int) -> bool:
        return RunStore(db).claim("trg_1", "check-ci", RunBy.PLAN, NOON) is not None

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(claim, range(32))) == 1
    berlin = NOON.astimezone(datetime.strptime("+0100", "%z").tzinfo)
    runs = RunStore(db)
    assert runs.claim("trg_1", "check-ci", RunBy.PLAN, berlin) is None  # the same moment, said otherwise
    assert runs.claim("trg_2", "other", RunBy.PLAN, NOON) is not None
    assert runs.chain(1) == ["trg_1"]


def numbered(runs: RunStore, trigger_id: str, name: str, minute: int) -> int:
    run = runs.claim(trigger_id, name, RunBy.PLAN, NOON + timedelta(minutes=minute))
    assert run is not None
    number = runs.next_number(trigger_id, name)
    assert runs.set(run.id, [RunState.WAITING], number=number, state=RunState.QUEUED, handed_at=NOON)
    assert runs.set(run.id, [RunState.QUEUED], state=RunState.ENDED, result=RunResult.FINISHED, ended_at=NOON)
    return number


def test_a_number_is_never_given_twice_to_one_name(store: TriggerStore) -> None:
    first = owners(store)
    assert [numbered(store.runs, first, "check-ci", m) for m in range(3)] == [1, 2, 3]
    store.update(first, TriggerPatch(name="renamed"))
    assert numbered(store.runs, first, "renamed", 4) == 4  # it counts on
    store.delete(first)
    again = owners(store)
    assert store.runs.of(again) == [] and store.get(again).last_run is None  # nothing of the old one's history
    assert numbered(store.runs, again, "check-ci", 5) == 4
    assert numbered(store.runs, owners(store, "renamed"), "renamed", 5) == 5
    fresh = owners(store, "fresh-name")
    assert numbered(store.runs, fresh, "fresh-name", 5) == 1
    store.delete(again)
    store.update(fresh, TriggerPatch(name="check-ci"))  # onto a name used before: above the higher of the two
    assert numbered(store.runs, fresh, "check-ci", 6) == 5


def test_a_node_from_before_timers_is_told_of_none(rig: Rig) -> None:
    """It knows three states of approval: one `not_needed` and its whole list would fail."""
    state = rig.app.state
    agents(state.triggers), owners(state.triggers), owners(state.triggers, "plain", timer=False)

    def told(version: int) -> list[str]:
        listed = routes.answer(
            state.triggers, state.trigger_service, state.audit, {"op": "list"}, "build-box", version=version
        )
        return [t["name"] for t in listed]

    assert told(TIMERS_SINCE - 1) == ["plain"] and told(TIMERS_SINCE) == ["check-ci", "own-check", "plain"]


def test_the_newest_runs_are_kept_and_the_numbers_go_on(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_store, "KEPT_RUNS", 5)
    runs = RunStore(db)
    numbers = [numbered(runs, "trg_1", "check-ci", m) for m in range(8)]
    for m in range(10, 30):  # many skipped ones after it, each for another reason than the last
        runs.skip("trg_1", "check-ci", NOON + timedelta(minutes=m), NOON, [*RunReason][m % 2])
    assert numbers == [*range(1, 9)]
    kept = runs.of("trg_1", limit=50)
    assert len(kept) == 6 and kept[-1].number == 8
    assert runs.next_number("trg_1", "check-ci") == 9
    assert [r.id for r in runs.of("trg_1", 2, before=kept[1].id)] == [kept[2].id, kept[3].id]


def test_the_runs_of_a_session_are_those_handed_to_it_whatever_became_of_their_trigger(rig: Rig) -> None:
    store = rig.app.state.triggers
    first, second = owners(store), owners(store, "other")
    for m, tid, name in ((0, first, "check-ci"), (1, second, "other"), (2, first, "check-ci")):
        numbered(store.runs, tid, name, m)
        store.runs.set(m + 1, [RunState.ENDED], session_id="builder1" if m < 2 else "writer1")
    waits = store.runs.claim(first, "check-ci", RunBy.PLAN, NOON + timedelta(hours=1), session_id="builder1")
    assert waits is not None  # not handed over: no message of it in the conversation
    store.update(first, TriggerPatch(name="renamed", action=DeliverAction(to="writer1")))

    def told(query: str) -> list[tuple[str, int]]:
        listed = rig.client.get(f"/v1/triggers/{query}", headers=rig.auth).json()
        return [(r["name"], r["number"]) for r in listed]

    assert told("runs?session_id=builder1") == [("other", 1), ("check-ci", 1)]
    assert told("runs?session_id=builder1&before=2") == [("check-ci", 1)]
    assert told("runs?session_id=builder1&limit=1") == [("other", 1)]
    assert told(f"{first}/runs?limit=2") == [("check-ci", None), ("check-ci", 2)]
    assert told(f"{first}/runs?before=3") == [("check-ci", 1)]


def test_times_skipped_in_a_row_are_one_line(store: TriggerStore) -> None:
    tid = owners(store)
    numbered(store.runs, tid, "check-ci", 0)
    for m in (10, 20):
        store.runs.skip(tid, "check-ci", NOON + timedelta(minutes=m), NOON, RunReason.PREVIOUS)
    store.runs.skip(tid, "check-ci", NOON + timedelta(minutes=30), NOON, RunReason.HUB_OFF, times=4)
    told = [(r.result, r.reason, r.times, r.number) for r in store.runs.of(tid)]
    assert told == [("skipped", "hub_off", 4, None), ("skipped", "previous", 2, None), ("finished", None, 1, 1)]
    trigger = store.get(tid)
    assert trigger.last_run is not None and trigger.last_run.number == 1 and trigger.run is None


def test_a_run_changes_only_from_the_state_it_was_seen_in(db: Database) -> None:
    runs = RunStore(db)
    run = runs.claim("trg_1", "check-ci", RunBy.PLAN, NOON)
    assert run is not None and run.state is RunState.WAITING
    assert not runs.set(run.id, [RunState.QUEUED], state=RunState.TYPING)
    assert runs.set(run.id, [RunState.WAITING], state=RunState.QUEUED)
    assert [r.id for r in runs.open()] == [run.id] and runs.open_of("trg_1") == runs.get(run.id)


def test_a_task_keeps_the_run_it_carries(db: Database) -> None:
    repo = SqliteTaskRepository(db)
    for run_id in (7, None):
        repo.add(Task(0, NOON, None, "trigger check-ci", "builder1", "Look at it", "held", run_id=run_id))
    assert [t.run_id for t in repo.held()] == [7, None]
