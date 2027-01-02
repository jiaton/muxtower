"""Triggers kept on the hub: their specs, hashed secrets, firings and the dedupe keys seen."""

import hashlib
import hmac
import json
import secrets
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from muxtower.errors import Conflict, NotFound
from muxtower.infra.db import Database
from muxtower.sessions.models import TriggerAsk
from muxtower.triggers.causes import carry
from muxtower.triggers.models import (
    Approval,
    ApprovalState,
    Firing,
    NeedsOwner,
    Origin,
    StartAction,
    Trigger,
    TriggerPatch,
    TriggerSpec,
)
from muxtower.triggers.nets import Nets
from muxtower.triggers.plan_store import Place, PlanRow, PlanStore
from muxtower.triggers.plans import PausedBy, RunState, TriggerRun
from muxtower.triggers.run_store import RunStore
from muxtower.triggers.session_events import SessionEvents

SHOWN_FIRINGS = 50  # per trigger, in its log
KEPT_FIRINGS = 500  # per trigger, in the table (the audit log keeps them all)
NEEDS_NONE = ("agent", "concierge")  # whose timers run without the owner's approval (`plan_store.Whose`)
ARCHIVED_BY = "archived"  # who rejected an agent's trigger whose session was archived before the owner answered


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def content_hash(name: str, instruction: str | None, action: Any) -> str:
    """What an approval binds to: its name, its instruction and its action (where it goes, what it does)."""
    raw = json.dumps({"name": name, "instruction": instruction, "action": action}, sort_keys=True)
    return _hash(raw)


# What is kept as a start action's message where a timer has none (its text is its instruction). A daemon from before
# needs one in every start action: a null would cost it its whole list.
NO_MESSAGE = "(this timer's text is its instruction)"


def _content_of(spec: TriggerSpec, plan: PlanRow | None = None) -> str:
    """Of the parsed spec, never the stored JSON: a field a later version adds to an action changes nothing.
    A field added here must leave the hash of a spec without it as it was (`tests/test_timers_kept.py`): every
    approved trigger would ask again. Of a timer an agent proposed (`plan`) also when it goes off and how it ends; of
    all others nothing of the plan."""
    action = spec.action.model_dump(mode="json")
    if action.get("permission_mode") is None:
        action.pop("permission_mode", None)
    asked = plan.asked_for() if plan is not None else None
    return content_hash(spec.name, spec.instruction, action if asked is None else {**action, "plan": asked})


def _parsed(name: str, spec: dict[str, Any]) -> TriggerSpec:
    found = TriggerSpec.model_validate({**spec, "name": name})
    if isinstance(found.action, StartAction) and found.action.message == NO_MESSAGE:
        found.action.message = None
    return found


def _renamed(action: dict[str, Any], old: str, new: str) -> bool:
    """A kept action of project `old`, changed in place to `new`; whether it was one."""
    if action.get("kind") == "deliver" and "@" in action.get("to", ""):
        role, project = action["to"].rsplit("@", 1)
        if " ".join(project.split()).lower() != old.lower():
            return False
        action["to"] = f"{role}@{new}"
        return True
    if action.get("kind") == "start" and action.get("project") == old:
        action["project"] = new
        return True
    return False


def _watching(plan: PlanRow | None, was: str, now: str, project: bool) -> PlanRow | None:
    """Its plan with that session, or project, under its new name; None: it goes by none of that name."""
    if plan is None or not isinstance(plan.when, SessionEvents):
        return None
    events = plan.when
    if project:
        if events.project is None or " ".join(events.project.split()).lower() != was.lower():
            return None
        return replace(plan, when=SessionEvents(project=now, on=events.on))
    if was not in events.sessions:
        return None
    return replace(plan, when=SessionEvents(sessions=[now if s == was else s for s in events.sessions], on=events.on))


