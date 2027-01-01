"""Which pushes come of a session the owner asked to resume after a usage limit (`sessions/resumes_told.py`): one of a
kind a row, and one for a computer that is offline or back, together with those whose agents wait by themselves. By a
clock that goes by hand. Made-up data only."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import NotifyLevel, ResumeWhy, Session
from muxtower.sessions.resumes import Resumes
from muxtower.sessions.resumes_store import Resume, ResumesStore
from muxtower.sessions.resumes_told import Telling
from tests.test_limits_over import AT, MINUTE, START, limited
from tests.test_limits_told import ALONE, ALONE_AWAY, Told
from tests.test_resumes import DUE, asked, at_work, stuck

HOUR = 60 * MINUTE
LATE = "The limit was over long ago, so it did not continue by itself."
UNSENT = "The limit is over. There is unsent text in the terminal: send or clear it, then it continues."
MAYBE = "The limit is over. It may have continued. Open the terminal to see."


class Asked(Told):
    """With the rows of those the owner asked for. What types is not there: each row is put as it would leave it."""

    def restart(self) -> None:
        super().restart()
        self.resumes = Resumes(ResumesStore(self.db), lambda: self.now, lambda _s: None, lambda: False)
        self.over.resumes = self.resumes

    def find(self, sid: str) -> Session | None:
        found = self.sessions.get(sid)
        if found is None:
            return None
        return found.model_copy(update={"continues": self.resumes.continues(found, self.over.continues(found))})

    def look(self) -> None:
        self.resumes.follow(list(self.sessions.values()), self.here, self.kept, self.resumes.count())
        super().look()

    def asks(self, *sessions: Session, **over: Any) -> None:
        for one in sessions:
            self.resumes.put(asked(one, **over))
        self.put(*sessions)

    def row(self, sid: str = "a") -> Resume:
        return next(row for row in self.resumes.store.all() if row.session_id == sid)

    def becomes(self, state: Any, sid: str = "a", typed_at: datetime | None = None) -> None:
        from dataclasses import replace

        self.resumes.put(replace(self.row(sid), state=state, typed_at=typed_at))

    def blocked(self, why: ResumeWhy | None, sid: str = "a") -> None:
        self.resumes.block(self.row(sid), why)

    @property
    def said(self) -> list[tuple[str, str]]:
        return [(one["title"], one["body"]) for one in self.sent]


@pytest.fixture
def hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Asked:
    return Asked(tmp_path, monkeypatch)


def laptop(count: int, first: int = 0) -> list[Session]:
    return [stuck(f"s{n}", computer="mac") for n in range(first, first + count)]


def back(hub: Asked, *sessions: Session) -> None:
    hub.comes("mac", *sessions)
    hub.after(3)


# --- one by itself -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("typed", [False, True])
def test_over_is_told_once_ten_minutes_after_its_time_or_its_typing(hub: Asked, typed: bool) -> None:
    hub.asks(stuck())
    since = DUE
    if typed:
        since = DUE + 5 * MINUTE
        hub.to(since)
        hub.becomes("typed", typed_at=since)
    hub.to(since + 9.5 * MINUTE)
    assert hub.said == []
    hub.to(since + 10 * MINUTE)
    assert hub.said == [("name-a", ALONE)] and hub.sent[0]["kind"] == "attention" and hub.row().told == {"over"}
    hub.restart()
    hub.after(60)
    assert len(hub.sent) == 1


def test_its_turn_in_time_tells_nothing(hub: Asked) -> None:
    hub.asks(stuck())
    hub.to(DUE + 9 * MINUTE)
    hub.put(at_work(stuck()))
    hub.after(60)
    assert hub.said == [] and hub.resumes.rows() == []


@pytest.mark.parametrize(
    ("why", "words"),
    [
        ("draft", UNSENT),
        ("menu", "The limit is over. A menu is open in the terminal. Answer what it asks there, then it continues."),
        ("unseen", "The limit is over. The terminal's input box is not showing. Open the terminal to see why."),
        ("running", "The limit is over. An agent that this session started may still be running. Have a look and "
                    "resume it, or it continues once that is done."),
        ("held", "The limit is over. A message of yours waits to be sent. Send it, or drop it and the session "
                 "continues by itself."),
    ],
)  # fmt: skip
def test_what_blocks_it_is_told_after_a_minute_of_it_once(hub: Asked, why: ResumeWhy, words: str) -> None:
    hub.asks(stuck())
    hub.to(DUE)
    hub.blocked(why)
    hub.after(0.5)
    hub.blocked(why)  # looked at again
    hub.after(0.25)
    assert hub.said == []
    hub.after(0.25)
    assert hub.said == [("name-a", words)]
    hub.blocked("menu" if why == "draft" else "draft")
    hub.after(60)
    assert len(hub.sent) == 1


def test_the_minute_begins_anew_once_it_was_cleared(hub: Asked) -> None:
    hub.asks(stuck())
    hub.to(DUE)
    hub.blocked("draft")
    hub.after(0.75)
    hub.blocked(None)
    hub.blocked("draft")
    hub.after(0.75)
    assert hub.said == []
    hub.after(0.25)
    assert hub.said == [("name-a", UNSENT)]


def test_not_known_is_told_at_once_and_never_as_over(hub: Asked) -> None:
    hub.asks(stuck())
    hub.to(DUE + MINUTE)
    hub.becomes("not_known", typed_at=DUE)
    hub.look()
    assert hub.said == [("name-a", MAYBE)]
    hub.after(60)
    assert len(hub.sent) == 1


IN_THE_BOX = (
    "The limit is over. muxtower's line was typed in the terminal but not sent. Send or clear what is in the input box."
)


def test_typed_and_not_sent_is_told_once_and_nothing_after_it(hub: Asked) -> None:
    hub.asks(stuck())
    hub.to(DUE)
    hub.becomes("unsent", typed_at=DUE)
    hub.look()
    assert hub.said == [("name-a", IN_THE_BOX)]
    for empty in (True, False, True):
        hub.resumes.clear(hub.row(), empty)
        hub.after(20)
    hub.restart()
    hub.after(13 * 60)
    assert len(hub.sent) == 1 and hub.row().told == {"unsent"}


def test_typed_and_not_sent_of_one_that_went_offline_is_told_once_back(hub: Asked) -> None:
    """Not among those that may have continued."""
    hub.asks(*laptop(1))
    hub.to(DUE)
    hub.leaves("mac")
    hub.becomes("unsent", "s0", typed_at=DUE)
    hub.after(60)
    assert hub.said == []
    back(hub, *laptop(1))
    assert hub.said == [("name-s0", IN_THE_BOX)]
    hub.after(60)
    assert len(hub.sent) == 1


def test_typed_and_not_sent_is_never_called_over_while_it_is_not_listed(hub: Asked) -> None:
    """Its computer was away when the hub began: known by its row alone."""
    hub.asks(*laptop(1))
    hub.becomes("unsent", "s0", typed_at=DUE)
    hub.leaves("mac")
    hub.sessions.clear()
    hub.restart()
    hub.to(DUE + HOUR)
    assert hub.said == [] and hub.row("s0").told == frozenset()


def test_a_dialog_over_it_has_a_push_of_its_own(hub: Asked) -> None:
    hub.asks(stuck())
    hub.put(at_work(stuck(), AgentState.NEEDS_PERMISSION))
    hub.to(DUE + 20 * MINUTE)
    assert hub.said == [] and hub.row().told == frozenset()
    hub.put(stuck())
    assert hub.said == [("name-a", ALONE)]


def test_one_set_to_no_pushes_is_marked_and_never_told_late(hub: Asked) -> None:
    hub.levels["a"] = NotifyLevel.OFF
    hub.asks(stuck())
    hub.to(DUE + 20 * MINUTE)
    hub.levels.clear()
    hub.after(60)
    assert hub.said == [] and hub.row().told == {"over"}


def test_one_tapped_after_the_list_was_made_is_not_judged_by_it(hub: Asked) -> None:
    hub.sessions = {"a": stuck()}
    hub.to(DUE + 20 * MINUTE)
    count = hub.resumes.count()
    hub.resumes.put(asked(stuck()))
    assert hub.over.look(list(hub.sessions.values()), hub.here, hub.kept, count) == []


def test_marked_and_not_kept_is_not_told(hub: Asked, monkeypatch: pytest.MonkeyPatch) -> None:
    """Both tables are written together: neither is half done."""
    hub.asks(stuck())
    hub.put(limited("b"))
    hub.now = DUE + 20 * MINUTE

    def full(*_: Any) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as broken:
        broken.setattr(hub.resumes.store, "write", full)
        with pytest.raises(OSError, match="disk full"):
            hub.rounds.round()
    assert hub.said == [] and hub.row().told == frozenset()
    assert [row.pushed_at for row in hub.over.store.all()] == [row.pushed_at for row in hub.over.rows()] == [None]
    hub.look()
    assert sorted(hub.said) == [("name-a", ALONE), ("name-b", ALONE)]


# --- beside its agent's own wait -------------------------------------------------------------------------------


def test_where_it_stands_its_agents_own_row_tells_nothing(hub: Asked) -> None:
    """Over at once, as its agent slept through the reset; and the owner tapped before its push went."""
    stale = stuck(wait="stale", at=AT)
    hub.now = AT
    hub.asks(stale, due_at=AT, tapped_at=AT, at_once=True)
    hub.after(9.5)
    assert hub.said == [] and [row.pushed_at for row in hub.over.rows()] == [AT]
    hub.after(0.5)
    assert hub.said == [("name-a", ALONE)]
    hub.after(60)
    assert len(hub.sent) == 1


# --- a computer that is offline, and back ----------------------------------------------------------------------


def test_offline_they_go_in_the_one_push_of_their_computer(hub: Asked) -> None:
    hub.asks(*laptop(2))
    hub.leaves("mac")
    hub.to(DUE + 2 * HOUR)
    [one] = hub.sent
    words = "The limit is over for 2 sessions. This computer is offline, so they may have continued or not."
    assert (one["kind"], one["title"], one["body"]) == ("limit_over", "Ada's laptop", words)
    assert all(hub.row(f"s{n}").away_at and not hub.row(f"s{n}").told for n in range(2))
    hub.restart()
    hub.after(60)
    assert len(hub.sent) == 1


def test_an_absence_has_one_push_whoever_goes_on_there(hub: Asked) -> None:
    """Two set, three that wait by themselves. The set ones are over three minutes later: they are counted once back."""
    hub.asks(*laptop(2))
    agents = [limited(f"s{n}", computer="mac") for n in range(2, 5)]
    hub.put(*agents)
    hub.leaves("mac")
    hub.to(DUE + 2 * HOUR)
    words = "The limit is over for 3 sessions. This computer is offline, so they may have continued or not."
    assert hub.said == [("Ada's laptop", words)]
    back(hub, *laptop(2), *agents)
    assert hub.said[1:] == [("Ada's laptop", "The limit is over, and 5 sessions have not continued.")]


def test_back_it_may_be_told_of_the_next_absence(hub: Asked) -> None:
    hub.asks(*laptop(2))
    hub.leaves("mac")
    hub.to(DUE + HOUR)
    back(hub, *laptop(2))
    assert len(hub.sent) == 2 and not any(row.away_at for row in hub.resumes.rows())


def test_quiet_when_over_offline_is_not_told_later(hub: Asked) -> None:
    hub.levels["s0"] = NotifyLevel.OFF
    hub.asks(*laptop(1))
    hub.leaves("mac")
    hub.to(DUE + HOUR)
    hub.levels.clear()
    hub.after(60)
    back(hub, *laptop(1))
    assert hub.said == []


def test_late_and_gone_again_is_told_once_back(hub: Asked) -> None:
    hub.asks(*laptop(1), state="late")
    hub.leaves("mac")
    hub.after(60)
    assert hub.said == []
    back(hub, *laptop(1))
    assert hub.said == [("name-s0", LATE)]


def test_what_was_seen_there_just_now_does_not_wait_for_the_two_minutes(hub: Asked) -> None:
    hub.asks(*laptop(1))
    hub.leaves("mac")
    hub.after(5)
    hub.comes("mac", *laptop(1))
    hub.becomes("not_known", "s0", typed_at=hub.now)
    hub.look()
    assert hub.said == [("name-s0", MAYBE)]


def test_one_gone_for_certain_is_not_told_before_its_row_goes(hub: Asked) -> None:
    hub.asks(stuck())
    hub.to(DUE)
    hub.sessions.clear()
    hub.now = DUE + 20 * MINUTE
    hub.rounds.round()
    assert hub.said == [] and hub.row().told == frozenset()


def test_one_alone_offline_is_named(hub: Asked) -> None:
    hub.asks(*laptop(1))
    hub.leaves("mac")
    hub.to(DUE + HOUR)
    assert hub.said == [("name-s0", ALONE_AWAY)]


def test_back_what_still_stands_is_in_one_push(hub: Asked) -> None:
    hub.asks(*laptop(2))
    hub.put(limited("s2", computer="mac"))
    hub.leaves("mac")
    hub.to(DUE + HOUR)
    back(hub, *laptop(2), limited("s2", computer="mac"))
    words = "The limit is over, and 3 sessions have not continued."
    assert hub.said[1:] == [("Ada's laptop", words)]
    assert not any(row.away_at for row in hub.resumes.rows())
    hub.after(60)
    assert len(hub.sent) == 2


def test_back_and_at_work_tells_nothing_more(hub: Asked) -> None:
    hub.asks(*laptop(2))
    hub.leaves("mac")
    hub.to(DUE + HOUR)
    back(hub, *(at_work(one) for one in laptop(2)))
    assert len(hub.sent) == 1


@pytest.mark.parametrize("told", [True, False])
def test_late_ones_are_in_one_push_after_the_return_also_where_one_went_for_the_absence(hub: Asked, told: bool) -> None:
    hub.asks(*laptop(3))
    if told:
        hub.leaves("mac")
        hub.to(DUE + 13 * HOUR)
    assert len(hub.sent) == told
    hub.now = DUE + 13 * HOUR
    hub.sender.sent.clear()
    if not told:  # the hub was off all that time
        hub.restart()
    hub.comes("mac", *laptop(3))
    for n in range(3):
        hub.becomes("late", f"s{n}")
    hub.after(1)
    assert hub.said == []
    hub.after(2)
    words = "The limit was over long ago, so 3 sessions did not continue by themselves."
    assert hub.said == [("Ada's laptop", words)]
    hub.leaves("mac")
    hub.after(60)
    back(hub, *laptop(3))
    hub.after(60)
    assert len(hub.sent) == 1


def test_late_ones_with_another_have_the_common_words(hub: Asked) -> None:
    hub.asks(*laptop(2))
    hub.put(limited("s2", computer="mac"))
    hub.leaves("mac")
    hub.to(DUE + 13 * HOUR)
    hub.sender.sent.clear()
    hub.comes("mac", *laptop(2), limited("s2", computer="mac"))
    for n in range(2):
        hub.becomes("late", f"s{n}")
    hub.after(3)
    assert hub.said == [("Ada's laptop", "The limit is over, and 3 sessions have not continued.")]


def test_late_alone_is_named_and_of_the_hubs_own_machine_each(hub: Asked) -> None:
    hub.asks(*laptop(1), state="late")
    hub.asks(stuck("a"), stuck("b"), state="late")
    hub.restart()
    hub.after(3)
    assert sorted(hub.said) == [("name-a", LATE), ("name-b", LATE), ("name-s0", LATE)]


@pytest.mark.parametrize("before", ["blocked", "over"])
def test_late_after_another_push_of_it_tells_nothing(hub: Asked, before: str) -> None:
    hub.asks(stuck(), told=frozenset({before}))
    hub.becomes("late")
    hub.after(10)
    assert hub.said == [] and hub.row().told == {before, "late"}


# --- its failure's own push ------------------------------------------------------------------------------------


def fails_anew(hub: Asked, minutes: float) -> Session:
    hub.now += minutes * MINUTE
    since, at = hub.now, hub.now + 5 * HOUR
    return stuck(since=since, resets=at)


def test_set_its_failure_is_told_no_more_and_cancelled_not_again(hub: Asked) -> None:
    hub.put(stuck())
    assert hub.push.notify("a") == 1
    hub.asks(stuck())
    assert hub.push.notify("a") == 0
    hub.restart()
    hub.put(stuck())
    assert hub.push.notify("a") == 0  # nor after a restart, which forgets what was told
    assert hub.push._is_settled("a", 0) is True


def test_cancelled_has_no_new_push(hub: Asked) -> None:
    hub.put(stuck())
    hub.push.notify("a")
    hub.asks(stuck())
    hub.resumes.drop(hub.row())
    hub.look()
    assert hub.push.notify("a") == 0 and len(hub.sent) == 1


def test_a_new_limit_after_it_is_told_once(hub: Asked) -> None:
    """By its kind alone it would be the same again, and nobody would be told."""
    hub.put(stuck())
    hub.push.notify("a")
    hub.asks(stuck())
    hub.to(DUE)
    hub.becomes("typed", typed_at=DUE)
    hub.look()
    again = fails_anew(hub, 3)
    hub.put(again)
    assert hub.resumes.rows() == []
    assert (hub.push.notify("a"), hub.push.notify("a")) == (1, 0)
    hub.put(fails_anew(hub, 30))
    assert hub.push.notify("a") == 0  # and from then on as any failure that comes again
    assert again.pending is not None and again.pending.error is not None
    assert again.pending.error.kind == ErrorKind.USAGE_LIMIT


def test_a_new_limit_is_told_once_though_the_old_row_still_stands(hub: Asked) -> None:
    """Told of just before the row goes: the next look names the old failure once more."""
    hub.put(stuck())
    hub.push.notify("a")
    hub.asks(stuck())
    hub.to(DUE)
    hub.becomes("typed", typed_at=DUE)
    hub.look()
    hub.sessions["a"] = fails_anew(hub, 3)
    assert hub.push.notify("a") == 1
    hub.rounds.round()
    assert len(hub.resumes.rows()) == 1 and hub.push.notify("a") == 0


# --- taken away, and the clock ---------------------------------------------------------------------------------


def test_the_push_of_a_computer_goes_once_it_is_back_and_that_after_its_return_once_all_went_on(hub: Asked) -> None:
    hub.asks(*laptop(2))
    hub.leaves("mac")
    hub.to(DUE + HOUR)
    away = hub.now.timestamp()
    assert not hub.rounds.settled("mac", (DUE + 10 * MINUTE).timestamp())
    hub.comes("mac", *laptop(2))
    hub.after(2)
    told = hub.now.timestamp()
    assert hub.rounds.settled("mac", away) and not hub.rounds.settled("mac", told)
    hub.put(*(at_work(one) for one in laptop(2)))
    assert hub.rounds.settled("mac", told)


def test_it_wakes_for_what_the_clock_alone_changes(hub: Asked) -> None:
    hub.asks(stuck())
    hub.to(DUE)
    assert hub.rounds.next_look() == DUE + 10 * MINUTE
    hub.blocked("draft")
    assert hub.rounds.next_look() == DUE + MINUTE


def test_a_list_is_made_only_while_something_stands(hub: Asked) -> None:
    hub.lists = 0
    hub.put(stuck())
    assert hub.lists == 0
    hub.asks(stuck())
    assert hub.lists == 1


def test_not_listed_yet_its_notification_stays(hub: Asked) -> None:
    hub.asks(*laptop(1))
    hub.leaves("mac")
    hub.to(DUE + HOUR)
    hub.sessions.clear()
    hub.restart()
    assert hub.over.is_over("s0")
    hub.look()
    assert hub.over.is_over("s0") and timedelta(0) < hub.now - START


@pytest.mark.parametrize("blocked", [False, True])
def test_a_time_that_comes_while_it_looks_is_not_passed_over(
    hub: Asked, monkeypatch: pytest.MonkeyPatch, blocked: bool
) -> None:
    """Theirs are judged a moment before the look goes by the clock itself."""
    hub.asks(stuck())
    hub.to(DUE)
    if blocked:
        hub.blocked("draft")
    due = DUE + (MINUTE if blocked else 10 * MINUTE)
    hub.to(due - timedelta(milliseconds=2))
    telling = hub.resumes.telling

    @contextmanager
    def late(*args: Any) -> Iterator[Telling]:
        with telling(*args) as theirs:
            hub.now = due
            yield theirs

    monkeypatch.setattr(hub.resumes, "telling", late)
    hub.look()
    assert hub.said == [] and hub.rounds._rest() == 0
    hub.look()
    assert len(hub.said) == 1
