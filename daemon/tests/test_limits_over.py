"""The hub's word on a session that waits out its usage limit, and which pushes come of it (`sessions/limits_over.py`),
by a clock that goes by hand. Made-up data only."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from muxtower.infra.db import Database
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.continues_store import ContinuesStore
from muxtower.sessions.limits_over import LimitsOver, continues_of
from muxtower.sessions.models import LimitWait, NotifyLevel, PendingAction, Session, TurnError
from tests.test_notify_text import session

START = datetime(2027, 1, 4, 12, tzinfo=UTC)
AT = START + timedelta(hours=1)
MINUTE = timedelta(minutes=1)


def limited(
    sid: str = "a", computer: str | None = None, wait: LimitWait | None = "waits", at: datetime | None = AT,
    since: datetime = START, offline: bool = False,
) -> Session:  # fmt: skip
    error = TurnError(kind=ErrorKind.USAGE_LIMIT, since=since, wait=wait, wait_until=at)
    pending = PendingAction(state=AgentState.ERROR, error=error)
    found = session(id=sid, name=f"name-{sid}", state=AgentState.ERROR, needs_attention=not offline, pending=pending)
    return found.model_copy(update={"node": computer, "offline": offline})


def working(sid: str = "a", computer: str | None = None) -> Session:
    return session(id=sid, name=f"name-{sid}", state=AgentState.BUSY).model_copy(update={"node": computer})


# --- what the app is told -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("wait", "after", "state"),
    [
        ("waits", -30, "waits"),
        ("waits", 9.9, "waits"),
        ("waits", 10, "over"),
        ("stale", -30, "over"),
        *[(other, 20, None) for other in ("looking", "none", "cancelled", "stopped", None)],
    ],
)
def test_what_it_makes_of_each_word(wait: LimitWait | None, after: float, state: str | None) -> None:
    at = AT if wait in ("waits", "stale") else None
    found = continues_of(limited(wait=wait, at=at), AT + after * MINUTE)
    assert (found.state if found else None) == state
    if found:
        assert (found.by, found.at, found.unseen, found.holds) == ("agent", AT, False, False)


def test_its_computer_offline_is_said_only_once_it_is_over() -> None:
    away = limited(computer="mac", offline=True)
    waits, over = continues_of(away, AT), continues_of(away, AT + 10 * MINUTE, holds=True)
    assert waits is not None and not waits.unseen
    assert over is not None and over.unseen and over.holds


def test_another_failure_or_none_says_nothing() -> None:
    assert continues_of(working(), AT) is None
    error = TurnError(kind=ErrorKind.CONNECTION, since=START, wait="waits", wait_until=AT)
    pending = PendingAction(state=AgentState.ERROR, error=error)
    assert continues_of(session(state=AgentState.ERROR, pending=pending), AT) is None


# --- the pushes ---------------------------------------------------------------------------------------------


class Hub:
    def __init__(self, folder: Path) -> None:
        self.db = Database(folder / "db.sqlite")
        self.db.migrate()
        self.now = START
        self.sessions: dict[str, Session] = {}
        self.here: dict[str | None, bool] = {None: True}
        self.kept: dict[str | None, frozenset[str]] = {}  # by default: not known to be whole
        self.levels: dict[str, NotifyLevel] = {}
        self.told: list[tuple[str, str | None, list[str]]] = []
        self.restart()
        self.to(START + 3 * MINUTE)

    def restart(self) -> None:
        store = ContinuesStore(self.db)
        self.over = LimitsOver(store, lambda: self.now, lambda sid: self.levels.get(sid, NotifyLevel.ALL))

    def put(self, *sessions: Session) -> None:
        self.sessions |= {s.id: s for s in sessions}
        for s in sessions:
            self.here.setdefault(s.node, True)
        self.look()

    def look(self) -> None:
        for tell in self.over.look(list(self.sessions.values()), self.here, self.kept):
            self.told.append((tell.kind, tell.computer, sorted(r.session_id for r in tell.rows)))

    def to(self, at: datetime) -> None:
        """Looked at four times a minute on the way, as the loop does."""
        while self.now < at:
            self.now = min(at, self.now + MINUTE / 4)
            self.look()

    def after(self, minutes: float) -> None:
        self.to(self.now + minutes * MINUTE)

    def leaves(self, computer: str) -> None:
        self.here[computer] = False
        away = {"offline": True, "needs_attention": False}  # as `nodes/source.py` has it
        gone = {i: s.model_copy(update=away) for i, s in self.sessions.items() if s.node == computer}
        self.sessions |= gone

    def comes(self, computer: str, *sessions: Session) -> None:
        self.here[computer] = True
        self.put(*sessions)


@pytest.fixture
def hub(tmp_path: Path) -> Hub:
    return Hub(tmp_path)


def test_over_is_told_once_at_ten_minutes_with_nothing_heard(hub: Hub) -> None:
    hub.put(limited())
    hub.to(AT + 9.5 * MINUTE)
    assert hub.told == []
    hub.to(AT + 5 * 60 * MINUTE)
    assert hub.told == [("one", None, ["a"])]


def test_a_turn_seen_to_begin_ends_it(hub: Hub) -> None:
    hub.put(limited())
    hub.to(AT + MINUTE)
    hub.put(working())
    hub.to(AT + 60 * MINUTE)
    assert hub.told == [] and hub.over.rows() == []


@pytest.mark.parametrize("wait", ["cancelled", "stopped", "none"])
def test_a_wait_that_is_no_more_is_not_told_as_over(hub: Hub, wait: LimitWait) -> None:
    hub.put(limited())
    hub.put(limited(wait=wait, at=None))
    hub.to(AT + 60 * MINUTE)
    assert hub.told == [] and hub.over.rows() == []


def test_a_new_limit_has_its_own_time_and_push(hub: Hub) -> None:
    hub.put(limited())
    hub.to(AT + 11 * MINUTE)
    hub.put(working())
    later = AT + 300 * MINUTE
    hub.put(limited(since=AT + 20 * MINUTE, at=later))
    hub.to(later + 9 * MINUTE)
    assert len(hub.told) == 1
    hub.to(later + 11 * MINUTE)
    assert hub.told == [("one", None, ["a"])] * 2


def test_a_later_time_of_the_same_limit_moves_it(hub: Hub) -> None:
    hub.put(limited())
    hub.put(limited(at=AT + 60 * MINUTE))
    hub.to(AT + 60 * MINUTE)
    assert hub.told == []


def test_stale_on_a_computer_that_was_there_is_told_at_once(hub: Hub) -> None:
    hub.put(limited(computer="mac"))
    hub.after(5)
    hub.put(limited(computer="mac", wait="stale"))
    assert hub.told == [("one", "mac", ["a"])]


def test_a_dialog_over_it_neither_ends_it_nor_is_told_as_over(hub: Hub) -> None:
    hub.put(limited())
    asks = session(id="a", name="name-a", state=AgentState.NEEDS_ANSWER, needs_attention=True)
    hub.put(asks)
    hub.to(AT + 20 * MINUTE)
    assert hub.told == []  # the dialog is told of by itself
    hub.put(limited())
    assert hub.told == [("one", None, ["a"])]


def asking(computer: str | None = None, offline: bool = False) -> Session:
    asks = session(
        id="a", name="name-a", state=AgentState.NEEDS_PERMISSION, needs_attention=not offline,
        pending=PendingAction(state=AgentState.NEEDS_PERMISSION, tool_name="Bash"),
    )  # fmt: skip
    return asks.model_copy(update={"node": computer, "offline": offline})


def test_an_approval_that_comes_up_during_a_wait_is_not_hidden(hub: Hub) -> None:
    def shown(found: Session) -> Session:
        hub.put(found)
        return found.model_copy(update={"continues": hub.over.continues(found)})

    assert not shown(limited()).needs_you
    asks = shown(asking())
    assert asks.continues is None and asks.needs_you
    assert not shown(limited()).needs_you


def test_a_turn_that_ended_under_a_panel_ends_it(hub: Hub) -> None:
    """A failure that stands shows through the agent's own panel as the error it is."""
    hub.put(limited())
    hub.put(session(id="a", state=AgentState.IDLE, pending=PendingAction(state=AgentState.IDLE, kind="panel")))
    assert hub.over.rows() == []


