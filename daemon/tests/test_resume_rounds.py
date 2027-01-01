"""The loop that resumes a session after its usage limit (`sessions/resume_rounds.py`): when it is typed, that it is
never typed twice, and what goes first. By a clock that goes by hand, and a computer that only counts. Made-up data."""

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from muxtower.errors import Conflict, KeysSent, NotSent, Unavailable
from muxtower.infra.bus import EventBus
from muxtower.runtimes.models import AgentState
from muxtower.sessions import resume_rounds
from muxtower.sessions.limit_resume import Resumed
from muxtower.sessions.models import HeldInputView, Session
from muxtower.sessions.resume_rounds import ResumeRounds
from muxtower.teams.releases import Releases
from muxtower.teams.repository import SqliteTaskRepository
from tests.test_limits_over import AT, MINUTE, START
from tests.test_resumes import DUE, Kept, asked, at_work, stuck, word

SECOND = timedelta(seconds=1)
HOUR = 60 * MINUTE
READY, SENT, UNSENT = Resumed(result="ready"), Resumed(result="sent"), Resumed(result="unsent")
BEFORE, LATER = START - HOUR, START + 30 * MINUTE  # when the owner wrote: before the failure, and after


def not_now(why: Any) -> Resumed:
    return Resumed(result="not_now", why=why)


def holding(session: Session, *ids: str, wrote: datetime | None = BEFORE) -> Session:
    views = [HeldInputView(id=i, text="look here first", delivery="owner") for i in ids]
    return session.model_copy(update={"held_inputs": views, "owner_wrote_at": wrote})


class Hub(Kept):
    """The rows, the gate and the loop's look, with one computer that answers as it is told."""

    def __init__(self, folder: Path) -> None:
        self.sessions: dict[str, Session] = {}
        self.looks: Any = READY
        self.types: Any = SENT
        self.looked: list[str] = []
        self.typed: list[str] = []  # each time a line may have been typed
        self.running: list[bool] = []  # as each call said it
        self.changes, self.lists = 0, 0
        self.before_keys: Callable[[], object] = lambda: None
        super().__init__(folder)
        self.sets(stuck())

    def restart(self) -> None:
        super().restart()
        self.gate = Releases(SqliteTaskRepository(self.db))
        self.gate.now, self.gate.goes_on = lambda: self.now, self.resumes.holds
        self.rounds = ResumeRounds(
            self.resumes, self.listing, self.find, lambda: self.here, lambda: self.kept, self.call, self.gate,
            self.changed, lambda: any(resume_rounds.says_limit(s) for s in self.sessions.values()),
        )  # fmt: skip

    def sets(self, *sessions: Session) -> None:
        self.sessions = {s.id: s for s in sessions}

    def listing(self) -> list[Session]:
        self.lists += 1
        return list(self.sessions.values())

    def find(self, sid: str) -> Session | None:
        return self.sessions.get(sid)

    def changed(self) -> None:
        self.changes += 1

    def call(self, sid: str, since: datetime, check_only: bool, though_running: bool) -> Resumed:
        self.running.append(though_running)
        if check_only:
            self.looked.append(sid)
            said = self.looks.pop(0) if isinstance(self.looks, list) else self.looks
        else:
            assert self.state(sid) == "typing", "marked before the call"
            self.before_keys()
            said = self.types
            if not isinstance(said, Conflict | NotSent) and getattr(said, "result", "") != "not_now":
                self.typed.append(sid)
        if isinstance(said, Exception):
            raise said
        assert isinstance(said, Resumed)
        return said

    def state(self, sid: str = "a") -> str | None:
        """As it is kept."""
        return next((row.state for row in self.resumes.store.all() if row.session_id == sid), None)

    def at(self, when: datetime) -> None:
        self.now = when
        self.rounds.round()

    def shows(self, sid: str = "a") -> Any:
        return word(self.says(self.sessions[sid]))


@pytest.fixture
def hub(tmp_path: Path) -> Hub:
    made = Hub(tmp_path)
    made.resumes.put(asked(stuck()))
    return made


# --- once, at its time ---------------------------------------------------------------------------------------


def test_it_goes_once_at_its_time(hub: Hub) -> None:
    hub.at(DUE - SECOND)
    assert hub.looked == [] and hub.state() == "set"
    hub.at(DUE)
    assert hub.typed == ["a"] and hub.state() == "typed" and hub.changes > 0
    for minutes in (1, 9, 11, 60):
        hub.at(DUE + minutes * MINUTE)
    assert hub.typed == ["a"] and hub.shows() == ("over", "muxtower", None, False, ["now"])


def test_its_turn_ends_it(hub: Hub) -> None:
    hub.at(DUE)
    hub.sets(at_work(stuck()))
    hub.at(DUE + SECOND)
    assert hub.state() is None and hub.typed == ["a"]


def test_one_sent_off_at_once_does_not_wait_for_three_minutes(hub: Hub) -> None:
    hub.resumes.put(asked(stuck(), due_at=AT, tapped_at=AT, at_once=True))
    hub.at(AT)
    assert hub.typed == ["a"]


