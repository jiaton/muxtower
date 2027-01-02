"""Work one session hands another (`send_task`): sent as a message that says who it is from, and recorded.

The receiver is named by its session id, or by a role of the sender's project (when only one session has
it). team_tasks is the queue: `send` checks the task, stores it held and wakes the delivery loop, which
alone sends (one writer, like every loop here). It goes through each receiver's held tasks in order: one
on Remote Control gets them at once (structured messages, queued by Claude Code); one in tmux too, typed
in, unless it waits on the owner (a permission prompt or a question), where typing would answer the
prompt: its tasks then wait until it stops waiting, the later behind the earlier. One whose last turn failed gets
one task once that is due (`releases.py`), typed only into an input box that is empty for certain. Nor is one typed
after text already in its input box (a draft), which it would join: it waits until the box is empty, a message of
muxtower's own left there sent first (`TerminalService._box_empty`); nor
while it starts fresh (`Session.fresh_start`): it waits for the handover to be sent; nor, for a while, to a session
just started again (`after_start`: an archived one resumed with a prompt) until it is first idle at its prompt, so
nothing is typed into an agent still loading (READY_SECONDS at most, then as any other).
A task that cannot be delivered (its receiver archived, or gone for MISSING_SECONDS: a session a source has not
listed again yet after a restart, or a node's not reported yet, is waited for) is never dropped unsaid: its sender,
when a session still there, gets a task back saying so (`bounce`, headed as muxtower's event); else the owner is
told (`undelivered`: a push, set by the app). One told so as its Enter was not taken, then sent after all, is set
delivered and whoever was told is told that too (`proved`).
Why a task waits is kept on it (`held_reason`, cleared when a send fails for another reason) and said wherever it
shows (`held_note` for agents; the app words it itself). A send that fails stays held for the next round, and a
restart goes on where it stopped. Nothing here schedules work; the record is for seeing what was asked of whom."""

import asyncio
import hashlib
import logging
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import partial
from typing import Any

from pydantic import ValidationError

from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.errors import (
    NOT_SEEN,
    Conflict,
    Invalid,
    MaybeTyped,
    NotFound,
    TooLarge,
    box_in_shell,
    box_not_known,
    box_taken,
    input_disabled,
    nothing_typed,
)
from muxtower.infra.bus import EventBus
from muxtower.runtimes.errors import OWNERS, SAID, ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.directory import SessionDirectory, by_remote_control
from muxtower.sessions.failures import goes_on_soon, limit_said, prompt_digest
from muxtower.sessions.models import Session
from muxtower.sessions.unseen import Unseen
from muxtower.teams.heads import (
    EVENT,
    TASK,
    device_label,
    head_label,
    names_sender,
    session_label,
    strip_brought,
)  # fmt: skip
from muxtower.teams.ports import CauseMarks, HeldReason, RunMarks, Task, TaskRepository
from muxtower.teams.releases import Releases
from muxtower.teams.service import Member, TeamService
from muxtower.terminal.models import HeadedInput, Sender

logger = logging.getLogger("muxtower.teams")

PREFIX = TASK
TEXT_CHARS = 20000
CONCIERGE = "concierge"  # the `to` that reaches the concierge, whatever it is named
RETRY_SECONDS = 30.0  # held tasks are tried again this often, besides on a new task and every change of state
MISSING_SECONDS = 120.0  # a receiver not found is waited for this long before its task is undeliverable
RAISED_SECONDS = 120.0  # a task whose delivery raises before anything is typed is tried again for this long
EXCERPT_CHARS = 200  # how much of a task not delivered is quoted back
BOUNCE_LABEL = "muxtower event"  # who a task back about one not delivered is from (`bounce`)
WAITS = frozenset({  # still held (`_send`)
    "waiting", "box_taken", "box_in_shell", "input_disabled", "box_not_known", "failed",
})  # fmt: skip
READY_SECONDS = 120.0  # how long a session just started again is waited for to be idle (`after_start`)


def label(sender: Member | None, device: str) -> str:
    if sender is None:
        return device_label(device)
    return session_label(sender.session.name, sender.role, sender.session.id)


def box_note(name: str, receiver: Session | None) -> str:
    """A task held as its receiver's input box holds text; the cause said when it is a message not sent."""
    if receiver is not None and receiver.unsent is not None:
        return (
            f"{name}'s input box holds a message typed but not sent (its Enter was not taken): it gets the task "
            "once that is sent or the box is cleared"
        )
    return f"{name}'s input box holds text (a draft or a message not sent): it gets the task once the box is empty"