def test_offline_it_goes_by_the_clock_whatever_it_last_showed(hub: Hub) -> None:
    hub.put(limited(computer="mac"))
    hub.after(5)
    hub.put(asking("mac"))
    hub.leaves("mac")
    hub.to(AT + 30 * MINUTE)
    assert hub.told == [("away", "mac", ["a"])]
    found = hub.over.continues(asking("mac", offline=True))
    assert found is not None and (found.state, found.at, found.unseen) == ("over", AT, True)


def test_a_session_gone_for_certain_or_archived_has_no_row(hub: Hub) -> None:
    hub.put(limited("a"), limited("b"))
    hub.sessions.pop("a")
    hub.put(limited("b").model_copy(update={"archived_at": hub.now}))
    assert hub.over.rows() == []


def test_one_set_to_no_pushes_is_marked_and_never_told_late(hub: Hub) -> None:
    hub.levels["a"] = NotifyLevel.OFF
    hub.put(limited())
    hub.to(AT + 11 * MINUTE)
    hub.levels["a"] = NotifyLevel.ALL
    hub.after(60)
    assert hub.told == []


# --- over a restart of the hub ------------------------------------------------------------------------------


@pytest.mark.parametrize("when", [-5, 5, 9.9, 12, 200])
def test_a_restart_before_in_and_after_the_ten_minutes_tells_it_once(hub: Hub, when: float) -> None:
    hub.put(limited())
    hub.to(AT + when * MINUTE)
    hub.restart()
    hub.to(AT + 240 * MINUTE)
    assert hub.told == [("one", None, ["a"])]