class TriggerStore:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.plans, self.runs = PlanStore(db), RunStore(db)  # timers' (migration 076)
        self.nets = Nets(db)
        self.now: Callable[[], datetime] = _now  # set by the service
        self.changed: Callable[[], object] | None = None  # set by the app: a trigger was made, changed or decided
        self._asks: dict[str, list[TriggerAsk]] | None = None  # by the session that made them; None: read again
        self._asks_gen = 0  # raised by each change: an answer read across one is not kept
        self._asks_lock = threading.Lock()  # never held while the database is read (a caller may hold its lock)

    def touched(self) -> None:
        with self._asks_lock:
            self._asks, self._asks_gen = None, self._asks_gen + 1
        if self.changed is not None:
            self.changed()

    def asks(self, session_id: str) -> list[TriggerAsk]:
        """The triggers `session_id`'s agent made that wait for the owner's approval; read once for every session
        listed, until one changes."""
        with self._asks_lock:
            found, gen = self._asks, self._asks_gen
        if found is None:
            found = {}
            for t in self.all():
                if t.origin.session_id and t.approval.state == "pending":
                    ask = TriggerAsk(id=t.id, name=t.name, instruction=t.instruction)
                    found.setdefault(t.origin.session_id, []).append(ask)
            with self._asks_lock:
                if gen == self._asks_gen:
                    self._asks = found
        return found.get(session_id, [])

    # --- triggers ------------------------------------------------------------------------------------

    def _trigger(
        self, row: Any, last: Any | None, plan: PlanRow | None = None, run: TriggerRun | None = None,
        last_run: TriggerRun | None = None,
    ) -> Trigger:  # fmt: skip
        spec = _parsed(row["name"], json.loads(row["spec"]))
        state: ApprovalState = row["approval"]
        approval = Approval(
            state=state, by=row["approval_by"],
            at=datetime.fromisoformat(row["approval_at"]) if row["approval_at"] else None,
        )  # fmt: skip
        kept, content = row["approved_hash"], _content_of(spec, plan)
        if state == "approved" and kept is not None and kept != content:
            approval = Approval(state="pending")  # changed since the owner approved it: asked again
        enabled = bool(row["enabled"])
        if plan is not None:
            # Stored pending (see `create`). One the owner rejected while an older daemon ran stays rejected.
            own = plan.whose in NEEDS_NONE and approval.state != "rejected"
            if own or (plan.when is None and approval.state == "pending"):
                approval = Approval(state="not_needed")
            enabled = enabled and plan.when is not None  # a plan not readable here does not run
        needs: NeedsOwner | None = "approval" if approval.state == "pending" else None
        if plan is not None and not enabled and plan.paused_by is PausedBy.FAILURES:
            needs = "failures"
        if plan is not None and not enabled and plan.paused_by is PausedBy.MODE:
            needs = "mode"
        if plan is not None and not enabled and plan.paused_by is PausedBy.ROUNDS:
            needs = "rounds"
        if plan is not None and not enabled and plan.paused_by is PausedBy.AWAY:
            needs = "away"
        by_events = plan is not None and isinstance(plan.when, SessionEvents)
        slowed = None
        if by_events and plan is not None and plan.ended is None and enabled:
            held = plan.hold_back or row["origin_session"] is not None  # as `holds_back`
            slowed = self.nets.shown(row["id"], self.now()) if held else None
        if plan is not None and row["origin_session"] is not None:
            plan = replace(plan, hold_back=True)
        return Trigger(
            runs_24h=self.nets.today(row["id"], self.now()) if by_events else None,
            slowed=slowed,
            needs_owner=needs,
            plan=plan.shown() if plan else None,
            paused_by=plan.paused_by if plan and not enabled else None,  # `enabled` is what counts
            run=run,
            last_run=last_run,
            id=row["id"], enabled=enabled, **{k: getattr(spec, k) for k in TriggerSpec.model_fields if k != "enabled"},
            origin=Origin(
                kind=row["origin"], session_id=row["origin_session"],
                concierge=plan is not None and plan.whose == "concierge",
            ), approval=approval, content=content,
            created_at=datetime.fromisoformat(row["created_at"]), updated_at=datetime.fromisoformat(row["updated_at"]),
            last_fired_at=datetime.fromisoformat(last["at"]) if last else None,
            last_outcome=last["outcome"] if last else None,
        )  # fmt: skip

    def _last(self, conn: Any, trigger_id: str) -> Any:
        return conn.execute(
            "SELECT at, outcome FROM trigger_firings WHERE trigger_id = ? ORDER BY id DESC LIMIT 1", (trigger_id,)
        ).fetchone()

    def all(self) -> list[Trigger]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM triggers ORDER BY name").fetchall()
            lasts = conn.execute(
                "SELECT trigger_id, at, outcome FROM trigger_firings WHERE id IN"
                " (SELECT MAX(id) FROM trigger_firings GROUP BY trigger_id)"
            ).fetchall()
            plans, ended = self.plans.all(), self.runs.lasts()
            going = {r.trigger_id: r for r in self.runs.open()}
        last = {r["trigger_id"]: r for r in lasts}
        return [
            self._trigger(r, last.get(r["id"]), plans.get(r["id"]), going.get(r["id"]), ended.get(r["id"]))
            for r in rows
        ]

    def _one(self, conn: Any, row: Any) -> Trigger:
        plan = self.plans.get(row["id"])
        run = self.runs.open_of(row["id"]) if plan else None
        ended = self.runs.last(row["id"]) if plan else None
        return self._trigger(row, self._last(conn, row["id"]), plan, run, ended)

    def get(self, trigger_id: str) -> Trigger:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM triggers WHERE id = ?", (trigger_id,)).fetchone()
            if row is None:
                raise NotFound("no such trigger")
            return self._one(conn, row)

    def by_name(self, name: str) -> Trigger:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM triggers WHERE name = ?", (name,)).fetchone()
            if row is None:
                raise NotFound(f"no trigger named {name!r}")
            return self._one(conn, row)

    @staticmethod
    def _spec(spec: TriggerSpec) -> str:
        """The fields of a spec alone, whatever else `spec` has: a plan in it a daemon from before could not read."""
        kept = spec.model_dump(mode="json", include=set(TriggerSpec.model_fields) - {"name", "enabled"})
        if kept["action"]["kind"] == "start" and kept["action"]["message"] is None:
            kept["action"]["message"] = NO_MESSAGE
        return json.dumps(kept)

    def create(
        self,
        spec: TriggerSpec,
        origin: Origin | None = None,
        approved_by: str | None = None,
        plan: PlanRow | None = None,
    ) -> tuple[Trigger, str]:
        """The new trigger and its secret, which is never kept (only its hash). The owner's (`approved_by`: the
        device) is approved as made; an agent's (`origin`) waits for the owner, pending. So is an agent's timer
        (`plan`) stored, though it needs no approval: a daemon from before, which knows no plan, would fire it on
        outside events if it were approved."""
        origin = origin or Origin()
        trigger_id, secret, now = f"trg_{secrets.token_hex(6)}", secrets.token_urlsafe(32), _now().isoformat()
        approved = approved_by is not None and origin.kind == "owner"
        with self.db.transaction() as conn:
            if conn.execute("SELECT 1 FROM triggers WHERE name = ?", (spec.name,)).fetchone():
                raise Conflict(f"a trigger is already named {spec.name!r}")
            conn.execute(
                "INSERT INTO triggers (id, name, enabled, spec, secret_hash, created_at, updated_at, origin,"
                " origin_session, approval, approval_by, approval_at, approved_hash)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (trigger_id, spec.name, int(spec.enabled), self._spec(spec), _hash(secret), now, now, origin.kind,
                 origin.session_id, "approved" if approved else "pending", approved_by if approved else None,
                 now if approved else None, _content_of(spec) if approved else None),
            )  # fmt: skip
            if plan is not None:
                self.plans.save(trigger_id, plan)
        self.touched()
        return self.get(trigger_id), secret

    def update(self, trigger_id: str, patch: TriggerPatch, owner: bool = True) -> Trigger:
        """`owner`: the owner's own change (a device), which keeps an approved trigger approved; anyone else's
        change to its name, instruction or action puts it back to pending."""
        current = self.get(trigger_id)
        data = current.model_dump(include=set(TriggerSpec.model_fields))
        for field in ("name", "enabled", "filter", "dedupe", "rate_per_hour", "action"):
            value = getattr(patch, field)
            if value is not None:
                data[field] = value
        if patch.instruction is not None:
            data["instruction"] = patch.instruction.strip() or None
        if patch.clear_dedupe:
            data["dedupe"] = None
        if patch.clear_rate:
            data["rate_per_hour"] = None
        spec = TriggerSpec.model_validate(data)
        with self.db.connect() as conn:
            taken = conn.execute("SELECT 1 FROM triggers WHERE name = ? AND id != ?", (spec.name, trigger_id))
            if taken.fetchone():
                raise Conflict(f"a trigger is already named {spec.name!r}")
            conn.execute(
                # `enabled` only when it is given: of a plan not readable here it is told as false
                "UPDATE triggers SET name = ?, enabled = COALESCE(?, enabled), spec = ?, updated_at = ? WHERE id = ?",
                (spec.name, patch.enabled, self._spec(spec), _now().isoformat(), trigger_id),
            )
            if owner and current.approval.state == "approved":
                conn.execute(
                    "UPDATE triggers SET approved_hash = ? WHERE id = ?",
                    (_content_of(spec, self.plans.get(trigger_id)), trigger_id),
                )
        self.touched()
        return self.get(trigger_id)

    def remake(self, trigger_id: str, spec: TriggerSpec, plan: PlanRow) -> Trigger:
        """An agent's timer made again under its name, ended or not: the same row, so that its runs and
        their numbers go on. Kept as a new one is (`create`): pending for a daemon from before."""
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE triggers SET enabled = 1, spec = ?, updated_at = ?, approval = 'pending', approval_by = NULL,"
                " approval_at = NULL, approved_hash = NULL WHERE id = ?",
                (self._spec(spec), _now().isoformat(), trigger_id),
            )
            self.plans.save(trigger_id, plan)
        self.touched()
        return self.get(trigger_id)

    def decide(self, trigger_id: str, state: ApprovalState, by: str, seen: str | None = None) -> Trigger:
        """The owner approves (or rejects) it as it is now: a later change by anyone else asks again. `seen`: its
        `content` as the owner saw it; changed since (Conflict), nothing is decided."""
        with self.db.transaction() as conn:  # read and decided under one lock: nothing changes it in between
            current = self.get(trigger_id)
            if current.approval.state == "not_needed":
                raise Conflict(f"{current.name} is a timer that needs no approval")
            row = self.plans.get(trigger_id)
            if row is not None and row.whose in NEEDS_NONE and state == "approved":
                # An agent's timer rejected while an older daemon ran: free again, and kept as it was made, pending.
                conn.execute(
                    "UPDATE triggers SET approval = 'pending', approval_by = NULL, approval_at = NULL,"
                    " approved_hash = NULL WHERE id = ?",
                    (trigger_id,),
                )
                if row.when is not None and row.ended is None:
                    start = _now() if isinstance(row.when, SessionEvents) else row.start  # a timer's grid stays
                    self.plans.save(trigger_id, replace(row, next_at=None, start=start))  # worked out anew, from now
                self.touched()
                return self.get(trigger_id)
            if seen is not None and seen != current.content:
                raise Conflict(f"{current.name} changed since you saw it: look at it again before you approve it")
            spec = TriggerSpec.model_validate(current.model_dump(include=set(TriggerSpec.model_fields)))
            conn.execute(
                "UPDATE triggers SET approval = ?, approval_by = ?, approval_at = ?, approved_hash = ? WHERE id = ?",
                (state, by, _now().isoformat(), _content_of(spec, row), trigger_id),
            )
        self.touched()
        return self.get(trigger_id)

    def approved_mode(self, trigger_id: str, run_id: int, content: str) -> str | None:
        """The one place that says in which permission mode a timer's run may start its session, whatever an agent may
        ask for (`SessionTools.start_approved`): read right before the start, once the run is claimed. None: not now. It
        is paused, over, not approved, or not what it was (`content`) as the run was claimed."""
        with self.db.transaction():
            try:
                trigger = self.get(trigger_id)
            except NotFound:
                return None
            plan, run = self.plans.get(trigger_id), self.runs.get(run_id)
            if not trigger.enabled or trigger.approval.state != "approved" or trigger.content != content:
                return None
            if plan is None or plan.when is None or plan.ended is not None or plan.place is not Place.NEW:
                return None
            if run is None or run.trigger_id != trigger_id or run.state is not RunState.TYPING or run.session_id:
                return None
            return trigger.action.permission_mode if isinstance(trigger.action, StartAction) else None

    def take_over(self, trigger_id: str, device: str) -> None:
        """An agent's timer the owner changed is the owner's from now on, approved as it is; which session made it
        stays known. Its plan says so next, in the caller's transaction."""
        with self.db.transaction() as conn:
            spec = TriggerSpec.model_validate(
                self.get(trigger_id).model_dump(include=set(TriggerSpec.model_fields))
            )  # fmt: skip
            conn.execute(
                "UPDATE triggers SET origin = 'owner', approval = 'approved', approval_by = ?, approval_at = ?,"
                " approved_hash = ? WHERE id = ?",
                (device, _now().isoformat(), _content_of(spec), trigger_id),
            )
        self.touched()

    def settle_archived(self, session_id: str) -> list[Trigger]:
        """Its session archived: the triggers its agent made that wait for the owner are rejected (by
        ARCHIVED_BY), so nothing asks for them any more. Approved ones stay as they are."""
        waiting = [t for t in self.all() if t.origin.session_id == session_id and t.approval.state == "pending"]
        return [self.decide(t.id, "rejected", ARCHIVED_BY) for t in waiting]

    def delete(self, trigger_id: str) -> None:
        self.get(trigger_id)
        with self.db.transaction() as conn:
            tables = (("triggers", "id"), ("trigger_firings", "trigger_id"), ("trigger_keys", "trigger_id"))
            for table, column in tables:
                conn.execute(f"DELETE FROM {table} WHERE {column} = ?", (trigger_id,))  # noqa: S608 - fixed names
            self.plans.delete(trigger_id)
            self.runs.forget(trigger_id)
        self.touched()

    def rename_project(self, old: str, new: str) -> list[str]:
        """A project renamed (`teams/renaming.py`): a trigger delivering to `role@old` delivers to `role@new`
        (the project compared as `send_task` does, without regard to case), and one starting sessions in
        `old` starts them in `new`; one that goes by what its sessions do goes by those of `new`. The names of the
        triggers changed."""
        changed: list[str] = []
        with self.db.transaction() as conn:
            plans = self.plans.all()
            for row in conn.execute("SELECT id, name, spec, approved_hash FROM triggers ORDER BY name").fetchall():
                spec = json.loads(row["spec"])
                was = _content_of(_parsed(row["name"], spec), plans.get(row["id"]))
                plan = _watching(plans.get(row["id"]), old, new, project=True)
                if not _renamed(spec.get("action") or {}, old, new) and plan is None:
                    continue
                if plan is not None:
                    self.plans.save(row["id"], plan)
                # The same target under its new name: what was approved stays approved.
                kept = row["approved_hash"]
                if kept == was:
                    kept = _content_of(_parsed(row["name"], spec), plan or plans.get(row["id"]))
                conn.execute(
                    "UPDATE triggers SET spec = ?, approved_hash = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(spec), kept, _now().isoformat(), row["id"]),
                )
                changed.append(row["name"])
        if changed:
            self.touched()
        return changed

    def reaim(self, old: str, new: str, *, typed: bool = True) -> list[Trigger]:
        """A session that goes on as another (continued in a terminal, `continuing/carry.py`; the concierge
        started again, `concierge/lifecycle.py`): the triggers its
        agent made are the new one's. Every trigger aimed at it by its id, whoever made it, delivers to the new one,
        a timer with its open run, and one that goes by what it does goes by the new one. What was approved stays
        approved (a system carry, as `rename_project`), what waits still waits. `typed` False: a run already typed
        stays with the old one, whose conversation the new one does not hold. The triggers changed."""
        moved: list[str] = []
        with self.db.transaction() as conn:
            carry(conn, old, new, same=typed)
            plans = self.plans.all()
            rows = conn.execute(
                "SELECT id, name, spec, origin, origin_session, approved_hash FROM triggers ORDER BY name"
            ).fetchall()
            for row in rows:
                spec = json.loads(row["spec"])
                action = spec.get("action") or {}
                made_it = row["origin_session"] == old
                timer = row["id"] in plans
                aimed = action.get("kind") == "deliver" and action.get("to") == old
                goes_along = (made_it and (timer or row["origin"] == "agent")) or aimed
                plan = _watching(plans.get(row["id"]), old, new, project=False)
                if not goes_along and plan is None:
                    continue
                was = _content_of(_parsed(row["name"], spec), plans.get(row["id"]))
                if aimed:
                    action["to"] = new
                if plan is not None:
                    self.plans.save(row["id"], plan)
                kept = row["approved_hash"]
                if kept == was:
                    kept = _content_of(_parsed(row["name"], spec), plan or plans.get(row["id"]))
                conn.execute(
                    "UPDATE triggers SET spec = ?, origin_session = ?, approved_hash = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(spec), new if made_it else row["origin_session"], kept, _now().isoformat(), row["id"]),
                )
                if plan is not None:
                    self.runs.events.carry(old, new)
                if goes_along:
                    self.runs.carry(row["id"], old, new, typed)
                moved.append(row["id"])
            along = self.runs.taken_along(old, new)
        if moved or along:
            self.touched()
        return [self.get(trigger_id) for trigger_id in moved]

    def rotate(self, trigger_id: str) -> str:
        self.get(trigger_id)
        secret = secrets.token_urlsafe(32)
        with self.db.connect() as conn:
            conn.execute("UPDATE triggers SET secret_hash = ?, updated_at = ? WHERE id = ?",
                         (_hash(secret), _now().isoformat(), trigger_id))  # fmt: skip
        return secret

    def secret_matches(self, trigger_id: str, secret: str) -> bool:
        """Constant-time; False for an unknown trigger too (which one exists is not told)."""
        with self.db.connect() as conn:
            row = conn.execute("SELECT secret_hash FROM triggers WHERE id = ?", (trigger_id,)).fetchone()
        return bool(row) and hmac.compare_digest(row["secret_hash"], _hash(secret))

    # --- firings and keys ----------------------------------------------------------------------------

    def record(self, firing: Firing) -> Firing:
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO trigger_firings (trigger_id, at, via, key, outcome, target, detail, bytes)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (firing.trigger_id, firing.at.isoformat(), firing.via, firing.key, firing.outcome, firing.target,
                 firing.detail, firing.bytes),
            )  # fmt: skip
            conn.execute(
                "DELETE FROM trigger_firings WHERE trigger_id = ? AND id NOT IN"
                " (SELECT id FROM trigger_firings WHERE trigger_id = ? ORDER BY id DESC LIMIT ?)",
                (firing.trigger_id, firing.trigger_id, KEPT_FIRINGS),
            )
            return firing.model_copy(update={"id": cur.lastrowid})

    def firings(self, trigger_id: str, limit: int = SHOWN_FIRINGS) -> list[Firing]:
        self.get(trigger_id)
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trigger_firings WHERE trigger_id = ? ORDER BY id DESC LIMIT ?", (trigger_id, limit)
            ).fetchall()
        return [Firing.model_validate(dict(r)) for r in rows]

    def count_since(self, trigger_id: str, since: datetime, outcomes: tuple[str, ...]) -> int:
        marks = ",".join("?" * len(outcomes))
        with self.db.connect() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS n FROM trigger_firings WHERE trigger_id = ? AND at >= ? AND outcome IN ({marks})",  # noqa: S608
                (trigger_id, since.isoformat(), *outcomes),
            ).fetchone()
        return int(row["n"])

    def targets(self, trigger_id: str, outcome: str) -> list[str]:
        """The sessions its firings with this outcome went to (or started), newest first, each once."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT target FROM trigger_firings WHERE trigger_id = ? AND outcome = ? AND target IS NOT NULL"
                " GROUP BY target ORDER BY MAX(id) DESC",
                (trigger_id, outcome),
            ).fetchall()
        return [r["target"] for r in rows]

    def seen(self, trigger_id: str, key: str, days: int) -> bool:
        """Whether the key came within `days` (keys older than that are let go). Not kept by asking: an
        event is remembered (`remember`) only once it goes on to its action."""
        now = _now()
        with self.db.connect() as conn:
            conn.execute("DELETE FROM trigger_keys WHERE trigger_id = ? AND at < ?",
                         (trigger_id, (now - timedelta(days=days)).isoformat()))  # fmt: skip
            found = conn.execute("SELECT 1 FROM trigger_keys WHERE trigger_id = ? AND key = ?", (trigger_id, key))
            return found.fetchone() is not None

    def remember(self, trigger_id: str, key: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO trigger_keys (trigger_id, key, at) VALUES (?, ?, ?)",
                (trigger_id, key, _now().isoformat()),
            )