def shell_note(name: str) -> str:
    return (
        f"{name}'s input box is in shell mode, where the task would run as a command: it gets the task once shell mode "
        "is left there and the box is empty"
    )


def disabled_note(name: str) -> str:
    return (
        f"{name}'s input box takes no messages now (its terminal shows a sub-agent, or something to answer or wait "
        "for): it gets the task once the box takes them again"
    )


def unseen_note(name: str) -> str:
    return f"{name}: {NOT_SEEN}. It gets the task by itself once the box shows, empty"


def held_note(task: Task, receiver: Session | None) -> str | None:
    """Why a held task waits, said for whoever reads the task list (`send_task`, `my_team`, the app)."""
    if task.status != "held" or task.held_reason is None:
        return None
    name = receiver.name if receiver else task.to_id
    if task.held_reason == HeldReason.INPUT_BOX:
        return box_note(name, receiver)
    if task.held_reason == HeldReason.INPUT_BOX_SHELL:
        return shell_note(name)
    if task.held_reason == HeldReason.INPUT_DISABLED:
        return disabled_note(name)
    if task.held_reason == HeldReason.INPUT_BOX_NOT_KNOWN:
        return unseen_note(name)
    if task.held_reason == HeldReason.PROMPT:
        return f"{name} is waiting on the owner (a prompt): it gets the task as soon as that is answered"
    if task.held_reason == HeldReason.ERROR:
        error = receiver.pending.error if receiver and receiver.pending else None
        if receiver is not None and goes_on_soon(receiver):
            return f"{name}'s last turn failed ({limit_said(receiver)}): it gets the task after that"
        if error is None or error.kind not in OWNERS:
            why = f" ({SAID[error.kind]})" if error else ""
            return f"{name}'s last turn failed{why}: it gets the task once that has passed"
        do = "sign in there" if error.kind == ErrorKind.LOGIN_REQUIRED else "change that"
        return f"{name}'s last turn failed: {SAID[error.kind]}. The owner has to {do}, or press Try again in the app"
    if task.held_reason == HeldReason.FRESH_START:
        return f"{name} is starting a fresh conversation: it gets the task after it is told its role again"
    return None


def excerpt(text: str) -> str:
    said = " ".join(text.split())
    return said if len(said) <= EXCERPT_CHARS else said[: EXCERPT_CHARS - 1] + "…"


def undelivered_text(task: Task, why: str) -> tuple[str, str]:
    """The owner's push about a task not delivered (`TaskService.undelivered`): its title and body."""
    return f"Task not delivered to {task.to_id}", f"{why}. From {task.from_label}: {excerpt(task.text)}"


def corrected_text(task: Task) -> tuple[str, str]:
    """The owner's push once a task said not delivered went (`TaskService.corrected`)."""
    return f"Task delivered to {task.to_id} after all", f"From {task.from_label}: {excerpt(task.text)}"


def waiting_text(session_id: str) -> tuple[str, str]:
    """The owner's push about what waits for a session whose input box is not seen (`sessions/unseen.py`)."""
    return f"Messages for {session_id} wait", f"{NOT_SEEN[0].upper()}{NOT_SEEN[1:]}. They go once it shows, empty."


def stuck_text(session_id: str) -> tuple[str, str]:
    """The owner's push about a message in an input box that no Enter sends (`SubmitChecks.stuck`)."""
    said = "A message muxtower typed may still be in it, not sent: send or clear it in its terminal. Its tasks wait."
    return f"{session_id}'s input box is stuck", said


def unsure_text(task: Task) -> tuple[str, str]:
    """The owner's push about a task of which nobody knows whether it went in (`TaskService.unsure`)."""
    said = f"Look there before you send it again. From {task.from_label}: {excerpt(task.text)}"
    return f"Not known whether a task reached {task.to_id}", said


def task_key(task: Task) -> str:
    """This very task's, to this receiver, wherever it is typed (`sessions/typed_keys.py`). Not by its id alone: a
    database put back from a copy gives an id again, to another task."""
    return hashlib.sha256(f"{task.id}\n{task.at.isoformat()}\n{task.to_id}".encode()).hexdigest()


def from_owner(task: Task) -> bool:
    """Sent by a device (the owner's app or glasses), not by a session, a trigger, the Inbox, muxtower, or the
    `muxtower` command (`mcp/caller.py` `cli`: an agent can use it). A device's name is its own, so
    the command's label is no other device's (`TokenService.create` refuses a name taken)."""
    return task.from_id is None and names_sender(task.from_label) and task.from_label != device_label(CLI_TOKEN_NAME)