def test_one_over_while_the_hub_was_off_waits_two_minutes_after_its_start(hub: Hub) -> None:
    hub.put(limited())
    hub.now = AT + 30 * MINUTE
    hub.restart()
    hub.look()
    hub.after(1.5)
    assert hub.told == []
    hub.after(1)
    assert hub.told == [("one", None, ["a"])]


def test_a_session_not_listed_since_the_start_is_told_by_its_row(hub: Hub) -> None:
    hub.put(limited(computer="mac"))
    hub.after(3)
    hub.restart()
    hub.leaves("mac")
    hub.sessions.clear()
    hub.to(AT + 11 * MINUTE)
    assert hub.told == [("away", "mac", ["a"])]


# --- its computer offline (6a) -------------------------------------------------------------------------------


def five(computer: str = "mac", apart: int = 0, wait: LimitWait = "waits") -> list[Session]:
    return [limited(f"{computer}{n}", computer, wait, AT + n * apart * MINUTE) for n in range(5)]


@pytest.mark.parametrize("apart", [0, 60])
def test_one_push_for_a_computer_and_its_absence(hub: Hub, apart: int) -> None:
    hub.put(*five(apart=apart))
    hub.after(5)
    hub.leaves("mac")
    hub.to(AT + 500 * MINUTE)
    first = [f"mac{n}" for n in range(5)] if not apart else ["mac0"]
    assert hub.told == [("away", "mac", first)]


def test_back_and_all_of_them_worked_tells_nothing_more(hub: Hub) -> None:
    hub.put(*five())
    hub.after(5)
    hub.leaves("mac")
    hub.to(AT + 30 * MINUTE)
    hub.comes("mac", *[working(f"mac{n}", "mac") for n in range(5)])
    hub.after(60)
    assert len(hub.told) == 1


@pytest.mark.parametrize("left", [1, 2])
def test_back_and_some_have_not_gone_on_is_one_push_for_them(hub: Hub, left: int) -> None:
    hub.put(*five())
    hub.after(5)
    hub.leaves("mac")
    hub.to(AT + 30 * MINUTE)
    done = [working(f"mac{n}", "mac") for n in range(left, 5)]
    hub.comes("mac", *done, *five(wait="stale")[:left])
    hub.after(1.5)
    assert len(hub.told) == 1  # two minutes first
    hub.after(60)
    assert hub.told[1:] == [("back", "mac", [f"mac{n}" for n in range(left)])]


def test_a_laptop_that_wakes_with_all_stale_sends_one(hub: Hub) -> None:
    """Asleep before the time and back before it is over: none went for its absence."""
    hub.put(*five())
    hub.after(5)
    hub.leaves("mac")
    hub.to(AT + 5 * MINUTE)
    hub.comes("mac", *five(wait="stale"))
    hub.after(60)
    assert hub.told == [("back", "mac", [f"mac{n}" for n in range(5)])]


def test_two_computers_have_one_each(hub: Hub) -> None:
    hub.put(*five("mac"), *five("box"))
    hub.after(5)
    hub.leaves("mac")
    hub.leaves("box")
    hub.to(AT + 60 * MINUTE)
    assert sorted((kind, str(computer), len(ids)) for kind, computer, ids in hub.told) == [
        ("away", "box", 5),
        ("away", "mac", 5),
    ]


def test_a_link_that_breaks_for_a_minute_tells_nothing_untrue(hub: Hub) -> None:
    hub.put(limited(computer="mac"))
    hub.to(AT + 9.5 * MINUTE)
    hub.leaves("mac")
    hub.after(1)
    assert hub.told == []
    hub.comes("mac", limited(computer="mac"))
    hub.after(10)
    assert hub.told == [("one", "mac", ["a"])]


def test_a_short_link_or_a_restart_within_an_absence_begins_no_new_one(hub: Hub) -> None:
    hub.put(*five(apart=60))
    hub.after(5)
    hub.leaves("mac")
    hub.to(AT + 15 * MINUTE)
    hub.comes("mac")
    hub.after(1)
    hub.leaves("mac")
    hub.after(5)
    hub.restart()
    hub.to(AT + 400 * MINUTE)
    assert hub.told == [("away", "mac", ["mac0"])]