def test_without_a_row_or_a_limit_it_makes_no_list(hub: Hub) -> None:
    hub.sets(at_work(stuck()))
    hub.rounds.round()
    assert hub.state() is None
    hub.lists = 0
    hub.rounds.round()
    assert hub.lists == 0


def test_a_computer_of_a_hub_types_nothing(hub: Hub) -> None:
    hub.joined = True
    hub.at(DUE)
    assert hub.looked == hub.typed == [] and hub.lists == 0


@pytest.mark.parametrize(
    "session",
    [
        stuck(able=False),
        stuck(computer="mac", offline=True),
        at_work(stuck(), AgentState.NEEDS_PERMISSION),
        at_work(stuck(), AgentState.UNKNOWN),
    ],
)
def test_one_that_cannot_be_resumed_now_is_not_asked_for(hub: Hub, session: Session) -> None:
    hub.sets(session)
    hub.at(DUE)
    assert hub.looked == hub.typed == [] and hub.state() == "set"


def test_not_before_its_computers_list_is_there(hub: Hub) -> None:
    hub.sets(stuck(computer="mac"))
    hub.resumes.put(asked(stuck(computer="mac")))
    hub.here["mac"] = False
    hub.at(DUE)
    assert hub.looked == []
    hub.here["mac"] = True
    hub.at(DUE + HOUR)
    assert hub.typed == ["a"]


# --- what came of it -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "state"),
    [
        (UNSENT, "unsent"),
        (not_now("busy"), "set"),
        (Conflict("no"), "set"),
        (NotSent("the link is down"), "set"),
        (Unavailable("no answer"), "typing"),
        (TimeoutError(), "typing"),
        (OSError("tmux"), "typing"),
    ],
)
def test_what_each_answer_makes_of_it(hub: Hub, said: Any, state: str) -> None:
    hub.types = said
    hub.at(DUE)
    assert hub.state() == state
    hub.types = SENT
    for minutes in (1, 2, 3, 30):
        hub.at(DUE + minutes * MINUTE)
    assert len(hub.typed) == 1  # only where nothing was typed it is tried again
    assert hub.state() == {"set": "typed", "unsent": "unsent"}.get(state, "not_known")


# --- a helper that still runs --------------------------------------------------------------------------------


ASKS = ("blocked", "muxtower", "running", False, ["now", "cancel"])


def helped(**more: Any) -> Session:
    return stuck(**more).model_copy(update={"background_tasks": ["1 agent"]})


def test_it_goes_by_itself_once_the_helper_is_done(hub: Hub) -> None:
    hub.looks = not_now("running")
    hub.at(DUE)
    assert hub.shows() == ASKS and hub.typed == [] and hub.running == [False]
    hub.looks = READY
    hub.at(DUE + 15 * SECOND)
    assert hub.typed == ["a"]


def test_a_tap_under_the_card_that_said_so_goes_all_the_same(hub: Hub) -> None:
    hub.looks = not_now("running")
    hub.at(DUE)
    hub.now += SECOND
    hub.rounds.ask("a", "now", stuck().pending.error.since)  # type: ignore[union-attr,arg-type]
    hub.looks = READY
    hub.rounds.round()
    assert hub.running == [False, True, True] and hub.typed == ["a"]


def test_a_tap_that_was_told_nothing_does_not_stand_for_it(hub: Hub) -> None:
    """In a narrow pane only its computer sees the helper. The card then says it, and the second tap goes; and once
    more after a restart between the two."""
    since = stuck().pending.error.since  # type: ignore[union-attr]
    assert since is not None
    hub.looks = not_now("running")
    hub.at(AT)
    assert hub.shows() == ("waits", "muxtower", None, False, ["now", "cancel"])
    hub.rounds.ask("a", "now", since)
    hub.rounds.round()
    assert hub.shows() == ASKS and hub.typed == [] and hub.running == [False]
    hub.now += SECOND
    hub.rounds.ask("a", "now", since)
    hub.restart()
    hub.rounds.round()
    assert hub.shows() == ASKS and hub.typed == [] and hub.running == [False, False]
    hub.now += SECOND
    hub.rounds.ask("a", "now", since)
    hub.looks = READY
    hub.rounds.round()
    assert hub.running[-2:] == [True, True] and hub.typed == ["a"]


def test_a_tap_stands_for_what_ran_at_that_tap_alone(hub: Hub) -> None:
    since = stuck().pending.error.since  # type: ignore[union-attr]
    assert since is not None
    hub.looks = not_now("running")
    hub.at(DUE)
    hub.now += SECOND
    hub.rounds.ask("a", "now", since)
    hub.looks = READY
    hub.rounds.round()
    hub.now += HOUR  # no turn came. A helper of a later time is another one
    hub.rounds.ask("a", "now", since)
    hub.rounds.round()
    assert hub.running == [False, True, True, False, False] and hub.typed == ["a", "a"]


def test_an_offered_now_says_it_first(hub: Hub) -> None:
    hub.resumes.drop(hub.resumes.rows()[0])
    hub.now = DUE
    hub.sets(helped())
    assert hub.shows() == ("offered", "muxtower", "running", False, ["now"])
    hub.sets(stuck().model_copy(update={"background_tasks": ["1 shell", "1 monitor"]}))
    assert hub.shows() == ("offered", "muxtower", None, False, ["now"])
    hub.now = AT - MINUTE
    hub.sets(helped())
    assert hub.shows() == ("offered", "muxtower", None, False, ["at"])