def typed(task: Task) -> str:
    """The task as it is typed into its receiver. A text that opens with the label a caller gave (a trigger's
    "[trigger <name>] external event data …") says who it is from already: not said twice. Never a session's or a
    device's label: their tasks always go headed, or one could leave its head off by opening with its own label."""
    given = task.from_id is None and not names_sender(task.from_label)
    said = given and task.text.startswith(f"[{head_label(task.from_label)}]")  # as its head would say it
    return task.text if said else f"{PREFIX} {head_label(task.from_label)}] {task.text}"


class Tried:
    """Whether a guarded step came through (`TaskService._guard`)."""

    done = False


class TaskService:
    def __init__(self, teams: TeamService, directory: SessionDirectory, repo: TaskRepository) -> None:
        self.teams = teams
        self.directory = directory
        self.repo = repo
        self.answer_seconds: float | None = None  # set by a test; else `answer_wait`
        self.releases = Releases(repo)  # of tasks to a session whose last turn failed
        self.others: list[Callable[[str], bool]] = []  # whether something else waits to be told to it (watch events)
        self._proved: list[str] = []  # messages sent after all, by id: settled by the loop
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._answers: dict[int, Future[str]] = {}  # what became of a task its sender waits on
        self._lock = threading.Lock()
        self._loading: dict[str, float] = {}  # a session just started again → until when it is waited for
        self._went = 0  # the last task whose text may have gone in, by its id: the delivery loop's, as is the next
        self._broke: dict[int, str] = {}  # a task whose delivery raised, not ended yet → how far it had come
        self._raised: dict[int, float] = {}  # a task whose delivery raised with nothing typed → since when
        self._faults: set[str] = set()  # what raised when it was last tried, logged then (`_guard`)
        self._missing: dict[int, float] = {}  # a task whose receiver is not found → since when (in memory)
        # The owner told of a task not delivered whose sender cannot be (a device, a trigger, the Inbox, a session
        # gone): (the task, why). Set by the app (a push); unset: logged only.
        self.undelivered: Callable[[Task, str], None] = lambda task, why: None
        self.unsure: Callable[[Task], None] = lambda task: None  # likewise, of one that may have gone (`_not_known`)
        self.unseen = Unseen(lambda: self.clock())  # tasks that wait for an input box that is not seen, by their id
        self.waiting: Callable[[Task], None] = lambda task: None  # the owner told of one of theirs (set by the app)
        self.clock: Callable[[], float] = time.monotonic
        # The owner told that a task said not delivered went after all (set by the app: a push).
        self.corrected: Callable[[Task], None] = lambda task: None
        self.runs: RunMarks | None = None  # timers' runs on their way in: set by the app
        self.causes: CauseMarks | None = None  # which triggers led to a task: set by the app
        self.changed: Callable[[], None] = lambda: None  # a task added, or what became of one: set by the app

    def answer_wait(self) -> float:
        """How long `send` waits for the loop to say what became of its task: past the longest wait for a typed
        message's verdict, so one that goes is said delivered, not queued. A loop busy with others can take longer."""
        return self.directory.longest_verdict() if self.answer_seconds is None else self.answer_seconds

    def proved(self, typed_id: str) -> None:
        """From any thread, never blocking: a message told as not sent went after all. The loop sets its task right."""
        with self._lock:
            self._proved.append(typed_id)
        self.wake()

    def _set_right(self) -> None:
        with self._lock:
            proved, self._proved = self._proved, []
        for typed_id in proved:
            with self._guard(f"message {typed_id}, sent after all") as tried:
                self._set_one_right(typed_id)
            if not tried.done:
                with self._lock:
                    self._proved.append(typed_id)  # its proof comes once: looked at again at the next round

    def _set_one_right(self, typed_id: str) -> None:
        task = self.repo.undelivered_as(typed_id)
        if task is None:
            return  # the owner's, an agent's message: no task
        task.status, task.delivered_at, task.typed_id = "delivered", datetime.now(UTC), None
        self.repo.update(task)
        if self.runs is not None and task.run_id is not None:
            self.runs.going(task.run_id)
        self._came(task, None)
        logger.info("task %s to %s delivered after all", task.id, task.to_id)
        told = f"Your task {task.id} to {task.to_id}, said not delivered, was sent after all: do not send it again."
        self._say(task, told, partial(self.corrected, task))
        self.changed()

    def _say(self, task: Task, told: str, owner: Callable[[], None]) -> None:
        """About a task: `told` to its sender, a session still there (a task back), else the owner is."""
        sender = self.directory.find(task.from_id) if task.from_id else None
        try:
            if sender is not None and not sender.archived_at and sender.id != task.to_id:
                self.bounce(sender.id, told)
            else:
                owner()
        except Exception:  # noqa: BLE001 - the loop must go on; the task's status says it
            logger.exception("could not tell anyone what became of task %s", task.id)

    def after_start(self, session_id: str, seconds: float = READY_SECONDS) -> None:
        """Its agent was just started (again): its tasks wait until it is first idle, `seconds` at most. Kept in
        memory only: after a restart its tasks go as any other's."""
        with self._lock:
            self._loading[session_id] = self.clock() + seconds

    def _still_loading(self, session: Session) -> bool:
        with self._lock:
            until = self._loading.get(session.id)
            if until is None:
                return False
            if session.state == AgentState.IDLE or self.clock() >= until:
                del self._loading[session.id]
                return False
            return True

    def receiver(self, to: str, sender: Member | None, members: list[Member] | None = None) -> Member:
        """Blocking. A session id; else `role@project` (split at the last @, both without regard to case); else
        a role among the sender's project (every project's, for a device). A role with an @ in it, whose last
        part names no project, is still found in the sender's own. `concierge`: the concierge, as its service
        records its session (on a node: the hub's, which answers its sessions' tasks), never a session by name
        or role. `members`: every session's, where the caller has read them already (for many targets at once)."""
        if " ".join(to.split()).lower() == CONCIERGE:
            concierge = self.directory.find(self.directory.concierge_id) if self.directory.concierge_id else None
            if concierge is None:
                raise NotFound("no concierge is running")
            return self.teams.member(concierge)
        if listed := next((m for m in members or () if m.session.id == to), None):
            return listed
        if session := self.directory.find(to):
            return self.teams.member(session)
        everyone = self.teams.members() if members is None else members
        role, at, named = to.rpartition("@")
        projects = {m.project.lower(): m.project for m in everyone}
        project = projects.get(" ".join(named.split()).lower()) if at else None
        if at and project is None and not any(" ".join(to.split()).lower() == (m.role or "").lower() for m in everyone):
            raise NotFound(
                f"no project {named.strip()!r}: projects are {', '.join(sorted(projects.values())) or 'none yet'}"
            )
        if project is None:
            role = to
        wanted = " ".join(role.split()).lower()
        members = [m for m in everyone if (project is not None and m.project == project) or (
            project is None and (sender is None or m.project == sender.project))]  # fmt: skip
        members = [m for m in members if sender is None or m.session.id != sender.session.id]
        found = [m for m in members if (m.role or "").lower() == wanted]
        if len(found) == 1:
            return found[0]
        where = f"project {project}" if project else (f"project {sender.project}" if sender else "any project")
        if found:
            options = "; ".join(f"{m.session.id} ({m.session.name}, {m.session.state.value})" for m in found)
            raise Conflict(f"{len(found)} sessions have role {role.strip()!r} in {where}: send to one of {options}")
        roles = sorted({m.role for m in members if m.role})
        known = f"roles there: {', '.join(roles)}" if roles else "nobody there has a role yet"
        raise NotFound(f"no session {to!r} and no role {role.strip()!r} in {where} ({known})")

    def send(
        self, sender_id: str | None, device: str, to: str, text: str, from_label: str | None = None, wait: bool = True
    ) -> tuple[Task, Member, str]:
        """Blocking. Queues the task for the delivery loop and waits a moment for what became of it:
        delivered, waiting (the receiver waits on the owner), undeliverable, or queued (not yet known).
        `from_label`: who it is from, said as given (a trigger), instead of the sender's or device's. `wait`
        false: queued, without waiting (a caller that may be on the event loop the delivery loop runs on)."""
        # A head the text brings is not believed: the real one goes first (a trigger's own, which it opens with, kept).
        given = from_label if from_label and not names_sender(from_label) else None
        body = strip_brought(text.strip(), given).strip()
        if not body:
            raise Invalid("a task needs some text")
        if len(body) > TEXT_CHARS:
            raise Invalid(f"a task is at most {TEXT_CHARS} characters")
        sender = self.teams.find(sender_id) if sender_id else None
        receiver = self.receiver(to, sender)
        if sender and receiver.session.id == sender.session.id:
            raise Invalid("that is you")
        frm = from_label or label(sender, device)
        task = Task(0, datetime.now(UTC), sender_id, frm, receiver.session.id, body, "held")
        if self.causes is not None and sender_id is not None:
            task.chain = self.causes.of(sender_id)
        if not from_owner(task):  # refused at once, told to the caller (`sessions/shell_prefix.py`)
            self.directory.refuse_unowned_text(receiver.session, typed(task))
        answer: Future[str] = Future()
        with self._lock:
            self.repo.add(task)
            self._answers[task.id] = answer
        self.changed()
        try:
            if not self.wake() or not wait:
                return task, receiver, "queued"  # no loop runs (yet): it sends once one does
            return task, receiver, answer.result(self.answer_wait())
        except FutureTimeout:
            return task, receiver, "queued"
        finally:
            with self._lock:
                self._answers.pop(task.id, None)

    def check_run(self, session: Session, text: str, from_label: str) -> None:
        """Conflict when this could not be handed to it (`refuse_unowned_text`): asked before `add_run`."""
        self.directory.refuse_unowned_text(
            session, typed(Task(0, datetime.now(UTC), None, from_label, session.id, text, "held"))
        )

    def add_run(self, session_id: str, text: str, from_label: str, run_id: int) -> None:
        """A timer's run (`triggers/engine.py`) among its tasks, in the caller's transaction: no lock of this service
        is taken. Then `wake`."""
        self.repo.add(Task(0, datetime.now(UTC), None, from_label, session_id, text, "held", run_id=run_id))

    def wake(self) -> bool:
        """From any thread: the delivery loop goes through the queue now. False while none runs."""
        if self._loop is None or self._wake is None:
            return False
        self._loop.call_soon_threadsafe(self._wake.set)
        return True

    def deliver(self) -> None:
        """Blocking; the delivery loop's only, which alone sends. Each receiver's held tasks in order: one
        that cannot go now (its receiver waits on the owner, or the send failed) keeps the later ones back."""
        self._set_right()
        with self._guard("the sessions whose last turn failed"):
            self.releases.look(self.directory.find)
        with self._guard("the tasks whose turn failed"):
            self._tell_failed()
        queues: dict[str, list[Task]] = defaultdict(list)
        for task in self.repo.held():
            queues[task.to_id].append(task)
        for to_id, queue in queues.items():
            with self._guard(f"what is held for {to_id}"):  # it waits for the next round, the others' go now
                self._deliver_to(self.directory.find(to_id), queue)

    @contextmanager
    def _guard(self, what: str) -> Iterator[Tried]:
        """One step of a round: what raises in it ends this step alone, and is logged once while it goes on."""
        tried = Tried()
        try:
            yield tried
        except Exception:
            if what not in self._faults:
                logger.exception("could not look after %s", what)
            self._faults.add(what)
        else:
            self._faults.discard(what)
            tried.done = True

    def _deliver_to(self, session: Session | None, queue: list[Task]) -> None:
        for at, task in enumerate(queue):
            outcome = self._deliver_one(task, session)
            self._answer(task.id, outcome)
            if outcome == "box_not_known":
                for behind in queue[at:]:
                    self._tell_unseen(behind, session)
            elif outcome in WAITS:
                for behind in queue[at + 1 :]:  # they waited for the box: it is something else now
                    if behind.held_reason == HeldReason.INPUT_BOX_NOT_KNOWN:
                        self._held(behind, None)
            if outcome in WAITS:
                break  # the rest of this receiver's queue waits behind it

    def _deliver_one(self, task: Task, session: Session | None) -> str:
        """As `_send`. What raises on the way never leaves it: with nothing typed the task waits, for a while
        (`_may_pass`); else, or after that, it is ended and its sender told, as tried again it could be typed twice."""
        if task.id not in self._broke:
            try:
                if task.id in self._raised and self.runs is not None and task.run_id is not None:
                    self.runs.not_typed(task.run_id)  # if that could not be written down as it raised
                outcome = self._send(task, session) if task.run_id is None else self._send_run(task, session)
                self._raised.pop(task.id, None)
                return outcome
            except Exception as exc:
                how = "delivered" if task.status == "delivered" else "typed" if self._went == task.id else "not typed"
                if how == "not typed" and self._may_pass(task, exc):
                    return "failed"
                logger.exception("task %s to %s: its delivery failed", task.id, task.to_id)
            self._broke[task.id] = how
        outcome = self._end_broken(task, self._broke[task.id])  # raising too: ended at a later round, not typed again
        del self._broke[task.id]
        return outcome

    def _may_pass(self, task: Task, exc: Exception) -> bool:
        """Of a raise with nothing typed (a database locked for a moment): whether the task is tried again. Counted in
        time, not in rounds: one runs at every change of any session. Never for a text that cannot be typed."""
        if isinstance(exc, ValidationError | TooLarge):
            return False
        if task.id not in self._raised:
            self._raised[task.id] = self.clock()
            logger.warning("task %s to %s: tried again, it raised: %r", task.id, task.to_id, exc, exc_info=exc)
        if self.runs is not None and task.run_id is not None:  # else it would be looked for, and called not known
            self.runs.not_typed(task.run_id)
        if self.clock() - self._raised[task.id] < RAISED_SECONDS:
            return True
        del self._raised[task.id]
        return False

    def _end_broken(self, task: Task, how: str) -> str:
        """`how` far it had come: delivered (only the note of it was not kept), typed (it may have gone in) or not."""
        marks, run_id = (self.runs if task.run_id is not None else None), task.run_id or 0
        if how == "delivered":
            task.status, task.held_reason = "delivered", None
            task.delivered_at = task.delivered_at or datetime.now(UTC)
            task.prompt = prompt_digest(typed(task))
            self.repo.update(task)
            if marks is not None:
                marks.going(run_id)
            self.changed()
            return "delivered"
        if how == "typed":
            if marks is not None:  # looked for in its session, never typed again
                return self._dropped(task)
            why = "something went wrong in muxtower as it was typed (its log says what)"
            return self._undeliverable(
                task, why, " It may have come all the same: look there before you send it again."
            )
        why = "something went wrong in muxtower before it was typed (its log says what)"
        return self._refused(task, why)

    def _refused(self, task: Task, why: str) -> str:
        """It can never go into this session: its run ends with that, and it is said."""
        if self.runs is not None and task.run_id is not None and not self.runs.refused(task, why):
            return self._dropped(task)
        return self._undeliverable(task, why)

    def _tell_unseen(self, task: Task, session: Session | None) -> None:
        """A task that waits, or waits behind one that does, for an input box that is not seen: its sender is told
        once, after a while (`Unseen`). Not that it failed: it is still held, and goes by itself."""
        self._held(task, HeldReason.INPUT_BOX_NOT_KNOWN)
        if self.unseen.due(str(task.id)):
            name = f"{session.name} ({session.id})" if session else task.to_id
            told = f"Your task {task.id} to {name} waits. {unseen_note(session.name if session else task.to_id)}."
            self._say(task, f"{told} Do not send it again.", partial(self.waiting, task))

    def _send_run(self, task: Task, session: Session | None) -> str:
        """A task that carries a timer's run (`RunMarks`), never typed twice. As `_send`; given_back: its session is
        archived or gone, and it waits for one beside the queue again."""
        runs, run_id = self.runs, task.run_id
        assert runs is not None and run_id is not None, "a run's task is delivered only where timers are kept"
        if session is None or session.archived_at:
            return "given_back" if runs.back(task) else self._dropped(task)
        try:
            return self._send(task, session)
        finally:
            runs.landed(run_id)

    def _dropped(self, task: Task) -> str:
        """A run's task that is not typed (again), unsaid: what became of the run says it. One that stands for another
        session by now (its session went on as it) is that one's, and stays."""
        self.repo.end_held(task)
        self.changed()
        return "undeliverable"

    def _send(self, task: Task, session: Session | None) -> str:
        """Blocking. delivered, undeliverable, waiting (on the owner), box_taken (its input box holds text),
        box_in_shell (it is in shell mode), input_disabled (it takes no message now), box_not_known (the box is not
        seen) or failed: the last six, it stays held."""
        if session is None:
            since = self._missing.setdefault(task.id, self.clock())
            if self.clock() - since < MISSING_SECONDS:  # not listed (yet, again): its source may be catching up
                self._held(task, None)
                return "failed"
            return self._undeliverable(task, f"{task.to_id} is gone")
        self._missing.pop(task.id, None)
        if session.archived_at:
            return self._undeliverable(task, f"{session.name} ({session.id}) is archived")
        message = typed(task)
        if not from_owner(task):  # checked again as it goes in: a task held from before the check, a bounce
            try:
                self.directory.refuse_unowned_text(session, message)
            except Conflict as exc:
                return self._refused(task, str(exc).rstrip("."))
        if session.fresh_start is not None:  # nothing comes between its clear and its handover
            self._held(task, HeldReason.FRESH_START)
            return "waiting"
        if self._still_loading(session):  # typed now, it could land in an agent not yet drawn
            self._held(task, None)
            return "waiting"
        failed = session.state == AgentState.ERROR
        mark = self.directory.typed_mark()
        body = HeadedInput(text=message, enter=True, after_error=failed)

        def send() -> bool:
            if by_remote_control(session):
                self.directory.send_input(session.id, body, sender=Sender.TEAM)
                return True
            return self.directory.send_if_no_dialog(session.id, body, key=task_key(task))

        marks = self.runs if task.run_id is not None else None
        run_id = task.run_id or 0
        if marks is not None and not marks.typing(task):
            return self._dropped(task)
        try:
            if not (self.releases.through(session, send) if failed else send()):
                if marks is not None:
                    marks.not_typed(run_id)
                self._held(task, HeldReason.ERROR if failed else HeldReason.PROMPT)
                return "waiting"
            self._went = task.id
        except Exception as exc:  # noqa: BLE001 - held, and tried again: the loop must go on
            if not nothing_typed(exc):
                self._went = task.id
                self._came(task, session)  # it may have gone in
            if marks is not None:
                if not nothing_typed(exc):  # it may have gone in: looked for, never typed again
                    logger.warning("task %s to %s: not known whether it was typed: %s", task.id, session.id, exc)
                    return self._dropped(task)
                marks.not_typed(run_id)
            if isinstance(exc, MaybeTyped):
                return self._not_known(task, session)
            if isinstance(exc, TooLarge):  # its node runs an older muxtower: it would wait, and all behind it
                return self._refused(task, str(exc))
            if box_in_shell(exc):
                self._held(task, HeldReason.INPUT_BOX_SHELL)
                return "box_in_shell"
            if box_taken(exc):
                self._held(task, HeldReason.INPUT_BOX)
                return "box_taken"
            if input_disabled(exc):
                self._held(task, HeldReason.INPUT_DISABLED)
                return "input_disabled"
            if box_not_known(exc):
                self._held(task, HeldReason.INPUT_BOX_NOT_KNOWN)
                return "box_not_known"
            logger.warning("task %s to %s not delivered yet: %s", task.id, session.id, exc)
            self._held(task, None)  # the box (or a prompt) was not what held it this time: nothing known now
            return "failed"
        if not by_remote_control(session) and self.directory.sent_after(session.id, mark) is False:
            # Not typed again: once it is sent from the box, a second copy would go too.
            task.typed_id = self.directory.typed_id(session.id)
            return self._undeliverable(
                task,
                f"it was typed into {session.name}'s input box, but its Enter was not taken: it waits there unsent",
                " Do not send it again: muxtower presses Enter on it again before the next message, the owner can "
                "send it too, and you are told if it goes.",
            )
        self.unseen.look(str(task.id), seen=True)
        task.status, task.delivered_at, task.held_reason = "delivered", datetime.now(UTC), None
        task.prompt = prompt_digest(message)
        error = session.pending.error if failed and session.pending else None
        task.failed_before = error.since if error else None
        self.repo.update(task)
        if marks is not None:
            marks.going(run_id)
        self._came(task, session)
        self.changed()
        return "delivered"

    def _came(self, task: Task, session: Session | None) -> None:
        if self.causes is not None:
            self.causes.came(task, session)

    def _tell_failed(self) -> None:
        """A task's sender, once, when the turn it started failed: known by its very prompt, so never claimed of
        another's, nor where its machine cannot say whose turn it was. It is not sent again."""
        if not (last := self.repo.last_delivered()):
            return
        sessions = {s.id: s for s in self.directory.list()}
        for task in last:
            with self._guard(f"the turn of task {task.id}"):
                self._tell_turn_failed(task, sessions.get(task.to_id))

    def _tell_turn_failed(self, task: Task, session: Session | None) -> None:
        error = session.pending.error if session and session.pending else None
        if session is None or session.state != AgentState.ERROR or error is None or error.prompt != task.prompt:
            return
        if error.since == task.failed_before:
            return  # the failure it was sent after: the same words, sent before. By one clock, its machine's
        if not self.directory.limit_read(session):
            return  # whether its agent goes on by itself is known in a moment
        task.failed = error.kind.value
        self.repo.update(task)
        told = f"Your task {task.id} reached {session.name}, but its turn failed: {SAID[error.kind]}."
        said = session.pending.detail if session.pending else None
        then = " It is not sent again by itself: send it again once that has passed."
        if goes_on_soon(session):
            told = f"Your task {task.id} reached {session.name}, but its turn stopped: {limit_said(session)}."
            then = (
                " It should go on with it by itself then: do not send it again now. You are not told if it does "
                "not: look at it ten minutes after that time, and send it again only if it has not gone on."
            )
        self._say(task, told + (f" It said: {excerpt(said)}" if said else "") + then, lambda: None)

    def retry(self, session_id: str) -> bool:
        """Blocking. The owner's Try again on a session whose last turn failed: the first of what is held for it goes
        now, one however often it is asked. False when nothing is held."""
        session = self.directory.get(session_id)
        if session.state != AgentState.ERROR:
            raise Conflict("its last turn did not fail")
        if not any(t.to_id == session.id for t in self.repo.held()) and not any(w(session.id) for w in self.others):
            return False
        if not self.releases.ask(session):
            raise Conflict("its machine's muxtower is too old to try again from here: update it")
        self.wake()
        self.changed()  # the others that send look again
        return True

    def _not_known(self, task: Task, session: Session) -> str:
        """Typed before, as far as anyone knows, by a daemon that stopped on the way: ended, and never typed again."""
        self._missing.pop(task.id, None)
        self.unseen.look(str(task.id), seen=True)
        task.status = "undeliverable"
        self.repo.update(task)
        logger.warning("task %s to %s: not known whether it was typed", task.id, task.to_id)
        name = f"{session.name} ({session.id})"
        told = f"It is not known whether your task {task.id} reached {name}: look at {session.name} before you send it "
        self._say(task, f"{told}again. It said: {excerpt(task.text)}", partial(self.unsure, task))
        self.changed()
        return "not_known"

    def _undeliverable(self, task: Task, why: str, then: str = "") -> str:
        """Marked so, and said: to its sender, a session still there (a task back), else to the owner. `then`:
        what the sender should do about it, said after the task's words."""
        self._missing.pop(task.id, None)
        self.unseen.look(str(task.id), seen=True)
        said = excerpt(task.text)
        task.status = "undeliverable"
        self.repo.update(task)
        logger.warning("task %s to %s undeliverable: %s", task.id, task.to_id, why)
        told = f"Your task {task.id} to {task.to_id} was not delivered: {why}. It said: {said}{then}"
        self._say(task, told, lambda: self.undelivered(task, why))
        self.changed()
        return "undeliverable"

    def bounce(self, to_id: str, text: str) -> None:
        """A task back from muxtower (`BOUNCE_LABEL`, headed as its event): delivered like any, in order."""
        head = f"{EVENT}]"  # "[muxtower event]": read as muxtower's, never as the owner's words
        self.repo.add(Task(0, datetime.now(UTC), None, BOUNCE_LABEL, to_id, f"{head} {text}", "held"))
        self.wake()

    def _held(self, task: Task, reason: HeldReason | None) -> None:
        """Kept on the task, and said once (not at every round) while the reason stays. None: no reason known."""
        self.unseen.look(str(task.id), seen=reason != HeldReason.INPUT_BOX_NOT_KNOWN)
        if task.held_reason == reason:
            return
        if reason is not None:
            logger.info("task %s to %s held: %s", task.id, task.to_id, reason.value)
        task.held_reason = reason
        self.repo.update(task)
        self.changed()

    def note(self, task: Task) -> str | None:
        """Blocking. Why it waits, when it is held (`held_note`)."""
        return held_note(task, self.directory.find(task.to_id)) if task.status == "held" else None

    def _answer(self, task_id: int, outcome: str) -> None:
        with self._lock:
            answer = self._answers.get(task_id)
        if answer is not None and not answer.done():
            answer.set_result(outcome)

    def waits_for(self, session_id: str) -> bool:
        """Whether a task waits to be told to it."""
        return any(t.to_id == session_id for t in self.repo.held())

    def recent(self, session_ids: list[str], each: int = 3) -> dict[str, list[Task]]:
        return self.repo.latest_to(session_ids, each)

    async def run_loop(self, bus: EventBus) -> None:
        self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("sessions", queue)
        bus.subscribe("attention:*", queue)

        async def changes() -> None:  # a receiver may have stopped waiting: a signal, nothing more
            while True:
                await queue.get()
                assert self._wake is not None
                self._wake.set()

        watcher = asyncio.create_task(changes())
        try:
            while True:
                try:
                    await asyncio.to_thread(self.deliver)  # first: what a restart left held
                except Exception:
                    logger.exception("could not deliver held tasks")
                try:
                    due = self.unseen.next_due()  # someone to be told by then
                    await asyncio.wait_for(self._wake.wait(), RETRY_SECONDS if due is None else min(due, RETRY_SECONDS))
                except TimeoutError:
                    pass
                self._wake.clear()
        finally:
            watcher.cancel()