def test_a_link_that_breaks_every_minute_is_back_after_two(hub: Hub) -> None:
    hub.put(*five())
    hub.after(5)
    hub.leaves("mac")
    hub.to(AT + 30 * MINUTE)
    hub.comes("mac", *five(wait="stale"))
    for _ in range(3):
        hub.after(0.5)
        hub.leaves("mac")
        hub.after(0.5)
        hub.comes("mac", *five(wait="stale"))
    assert [kind for kind, _, _ in hub.told] == ["away", "back"]


def test_what_is_over_after_the_two_minutes_goes_by_itself(hub: Hub) -> None:
    hub.put(*five())
    hub.after(5)
    hub.leaves("mac")
    hub.to(AT + 30 * MINUTE)
    later = hub.now + 20 * MINUTE
    hub.comes("mac", *five(wait="stale")[:3], *[limited(f"mac{n}", "mac", at=later) for n in (3, 4)])
    hub.after(5)
    assert hub.told[1:] == [("back", "mac", ["mac0", "mac1", "mac2"])]
    hub.after(60)
    assert sorted(hub.told[2:]) == [("one", "mac", ["mac3"]), ("one", "mac", ["mac4"])]


def test_one_quiet_when_over_offline_is_not_told_later(hub: Hub) -> None:
    hub.levels["a"] = NotifyLevel.OFF
    hub.put(limited(computer="mac"))
    hub.after(5)
    hub.leaves("mac")
    hub.to(AT + 30 * MINUTE)
    hub.levels["a"] = NotifyLevel.ALL
    hub.after(5)
    hub.comes("mac", limited(computer="mac", wait="stale"))
    hub.after(60)
    assert hub.told == []


def test_one_told_before_its_computer_left_is_not_told_again(hub: Hub) -> None:
    hub.put(limited(computer="mac"))
    hub.to(AT + 11 * MINUTE)
    hub.leaves("mac")
    hub.after(60)
    hub.comes("mac", limited(computer="mac"))
    hub.after(60)
    assert hub.told == [("one", "mac", ["a"])]


def test_a_second_absence_with_a_new_limit_has_its_own(hub: Hub) -> None:
    hub.put(limited(computer="mac"))
    hub.after(5)
    hub.leaves("mac")
    hub.to(AT + 30 * MINUTE)
    hub.comes("mac", working("a", "mac"))
    hub.after(5)
    later = AT + 300 * MINUTE
    hub.put(limited(computer="mac", since=hub.now, at=later))
    hub.leaves("mac")
    hub.to(later + 30 * MINUTE)
    assert hub.told == [("away", "mac", ["a"])] * 2


def test_a_new_limit_told_just_before_it_left_is_a_new_one(hub: Hub) -> None:
    """Its computer came, said so and left between two looks."""
    hub.put(limited(computer="mac"))
    hub.to(AT + 11 * MINUTE)
    later = AT + 300 * MINUTE
    hub.sessions["a"] = limited(computer="mac", since=hub.now, at=later)
    hub.leaves("mac")
    hub.to(later + 11 * MINUTE)
    assert hub.told == [("one", "mac", ["a"]), ("away", "mac", ["a"])]


def test_one_set_to_no_pushes_is_not_counted(hub: Hub) -> None:
    hub.levels["mac2"] = NotifyLevel.OFF
    hub.put(*five())
    hub.after(5)
    hub.leaves("mac")
    hub.to(AT + 30 * MINUTE)
    assert hub.told == [("away", "mac", ["mac0", "mac1", "mac3", "mac4"])]


@pytest.mark.parametrize("restarted", [False, True])
@pytest.mark.parametrize(
    "last", [working("a", "mac"), session(id="a", name="name-a").model_copy(update={"node": "mac"}),
             limited("a", "mac", "cancelled", None), limited("a", "mac", "stopped", None)],
    ids=["busy", "idle", "cancelled", "stopped"],
)  # fmt: skip
def test_what_it_said_just_before_it_left_is_heard(hub: Hub, last: Session, restarted: bool) -> None:
    """Between two looks: it is no less its computer's last word."""
    hub.put(limited(computer="mac"))
    hub.after(5)
    hub.sessions["a"] = last
    hub.leaves("mac")
    if restarted:
        hub.restart()
    hub.look()
    assert hub.over.rows() == [] and hub.over.continues(hub.sessions["a"]) is None
    hub.to(AT + 60 * MINUTE)
    assert hub.told == []


def test_a_computer_taken_off_the_hub_takes_its_rows_along(hub: Hub) -> None:
    hub.put(*five())
    hub.sessions.clear()
    del hub.here["mac"]
    hub.to(AT + 30 * MINUTE)
    assert hub.told == [] and hub.over.rows() == []