@pytest.mark.parametrize("state", ["typed", "late"])
def test_so_does_one_that_has_not_gone_on(hub: Hub, state: Any) -> None:
    hub.resumes.put(asked(stuck(), state=state, typed_at=DUE))
    hub.sets(helped())
    hub.now = DUE + 13 * HOUR
    assert hub.shows() == ("over", "muxtower", "running", False, ["now"])


# --- typed and not sent --------------------------------------------------------------------------------------


STILL_IN_IT = ("over", "muxtower", "unsent", False, [])
EMPTY_AGAIN = ("over", "muxtower", None, False, ["now"])


@pytest.fixture
def unsent(hub: Hub) -> Hub:
    """Its line stands in the box, with the owner's words or not."""
    hub.types, hub.looks = UNSENT, [READY, not_now("draft")]
    hub.at(DUE)
    assert hub.state() == "unsent" and hub.typed == ["a"] and hub.shows() == STILL_IN_IT
    hub.looks = not_now("draft")
    return hub


def test_now_is_offered_only_once_its_box_is_empty(unsent: Hub) -> None:
    hub, changes = unsent, unsent.changes
    for answer in (not_now("draft"), not_now("just_wrote"), not_now("held"), Unavailable("no answer"), OSError("tmux")):
        hub.looks = answer
        hub.at(hub.now + 15 * SECOND)
        assert hub.shows() == STILL_IN_IT
    assert hub.changes == changes
    hub.looks = READY
    hub.at(hub.now + 15 * SECOND)
    assert hub.shows() == EMPTY_AGAIN and hub.changes == changes + 1 and hub.running[-1]
    hub.looks = not_now("draft")
    hub.at(hub.now + 15 * SECOND)
    assert hub.shows() == STILL_IN_IT and hub.typed == ["a"] and hub.state() == "unsent"


def test_it_is_looked_at_as_one_that_is_set(unsent: Hub) -> None:
    """At each change of it, every 15 seconds, and after ten minutes every minute."""
    hub = unsent
    looks = lambda: len(hub.looked)  # noqa: E731
    hub.at(DUE + SECOND)  # it stands elsewhere now
    before = looks()
    hub.at(DUE + 15 * SECOND)
    assert looks() == before
    hub.at(DUE + 16 * SECOND)
    assert looks() == before + 1
    hub.sets(stuck().model_copy(update={"name": "renamed"}))
    hub.at(DUE + 17 * SECOND)
    assert looks() == before + 2
    hub.at(DUE + 11 * MINUTE)
    hub.at(DUE + 11 * MINUTE + 59 * SECOND)
    assert looks() == before + 3
    hub.at(DUE + 12 * MINUTE)
    assert looks() == before + 4


def test_nothing_of_it_goes_by_itself(unsent: Hub) -> None:
    hub = unsent
    hub.looks, hub.types = READY, SENT
    for minutes in (1, 9, 11, 60, 13 * 60):
        hub.at(DUE + minutes * MINUTE)
        assert hub.shows() == EMPTY_AGAIN
    hub.restart()
    hub.at(hub.now + MINUTE)
    assert hub.typed == ["a"] and hub.state() == "unsent"
    assert not hub.resumes.holds(stuck()) and not hub.resumes.keeps("a")


def test_a_restart_finds_anew_whether_its_box_is_empty(unsent: Hub) -> None:
    hub = unsent
    hub.looks = READY
    hub.at(hub.now + 15 * SECOND)
    hub.restart()
    assert hub.shows() == STILL_IN_IT
    hub.rounds.round()
    assert hub.shows() == EMPTY_AGAIN


def test_offline_it_says_the_same_and_offers_nothing(unsent: Hub) -> None:
    hub = unsent
    hub.looks = READY
    hub.at(hub.now + 15 * SECOND)
    hub.sets(stuck(offline=True))
    looked = len(hub.looked)
    hub.at(hub.now + HOUR)
    assert hub.shows() == STILL_IN_IT and len(hub.looked) == looked


@pytest.mark.parametrize("session", [at_work(stuck()), at_work(stuck(), AgentState.IDLE), stuck(since=LATER)])
def test_it_goes_as_any_does(unsent: Hub, session: Session) -> None:
    """Also where the owner sent what stood there."""
    unsent.sets(session)
    unsent.at(DUE + SECOND)
    assert unsent.state() is None


# --- not known ------------------------------------------------------------------------------------------------


def test_not_known_is_looked_at_for_a_minute_while_its_computer_is_there(hub: Hub) -> None:
    here, away = stuck(computer="mac"), stuck(computer="mac", offline=True)
    hub.sets(here)
    hub.resumes.put(asked(here))
    hub.types = Unavailable("the link was lost")
    hub.at(DUE)
    hub.at(DUE + 59 * SECOND)
    assert hub.state() == "typing"
    hub.sets(away)
    hub.at(DUE + 5 * MINUTE)
    hub.sets(here)
    hub.at(DUE + 6 * MINUTE)
    hub.at(DUE + 6 * MINUTE + 59 * SECOND)
    assert hub.state() == "typing"
    hub.at(DUE + 7 * MINUTE)
    assert hub.state() == "not_known" and hub.typed == ["a"]


@pytest.mark.parametrize("state", ["typing", "typed", "not_known", "late"])
def test_after_a_restart_only_one_that_was_set_goes(hub: Hub, state: Any) -> None:
    hub.resumes.put(asked(stuck(), state=state, typed_at=DUE))
    hub.restart()
    for minutes in (0, 1, 2, 30):
        hub.at(DUE + minutes * MINUTE)
    assert hub.typed == hub.looked == []


def test_what_cannot_be_marked_is_not_typed(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*_: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(hub.resumes.store, "write", full)
    hub.at(DUE)
    assert hub.typed == [] and hub.state() == "set"


def test_an_outcome_that_cannot_be_kept_is_not_known(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*_: Any) -> None:
        raise OSError("disk full")

    hub.before_keys = lambda: monkeypatch.setattr(hub.resumes.store, "write", full)
    hub.at(DUE)
    monkeypatch.undo()
    assert hub.state() == "typing" and hub.typed == ["a"]
    hub.gate.goes_on = lambda _session: False
    hub.gate.ask(stuck())
    assert not hub.gate.due(stuck())  # it counts as one that went
    for minutes in (1, 2, 30):
        hub.at(DUE + minutes * MINUTE)
    assert hub.state() == "not_known" and hub.typed == ["a"]


# --- in its way ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("why", "shown"),
    [("draft", "draft"), ("shell", "draft"), ("menu", "menu"), ("unseen", "unseen"), ("held", "held")],
)
@pytest.mark.parametrize("when", ["looked at", "typed"])
def test_what_keeps_it_out_is_said_and_it_goes_once_that_is_gone(hub: Hub, why: str, shown: str, when: str) -> None:
    if when == "looked at":
        hub.looks = not_now(why)
    else:
        hub.types = not_now(why)
    hub.at(DUE)
    assert hub.shows() == ("blocked", "muxtower", shown, False, ["cancel"]) and hub.typed == []
    hub.at(DUE + 11 * MINUTE)
    assert hub.shows()[0] == "blocked"
    hub.looks, hub.types = READY, SENT
    hub.at(DUE + 13 * MINUTE)
    assert hub.typed == ["a"] and hub.shows()[0] == "typing"


def test_cleared_it_is_not_said_any_more_though_another_goes_first(hub: Hub) -> None:
    hub.looks = not_now("draft")
    hub.at(DUE)
    hub.looks = READY
    hub.gate.released(stuck())
    hub.at(DUE + 15 * SECOND)
    assert hub.shows()[0] == "waits" and hub.typed == []


@pytest.mark.parametrize("why", ["busy", "just_wrote", "agent_waits", "gone"])
def test_what_passes_by_itself_is_not_said(hub: Hub, why: str) -> None:
    hub.looks = not_now("draft")
    hub.at(DUE)
    hub.looks = not_now(why)
    hub.at(DUE + MINUTE)
    assert hub.shows()[0] == "waits"
    hub.at(DUE + 10 * MINUTE)
    assert hub.shows()[0] == "over"


def test_a_block_is_of_the_tap_it_was_found_for(hub: Hub) -> None:
    hub.looks = not_now("draft")
    hub.at(DUE)
    hub.resumes.put(asked(stuck(), tapped_at=DUE))
    assert hub.shows()[0] == "waits"


def test_how_often_it_is_looked_at(hub: Hub) -> None:
    hub.looks = not_now("draft")
    looks = []
    for seconds in range(0, 16 * 60):
        before = len(hub.looked)
        hub.at(DUE + seconds * SECOND)
        if len(hub.looked) > before:
            looks.append(seconds)
    assert looks == [*range(0, 600, 15), *range(600, 16 * 60, 60)]


def test_a_change_of_it_is_looked_at_at_once_and_its_own_word_is_none(hub: Hub) -> None:
    hub.looks = not_now("draft")
    hub.at(DUE)
    there = hub.sessions["a"]
    hub.sets(there.model_copy(update={"continues": hub.says(there)}))
    hub.at(DUE + SECOND)
    assert len(hub.looked) == 1
    hub.sets(there.model_copy(update={"unread": True}))
    hub.at(DUE + 2 * SECOND)
    assert len(hub.looked) == 2


def test_one_that_fails_keeps_no_other_waiting(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    hub.sets(stuck(), stuck("b"))
    hub.resumes.put(asked(stuck("b")))
    found = hub.find
    monkeypatch.setattr(hub.rounds, "find", lambda sid: found(sid) if sid == "b" else 1 / 0)
    hub.at(DUE)
    assert hub.typed == ["b"]


# --- late ----------------------------------------------------------------------------------------------------


def test_twelve_hours_after_its_time_nothing_is_typed(hub: Hub) -> None:
    hub.looks = not_now("draft")
    hub.at(DUE + 12 * HOUR - SECOND)
    assert hub.state() == "set" and len(hub.looked) == 1
    hub.looks = READY
    hub.at(DUE + 12 * HOUR)
    assert hub.state() == "late" and hub.typed == [] and hub.shows() == ("over", "muxtower", "late", False, ["now"])


def test_a_minute_before_it_still_goes(hub: Hub) -> None:
    hub.at(DUE + 12 * HOUR - MINUTE)
    assert hub.typed == ["a"]


def test_it_is_late_only_once_it_could_have_gone(hub: Hub) -> None:
    hub.sets(stuck(computer="mac", offline=True))
    hub.resumes.put(asked(stuck(computer="mac")))
    hub.at(DUE + 13 * HOUR)
    assert hub.state() == "set" and hub.shows() == ("over", "muxtower", None, True, ["cancel"])
    hub.sets(stuck(computer="mac"))
    hub.rounds.round()
    assert hub.state() == "late"


def test_the_twelve_hours_pass_while_its_computer_looks(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(sid: str) -> Session | None:
        hub.now = DUE + 12 * HOUR
        return hub.sessions.get(sid)

    monkeypatch.setattr(hub.rounds, "find", slow)
    hub.at(DUE + 12 * HOUR - SECOND)
    assert hub.looked == ["a"] and hub.typed == []


# --- two that change a row at once ---------------------------------------------------------------------------


def goes(hub: Hub) -> None:
    """Its turn began, as a list shows it that is read while the answer is on its way."""
    hub.resumes.follow([at_work(stuck())], hub.here, hub.kept, hub.resumes.count())


def taps_anew(hub: Hub) -> None:
    [row] = hub.resumes.rows()
    hub.resumes.drop(row)
    hub.resumes.put(asked(stuck(), due_at=hub.now + HOUR, tapped_at=hub.now + SECOND))


@pytest.mark.parametrize("said", [SENT, UNSENT, not_now("draft"), Conflict("no"), Unavailable("no answer")])
def test_a_late_answer_never_puts_a_row_back(hub: Hub, said: Any) -> None:
    hub.types, hub.before_keys = said, lambda: goes(hub)
    hub.at(DUE)
    assert hub.state() is None and hub.resumes.rows() == []


@pytest.mark.parametrize("said", [SENT, UNSENT, not_now("draft"), Conflict("no"), Unavailable("no answer")])
def test_a_late_answer_never_changes_one_tapped_anew(hub: Hub, said: Any) -> None:
    hub.types, hub.before_keys = said, lambda: taps_anew(hub)
    hub.at(DUE)
    [row] = hub.resumes.rows()
    assert row == asked(stuck(), due_at=DUE + HOUR, tapped_at=DUE + SECOND) and hub.state() == "set"
    assert hub.shows()[0] == "waits"


@pytest.mark.parametrize("happens", [goes, taps_anew])
def test_a_row_that_changed_since_its_look_is_not_marked(hub: Hub, happens: Callable[[Hub], None]) -> None:
    through = hub.gate.through

    def late(*args: Any, **kwargs: Any) -> bool:
        happens(hub)
        return through(*args, **kwargs)

    hub.rounds.gate = type("Late", (), {"through": staticmethod(late)})()
    hub.at(DUE)
    assert hub.looked == ["a"] and hub.typed == [] and hub.state() in (None, "set")


@pytest.mark.parametrize(
    "then",
    [
        at_work(stuck()),
        stuck(computer="mac", offline=True),
        stuck().model_copy(update={"interrupted_at": START}),
        stuck(since=START + HOUR),
        stuck(wait="waits", at=AT + HOUR),
        None,
    ],
)
def test_what_the_session_is_by_then_decides(hub: Hub, then: Session | None) -> None:
    hub.rounds.find = lambda _sid: then
    hub.at(DUE)
    assert hub.typed == [] and hub.state() == "set"  # the next list takes it away


def test_a_plan_that_says_later_by_then_holds_it_back(hub: Hub) -> None:
    def find(sid: str) -> Session | None:
        hub.plan = AT + HOUR
        return hub.sessions.get(sid)

    hub.rounds.find = find
    hub.at(DUE)
    assert hub.typed == [] and hub.state() == "set"


def test_a_try_marks_and_settles_only_its_own_row(hub: Hub) -> None:
    hub.now = DUE
    old, [row] = asked(stuck(), tapped_at=START - SECOND), hub.resumes.rows()
    assert hub.resumes.mark(stuck(), old) is None and not hub.resumes.becomes(old, "late")
    assert not hub.resumes.becomes(asked(stuck(), state="typing", typed_at=DUE), "typed")
    assert not hub.resumes.drop(old) and hub.resumes.rows() == hub.resumes.store.all() == [row]


def test_nothing_is_marked_under_a_dialog(hub: Hub) -> None:
    hub.now = DUE
    [row] = hub.resumes.rows()
    assert hub.resumes.mark(at_work(stuck(), AgentState.NEEDS_PERMISSION), row) is None and hub.state() == "set"


def test_an_old_list_never_takes_a_new_tap(hub: Hub) -> None:
    """Made before its failure: it shows the session at work."""
    hub.resumes.drop(asked(stuck()))
    listing = hub.rounds.sessions

    def old() -> Any:
        made = [at_work(s) for s in listing()]
        hub.resumes.put(asked(stuck()))
        return made

    hub.rounds.sessions = old
    hub.rounds.round()
    assert hub.state() == "set"
    hub.rounds.sessions = lambda: [at_work(stuck())]
    hub.rounds.round()
    assert hub.state() is None  # a list made after it decides


# --- the gate ------------------------------------------------------------------------------------------------


def test_nothing_else_goes_first_and_all_go_ten_minutes_after(hub: Hub) -> None:
    hub.looks = not_now("unseen")
    went: list[str] = []

    def task() -> bool:
        went.append("task")
        return True

    for when in (START, DUE - SECOND, DUE, DUE + 10 * MINUTE - SECOND):
        hub.at(when)
        assert not hub.gate.through(stuck(), task)
    hub.at(DUE + 10 * MINUTE)
    assert hub.gate.through(stuck(), task) and went == ["task"]


@pytest.mark.parametrize("state", ["typing", "typed"])
def test_ten_minutes_after_its_typing(hub: Hub, state: Any) -> None:
    hub.resumes.put(asked(stuck(), state=state, typed_at=DUE + HOUR))
    hub.now = DUE + HOUR + 10 * MINUTE - SECOND
    assert hub.resumes.holds(stuck())
    hub.now += SECOND
    assert not hub.resumes.holds(stuck())


@pytest.mark.parametrize("state", ["not_known", "late", None])
def test_nothing_waits_for_one_that_goes_no_more(hub: Hub, state: Any) -> None:
    if state is None:
        hub.resumes.drop(asked(stuck()))
    else:
        hub.resumes.put(asked(stuck(), state=state, typed_at=DUE))
    hub.now = DUE
    assert not hub.resumes.holds(stuck()) and not hub.resumes.keeps("a")


def test_a_new_failure_does_not_wait_for_the_row_of_the_old(hub: Hub) -> None:
    assert not hub.resumes.holds(stuck(since=START + HOUR))


def test_a_timers_fresh_start_waits_also_after_the_ten_minutes(hub: Hub) -> None:
    hub.now = DUE + HOUR
    assert hub.resumes.keeps("a") and not hub.resumes.keeps("b")
    hub.resumes.put(asked(stuck(), state="typing", typed_at=DUE))
    assert hub.resumes.keeps("a")
    hub.joined = True
    assert not hub.resumes.keeps("a")


def test_try_again_goes_first_and_the_line_waits_for_what_comes_of_it(hub: Hub) -> None:
    hub.now = DUE
    hub.gate.ask(stuck())

    def task() -> bool:
        hub.rounds.round()  # in the same instant
        assert hub.typed == []
        return True

    assert hub.gate.through(stuck(), task)
    hub.at(DUE + 29 * SECOND)
    assert hub.typed == []
    hub.at(DUE + 45 * SECOND)
    assert hub.typed == ["a"]


def test_what_went_in_holds_others_for_a_moment(hub: Hub) -> None:
    hub.types = Unavailable("no answer")
    hub.at(DUE)
    hub.gate.goes_on = lambda _session: False
    hub.gate.ask(stuck())
    assert not hub.gate.due(stuck())
    hub.now = DUE + 30 * SECOND
    assert hub.gate.due(stuck())


def test_what_did_not_go_in_is_no_message(hub: Hub) -> None:
    hub.types = not_now("draft")
    hub.at(DUE)
    hub.gate.ask(stuck())
    assert hub.gate.due(stuck())


# --- a message of the owner's goes first ---------------------------------------------------------------------


def sends(hub: Hub, error: Exception | None = None, during: Callable[[], object] = lambda: None) -> None:
    with pytest.raises(type(error)) if error else hub.rounds.way_for("a"):
        if error is None:
            during()
            return
        with hub.rounds.way_for("a"):
            during()
            raise error


def test_their_message_is_the_going_on(hub: Hub) -> None:
    seen: list[Any] = []
    sends(hub, during=lambda: (seen.append(hub.state()), hub.at(DUE)))
    assert seen == [None] and hub.state() is None
    hub.at(DUE + MINUTE)
    assert hub.typed == hub.looked == [] and hub.shows() == ("offered", "muxtower", None, False, ["now"])


@pytest.mark.parametrize("error", [Conflict("it is at work"), KeysSent("left the question"), NotSent("down")])
def test_refused_for_certain_it_is_as_it_was(hub: Hub, error: Exception) -> None:
    sends(hub, error)
    assert hub.resumes.rows() == hub.resumes.store.all() == [asked(stuck())]


@pytest.mark.parametrize("error", [Unavailable("no answer"), TimeoutError(), OSError("tmux")])
def test_not_known_whether_it_went_it_stays_gone(hub: Hub, error: Exception) -> None:
    sends(hub, error)
    assert hub.resumes.rows() == hub.resumes.store.all() == []


def test_one_that_was_held_did_not_go_in(hub: Hub) -> None:
    with hub.rounds.way_for("a") as was_held:
        was_held()
    assert hub.state() == "set"


@pytest.mark.parametrize("said", [SENT, not_now("just_wrote"), not_now("held"), Unavailable("no answer")])
def test_its_time_has_come_first(hub: Hub, said: Any) -> None:
    """Marked, and the message is passed on while the call is on its way: whichever its computer takes first, what came
    of the line changes nothing any more."""
    hub.types, hub.before_keys = said, lambda: sends(hub)
    hub.at(DUE)
    assert hub.state() is None and hub.resumes.rows() == []


def test_it_is_refused_while_the_line_is_on_its_way(hub: Hub) -> None:
    """Passed on before the answer, refused after it: as the answer left it, and never `typing` for ever."""
    way = hub.rounds.way_for("a")
    hub.types, hub.before_keys = not_now("held"), lambda: way.__enter__()
    hub.at(DUE)
    assert hub.state() is None
    assert way.__exit__(Conflict, Conflict("no"), None) is not True
    assert hub.state() == "set" and hub.typed == []


def test_the_message_first_and_its_time_right_then(hub: Hub) -> None:
    """Looked at before the message, marked after it."""
    through = hub.gate.through
    way = hub.rounds.way_for("a")

    def late(*args: Any, **kwargs: Any) -> bool:
        way.__enter__()
        return through(*args, **kwargs)

    hub.rounds.gate = type("Late", (), {"through": staticmethod(late)})()
    hub.at(DUE)
    assert hub.looked == ["a"] and hub.typed == []
    way.__exit__(None, None, None)
    assert hub.state() is None


def test_tapped_anew_while_a_message_is_on_its_way(hub: Hub) -> None:
    def taps() -> None:
        hub.resumes.put(asked(stuck(), tapped_at=DUE))
        hub.at(DUE)

    sends(hub, Conflict("no"), taps)
    assert hub.typed == [] and [row.tapped_at for row in hub.resumes.rows()] == [DUE]


@pytest.mark.parametrize("first_refused", [True, False])
def test_two_messages_at_once(hub: Hub, first_refused: bool) -> None:
    """One refused and one that went, in both orders: it does not come back, nor while the other is on its way."""
    one, two = hub.rounds.way_for("a"), hub.rounds.way_for("a")
    one.__enter__(), two.__enter__()
    refused, went = (one, two) if first_refused else (two, one)
    for way in (one, two):
        error = Conflict("no") if way is refused else None
        way.__exit__(type(error) if error else None, error, None)
        hub.at(DUE)
        assert hub.state() is None
    assert went is not refused and hub.typed == []


def test_a_disk_that_is_full_keeps_no_message_back(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*_: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(hub.resumes.store, "write", full)
    sends(hub)
    assert hub.resumes.rows() == []


@pytest.mark.parametrize("state", ["set", "late", "typed", "not_known", "unsent"])
@pytest.mark.parametrize("wrote", [LATER, None])
def test_sent_on_its_own_computer(hub: Hub, wrote: datetime | None, state: Any) -> None:
    hub.resumes.put(asked(stuck(), state=state, typed_at=DUE))
    hub.sets(holding(stuck(), "m1"))
    hub.at(START)
    hub.sets(holding(stuck(), wrote=wrote))
    hub.at(DUE)
    assert hub.state() is None and hub.typed == []


def test_sent_there_right_before_its_mark(hub: Hub) -> None:
    hub.sets(holding(stuck(), "m1"))
    hub.at(START)
    hub.rounds.find = lambda _sid: holding(stuck(), wrote=LATER)
    hub.at(DUE)
    assert hub.looked == ["a"] and hub.typed == [] and hub.state() is None


def test_sent_there_and_its_time_told_a_moment_later(hub: Hub) -> None:
    hub.sets(holding(stuck(), "m1"))
    hub.at(START)
    hub.sets(holding(stuck()))  # taken out to be typed: no time of it yet
    hub.at(START + SECOND)
    assert hub.state() == "set"
    hub.sets(holding(stuck(), wrote=LATER))
    hub.at(START + 20 * SECOND)
    assert hub.state() is None


def test_dropped_there_it_goes_and_what_they_write_later_is_no_sending(hub: Hub) -> None:
    hub.sets(holding(stuck(), "m1"))
    hub.at(START)
    hub.sets(holding(stuck()))
    hub.at(START + SECOND)
    hub.at(START + 2 * MINUTE)
    hub.sets(holding(stuck(), wrote=LATER))  # a command, which begins no turn
    hub.at(DUE)
    assert hub.typed == ["a"]


def test_dropped_through_the_hub_it_is_looked_at_at_once(hub: Hub) -> None:
    hub.looks = not_now("held")
    hub.sets(holding(stuck(), "m1", wrote=None))
    hub.at(DUE)
    with hub.rounds.dropping("a", "m1"):
        hub.sets(holding(stuck(), wrote=None))
    hub.looks = READY
    hub.at(DUE + SECOND)
    assert hub.typed == ["a"]


def test_a_drop_that_failed_counts_for_nothing(hub: Hub) -> None:
    hub.sets(holding(stuck(), "m1"))
    hub.at(START)
    with pytest.raises(Unavailable), hub.rounds.dropping("a", "m1"):
        raise Unavailable("no answer")
    hub.sets(holding(stuck(), wrote=LATER))
    hub.at(DUE)
    assert hub.typed == [] and hub.state() is None


# --- the apps are told ---------------------------------------------------------------------------------------


def test_an_offer_changes_as_its_time_passes_and_the_apps_are_told_once(hub: Hub) -> None:
    hub.resumes.drop(asked(stuck()))
    hub.rounds.round()
    assert hub.changes == 0 and hub.rounds._next == AT
    hub.at(AT - SECOND)
    assert hub.changes == 0 and hub.shows()[-1] == ["at"]
    hub.at(AT)
    assert hub.changes == 1 and hub.shows()[-1] == ["now"]
    hub.at(AT + MINUTE)
    assert hub.changes == 1


def test_so_does_one_that_is_set(hub: Hub) -> None:
    hub.rounds.round()
    assert hub.changes == 0 and hub.rounds._next == AT
    hub.at(AT)
    assert hub.changes == 1 and hub.shows()[-1] == ["now", "cancel"] and hub.rounds._next == DUE


def test_a_plans_later_time_moves_what_an_offer_says(hub: Hub) -> None:
    hub.resumes.drop(asked(stuck()))
    hub.rounds.round()
    hub.plan = AT + HOUR
    hub.at(AT)
    assert hub.changes == 1 and hub.shows()[-1] == ["at"] and hub.rounds._next == AT + HOUR
    hub.at(AT + HOUR)
    assert hub.changes == 2 and hub.shows()[-1] == ["now"]


@pytest.mark.parametrize(
    ("row", "after"),
    [({}, [AT, DUE, DUE + 10 * MINUTE, DUE + 12 * HOUR]), ({"state": "typed", "typed_at": DUE}, [DUE + 10 * MINUTE])],
)
def test_it_wakes_for_each_time_of_a_row(hub: Hub, row: dict[str, Any], after: list[datetime]) -> None:
    hub.sets(stuck(able=False))  # never tried: the clock alone
    hub.resumes.put(asked(stuck(), **row))
    for before, at in zip([after[0] - MINUTE, *after], after, strict=False):
        hub.at(before)
        assert hub.rounds._next is not None and hub.rounds._next <= at


def test_it_wakes_to_try_again_and_to_give_up_on_an_answer(hub: Hub) -> None:
    hub.looks = not_now("draft")
    hub.at(DUE)
    assert hub.rounds._next == DUE + 15 * SECOND
    hub.looks, hub.types = READY, Unavailable("no answer")
    hub.at(DUE + 15 * SECOND)
    hub.at(DUE + 31 * SECOND)
    assert hub.rounds._next == DUE + 91 * SECOND


async def test_the_loop_looks_at_a_change_a_wake_and_its_time(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    bus, looked = EventBus(), asyncio.Event()
    loop, ready = asyncio.get_running_loop(), hub.rounds.round
    times: list[float] = []

    def noted() -> None:
        ready()
        times.append(loop.time())
        loop.call_soon_threadsafe(looked.set)

    async def next_look(within: float) -> None:
        await asyncio.wait_for(looked.wait(), within)
        looked.clear()

    monkeypatch.setattr(hub.rounds, "round", noted)
    monkeypatch.setattr(resume_rounds, "PAUSE", 0.05)
    task = asyncio.create_task(hub.rounds.run_loop(bus))
    try:
        await next_look(5)
        with pytest.raises(TimeoutError):
            await next_look(0.3)  # nothing to look at
        bus.publish("sessions", None)
        await next_look(5)
        await asyncio.to_thread(hub.rounds.wake)
        await next_look(5)
        hub.now = AT - timedelta(seconds=0.3)
        hub.rounds.wake()
        await next_look(5)
        await next_look(5)  # by the clock
        assert 0.2 < times[-1] - times[-2] < 3
        monkeypatch.setattr(resume_rounds, "PAUSE", 30)
        hub.now = AT
        hub.rounds.wake()
        await next_look(5)
        hub.rounds.wake()  # a tap is not kept waiting for the pause
        await next_look(5)
    finally:
        task.cancel()


# --- its next look -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("blocked", [False, True])
def test_a_time_that_comes_while_it_looks_is_not_passed_over(
    hub: Hub, monkeypatch: pytest.MonkeyPatch, blocked: bool
) -> None:
    """Woken a moment too early it is not yet due, and right after it is: then it looks again at once, and does not
    rest until something else changes."""
    due = DUE
    if blocked:
        hub.looks = not_now("draft")
        hub.at(DUE)
        due = DUE + resume_rounds.AGAIN
    looked, look = len(hub.looked), hub.rounds._look

    def late(*args: Any) -> None:
        look(*args)
        hub.now = due

    monkeypatch.setattr(hub.rounds, "_look", late)
    hub.at(due - timedelta(milliseconds=2))
    assert len(hub.looked) == looked and hub.rounds._seconds() == 0
    hub.rounds.round()
    assert len(hub.looked) == looked + 1 and hub.rounds._seconds() > 0


def test_nor_is_the_minute_for_a_turn_to_show(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    hub.resumes.put(asked(stuck(), state="typing", typed_at=DUE))
    hub.at(DUE)
    look = hub.rounds._look

    def late(*args: Any) -> None:
        look(*args)
        hub.now = DUE + MINUTE

    monkeypatch.setattr(hub.rounds, "_look", late)
    hub.at(DUE + MINUTE - timedelta(milliseconds=2))
    assert hub.state() == "typing" and hub.rounds._seconds() == 0
    hub.rounds.round()
    assert hub.state() == "not_known" and hub.typed == []
