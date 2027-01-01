"""What a session still runs in the background, read off the status bar under its input box and only shown: what it is
doing, what is delivered to it and what the owner is told are the same with the line and without."""

from collections.abc import Callable
from itertools import product
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.matching import TIMED_OUT
from muxtower.nodes.source import NodeSource
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.running import may_ask
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.live import Effective, HookState, ScreenState, merge
from muxtower.sessions.models import Session
from muxtower.sessions.turns import SETTLE_SECONDS, TurnWatcher
from tests import background_captures, screens, shell_captures
from tests.fakes import FakeTmux
from tests.test_first_message import WORDS, Started, _arrived_once
from tests.test_nodes import nodes, report
from tests.test_side_pane import EDGE
from tests.test_side_pane import IDLE as BESIDE_A_PANE

RUNTIMES = load_runtimes(None)
CLAUDE = RUNTIMES["claude-code"]
STALE, HIDDEN = CLAUDE.config.busy_stale_seconds, CLAUDE.config.busy_stale_hidden
RULE = "─" * 80
PLAIN = "⏵⏵ auto mode on (shift+tab to cycle)"
SHELL = "⏵⏵ auto mode on · 1 shell · ↓ to manage"


def screen(status: str, draft: str = "", above: str = "● Done.\n", top: str = RULE) -> str:
    return f"{above}\n{top}\n❯\u00a0{draft}\n{RULE}\n  {status}\n"


# --- the reader -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("shown", [background_captures.IDLE_120, background_captures.IDLE_100, screens.DONE_QUOTING])
def test_a_shell_is_told_at_its_prompt(shown: str) -> None:
    assert CLAUDE.background_tasks_of(shown) == ["1 shell"]


def test_a_bar_cut_in_a_narrow_pane_says_nothing() -> None:
    assert "1 shell · ↓ to ma…" in background_captures.IDLE_40
    assert CLAUDE.background_tasks_of(background_captures.IDLE_40) == []


@pytest.mark.parametrize(  # made up, in the form of the real ones: no capture of these is kept
    ("status", "found"),
    [
        ("⏵⏵ auto mode on · 1 shell, 1 monitor · ↓ to manage", ["1 shell", "1 monitor"]),
        ("⏵⏵ auto mode on · 1 shell · ↓ to manage · esc to interrupt", ["1 shell"]),
        ("⏵⏵ auto mode on · 12 shells · 2 local agents · ↓ to manage", ["12 shells", "2 local agents"]),
        ("1 shell · ↓ to manage", ["1 shell"]),
        (
            "⏵⏵ auto mode on · 1 shell, 1 monitor, 2 agents, 3 tasks, 1 cron job · ↓ to manage",
            ["1 shell", "1 monitor", "2 agents", "3 tasks"],  # four at most
        ),
    ],
)
def test_what_runs_is_told_by_count_and_kind(status: str, found: list[str]) -> None:
    assert CLAUDE.background_tasks_of(screen(status)) == found


def test_during_work_it_is_told_too() -> None:
    working = screens.BUSY_BOX.replace(PLAIN, SHELL)
    assert working != screens.BUSY_BOX and CLAUDE.classify(working).state == AgentState.BUSY
    assert CLAUDE.background_tasks_of(working) == ["1 shell"]
    assert CLAUDE.background_tasks_of(screens.BUSY_BOX) == []


@pytest.mark.parametrize(
    "shown",
    [
        screens.STATUS_BAR_ONLY,  # no box: words of the conversation cannot be told from the bar
        screens.ASK_TABS_TALL_STATUS,  # a dialog in the box's place, the bar under it
        screen(PLAIN, above="● It says:\n\n  ⏵⏵ auto mode on · 1 shell · ↓ to manage\n"),
        screen(PLAIN, above="● Done.\n\n✻ Worked for 12s · done 9:12 AM · 1 shell still running\n"),
        screen(PLAIN, draft="1 shell · ↓ to manage"),
        screen(PLAIN, draft=f"look:\n  {SHELL}"),
        screen(PLAIN + "\n  main · 3 agents · 40% left"),  # an owner's own status line
        screen(SHELL.replace("1 shell", "3 agents").replace(" · ↓ to manage", "")),
        screen("⏵⏵ auto mode on · 0 shells · ↓ to manage"),
        screen("⏵⏵ auto mode on · 1 secret plan · ↓ to manage"),  # none of the words it knows
        screen("⏵⏵ auto mode on · 1 shell: npm run dev · ↓ to manage"),
    ],
    ids=["no box", "a dialog", "a reply", "the turn's line", "the draft", "a longer draft", "a status line",
         "no hint", "none", "other words", "a command"],
)  # fmt: skip
def test_the_words_anywhere_else_are_no_task(shown: str) -> None:
    assert CLAUDE.background_tasks_of(shown) == []


MODES = ["⏵⏵ auto mode on", "⏵⏵ accept edits on", "⏵⏵ bypass permissions on", "⏸ plan mode on"]


def cut(bar: str, width: int) -> str:
    return screen(bar if len(bar) + 2 <= width else bar[: width - 3] + "…", top="─" * width).replace(RULE, "─" * width)


@pytest.mark.parametrize("width", [35, 45, 56, 70])
@pytest.mark.parametrize("mode", MODES)
def test_a_helper_is_known_also_where_a_narrow_pane_cuts_the_bar(mode: str, width: int) -> None:
    """Made up, as its real bar is cut at 40 columns (`IDLE_40`). For the one question before a resume."""
    asks = lambda what: CLAUDE.helpers_may_run(cut(f"{mode} · {what} · ↓ to manage", width))  # noqa: E731
    assert asks("1 agent") and asks("2 tasks") and asks("1 background agent")
    assert not asks("1 shell") and not asks("2 monitors")
    # What stands behind a shell whose own word is cut is not told: the one that stays unknown.
    assert asks("1 shell, 1 agent") or (width == 35 and "bypass" in mode)
    for idle in ("", " (shift+tab to cycle)", " · ? for shortcuts · ← for agents"):
        assert not CLAUDE.helpers_may_run(cut(mode + idle, width))


def test_a_helper_is_looked_for_only_in_the_bars_own_line() -> None:
    assert not CLAUDE.helpers_may_run(screen(PLAIN + "\n  main · 3 agents · 40% left\n  12 files · 2 ag…"))
    assert not CLAUDE.helpers_may_run(screen("⏵⏵ auto mode on · 12 files"))
    assert CLAUDE.helpers_may_run(screen("⏵⏵ auto mode on · 1 secret plan · ↓ to manage"))  # no word it knows
    assert CLAUDE.helpers_may_run(screen("1 agent · ↓ to manage"))  # no mark, and the whole hint
    assert not CLAUDE.helpers_may_run(background_captures.IDLE_40)
    assert CLAUDE.helpers_may_run(background_captures.IDLE_40.replace("1 shell · ↓", "1 agent · ↓"))
    assert CLAUDE.helpers_may_run("no box at all")  # not known
    assert not RUNTIMES["codex"].helpers_may_run("no box at all")  # its file says nothing of it


@pytest.mark.parametrize("told", ["1 shell", "2 bashes running", "1 monitor", "1 cron job", "1 background shell",
                                  "2 mon…", "1 she…", "1 cron j…", "1 shells…", "1 bash runn…"])  # fmt: skip
def test_what_never_asks(told: str) -> None:
    assert not may_ask([told]) and may_ask([told, "1 agent"])


@pytest.mark.parametrize("told", ["1 agent", "2 tasks", "1 local agent", "1 subagent", "1 widget", "1 …", "1 s…",
                                  "1 b…", "1 ba…", "1 background …", "1 ag…", "1 wid…", "1"])  # fmt: skip
def test_what_may_ask(told: str) -> None:
    assert may_ask([told])


def test_an_owners_status_line_beside_the_bar_adds_nothing() -> None:
    assert CLAUDE.background_tasks_of(screen(SHELL + "\n  main · 3 agents · 40% left")) == ["1 shell"]


def test_the_words_in_a_side_pane_are_no_task() -> None:
    """2.1.358 beside a plugin's pane: the same words in the pane, then in the bar under the box."""
    rows = BESIDE_A_PANE.split("\n")
    at = next(n for n, row in enumerate(rows) if row[EDGE:] == "│" or row[EDGE:].startswith("│ "))
    rows[at] = f"{rows[at][:EDGE]}│  1 shell · ↓ to manage"
    beside = "\n".join(rows)
    assert CLAUDE.background_tasks_of(beside) == []
    bar = next(row for row in reversed(rows) if row.strip())
    assert CLAUDE.background_tasks_of(beside.replace(bar, f"  {SHELL}")) == ["1 shell"]


@pytest.mark.parametrize(
    "shown",
    [
        screen(SHELL, top=f"{'─' * 30} Made-up worker with a long name for its session ─"),
        screen(SHELL, draft="\n  ".join(["half a draft", *(f"line {n} of it" for n in range(20))])),
        shell_captures.CLAUDE_EMPTY_110.replace("  ! for shell mode", f"  {SHELL}"),
    ],
    ids=["a named session", "a long draft", "shell mode"],
)
def test_the_box_is_found_as_ever(shown: str) -> None:
    assert SHELL in shown and CLAUDE.background_tasks_of(shown) == ["1 shell"]


def test_a_pattern_out_of_time_says_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    [pattern] = CLAUDE.background_task_patterns
    real, calls = pattern.search, []

    def second_never_ends(text: str) -> object:
        calls.append(text)
        return real(text) if len(calls) == 1 else TIMED_OUT

    monkeypatch.setattr(pattern, "search", second_never_ends)
    assert CLAUDE.background_tasks_of(screen("⏵⏵ auto mode on · 1 shell, 1 monitor · ↓ to manage")) == []
    assert len(calls) == 2  # half a list would be a wrong one


def test_only_claude_code_says_it(tmp_path: Path) -> None:
    for name, runtime in RUNTIMES.items():
        assert (runtime.config.background_tasks is not None) == (name == "claude-code"), name
    (tmp_path / "acme.toml").write_text('name = "acme"\nbinary = "acme"\n')
    assert load_runtimes(tmp_path)["acme"].background_tasks_of(background_captures.IDLE_120) == []


# --- what it changes: nothing -----------------------------------------------------------------------------------

BARE = {
    "idle": screen(PLAIN),
    "drafted": screen(PLAIN, draft="half a draft"),
    "at work": screens.BUSY_BOX,
    "a permission": screens.PERMISSION + f"\n  {PLAIN}\n",
    "queued": screens.QUEUED_TOOL,
}


def with_shell(shown: str) -> str:
    """The same screen, its bar with a shell."""
    rows = shown.rstrip("\n").split("\n")
    assert "⏵⏵" in rows[-1] or "⏸" in rows[-1], rows[-1]
    rows[-1] = f"  {SHELL}" + (" · esc to interrupt" if "esc to interrupt" in rows[-1] else "")
    return "\n".join(rows) + "\n"


@pytest.mark.parametrize("name", BARE)
def test_the_same_inputs_give_the_same_state_with_a_shell_and_without(name: str) -> None:
    """Every hook, on every screen, at every age."""
    seen = set()
    for hook, age in product((None, *AgentState), (1.0, STALE + 2, HIDDEN + 2)):
        found = [
            merge(
                HookState(hook, at=100.0) if hook else None,
                ScreenState(CLAUDE.classify(text, width=80), text, 101.0),
                101.0 + age,
                STALE,
                HIDDEN,
            )
            for text in (BARE[name], with_shell(BARE[name]))
        ]
        assert found[0] == found[1], (hook, age)
        seen.add(found[0].state)
    if name == "idle":
        assert {AgentState.IDLE, AgentState.BUSY, AgentState.NEEDS_PERMISSION} <= seen


class Pair:
    """Two sessions that go through the same, one with a shell in its bar the whole time."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, **more: object) -> None:
        self.app = app
        self.bare, self.shell = Started(app, tmux, **more), Started(app, tmux, **more)
        self.both = (self.bare, self.shell)

    def shows(self, shown: str) -> None:
        """One look at both: they need the owner both, or neither."""
        self.bare.pane.screen, self.shell.pane.screen = shown, with_shell(shown)
        needs = self.app.state.monitor.tick().attention
        assert set(needs) in (set(), {one.id for one in self.both})
        assert self.bare.view()["needs_attention"] == self.shell.view()["needs_attention"]
        assert self.shell.view()["background_tasks"] or "❯ 1." in shown
        assert self.bare.view()["background_tasks"] == []

    def hears(self, **event: str) -> None:
        for one in self.both:
            one.hears(**event)

    def says(self) -> Effective:
        bare, shell = (self.app.state.sessions.effective(self.app.state.sessions.record(s.id)) for s in self.both)
        assert bare == shell
        found: Effective = bare
        return found

    def older(self, seconds: float) -> None:
        for one in self.both:
            live = self.app.state.sessions.live_of(one.id)
            live.hook.at -= seconds
            live.screen.since -= seconds
        self.app.state.monitor.tick()


def test_a_turn_ends_and_asks_as_ever_with_a_shell_running(app: FastAPI, tmux: FakeTmux) -> None:
    pair, turns = Pair(app, tmux, images=[]), TurnWatcher()

    def finished(at: float) -> list[str]:
        views: list[Session] = [app.state.sessions.get(s.id) for s in pair.both]
        return list(turns.observe(views, at))

    pair.shows(BARE["idle"])
    finished(0)
    pair.hears(hook_event_name="UserPromptSubmit")
    pair.shows(BARE["at work"])
    assert pair.says().state == AgentState.BUSY and finished(1) == []
    pair.hears(hook_event_name="PermissionRequest", tool_name="Bash")
    pair.shows(BARE["a permission"])
    assert pair.says().state == AgentState.NEEDS_PERMISSION and pair.shell.view()["needs_attention"]
    pair.hears(hook_event_name="PostToolUse", tool_name="Bash")
    pair.shows(BARE["at work"])
    assert pair.says().state == AgentState.BUSY and finished(30) == []
    pair.hears(hook_event_name="Stop", last_assistant_message="Done.")
    pair.shows(BARE["idle"])
    assert not pair.shell.view()["needs_attention"]
    assert pair.says().state == AgentState.IDLE and finished(60) == []
    assert len(finished(60 + SETTLE_SECONDS)) == 2  # one notice each
    assert finished(500) == []


def test_a_working_hook_with_no_stop_ends_after_its_usual_time(app: FastAPI, tmux: FakeTmux) -> None:
    pair = Pair(app, tmux, images=[])
    pair.hears(hook_event_name="UserPromptSubmit")
    pair.shows(BARE["idle"])
    pair.older(STALE - 5)
    assert pair.says().state == AgentState.BUSY
    pair.older(10)
    assert pair.says().state == AgentState.IDLE


def test_a_held_task_and_a_held_first_message_go_in_with_a_shell_running(app: FastAPI, tmux: FakeTmux) -> None:
    pair, tasks = Pair(app, tmux, images=[]), app.state.team_tasks
    pair.hears(hook_event_name="PermissionRequest", tool_name="Bash")
    pair.shows(BARE["a permission"])
    for one in pair.both:
        tasks.send(None, "phone", one.id, "Then update the docs.", wait=False)
    tasks.deliver()
    assert [one.texts() for one in pair.both] == [[], []]
    pair.hears(hook_event_name="Stop")
    pair.shows(BARE["idle"])
    tasks.deliver()
    assert [len(one.texts()) for one in pair.both] == [1, 1]
    assert "Then update the docs." in pair.shell.texts()[0]

    first = Pair(app, tmux)
    assert first.shell.held() and WORDS not in first.shell.texts()
    first.shows(BARE["idle"])
    first.shows(BARE["idle"])
    for one in first.both:
        _arrived_once(one)


def test_a_change_of_the_count_alone_is_shown_and_told_to_nobody(app: FastAPI, tmux: FakeTmux) -> None:
    older, newer = Started(app, tmux, images=[]), Started(app, tmux, images=[])
    for one in (older, newer):
        one.shows(screen(SHELL))
    listed = older.client.get("/v1/sessions", headers=older.auth).json()
    hook = app.state.sessions.live_of(older.id).hook
    older.pane.screen = screen(SHELL.replace("1 shell", "2 shells, 1 monitor"))
    look = app.state.monitor.tick()
    assert look.sessions_changed and look.attention == []
    after = older.client.get("/v1/sessions", headers=older.auth).json()
    assert [s["id"] for s in after] == [s["id"] for s in listed]
    for was, now in zip(listed, after, strict=True):
        told = {k for k in was if was[k] != now[k]}
        assert told == ({"background_tasks"} if now["id"] == older.id else set())
    assert older.view()["background_tasks"] == ["2 shells", "1 monitor"]
    assert app.state.sessions.live_of(older.id).hook is hook
    assert not app.state.monitor.tick().sessions_changed


# --- where there is none ----------------------------------------------------------------------------------------


def test_it_goes_with_its_terminal_and_when_archived(app: FastAPI, tmux: FakeTmux) -> None:
    s = Started(app, tmux, images=[])
    s.shows(screen(SHELL))
    assert s.view()["background_tasks"] == ["1 shell"]
    record = app.state.sessions.record(s.id)
    app.state.sessions.note_terminal(record, closed=True)
    assert s.view()["background_tasks"] == []
    app.state.sessions.note_terminal(record, closed=False)
    s.shows(screen(SHELL))
    assert s.view()["background_tasks"] == ["1 shell"]
    s.client.post(f"/v1/sessions/{s.id}/archive", headers=s.auth)
    assert s.view()["archived_at"] and s.view()["background_tasks"] == []


def test_it_is_not_stored_and_is_read_anew_after_a_restart(make_app: Callable[..., FastAPI], tmux: FakeTmux) -> None:
    s = Started(make_app(), tmux, images=[])
    s.shows(screen(SHELL))
    assert s.view()["background_tasks"] == ["1 shell"]
    again = make_app()
    assert again.state.sessions.get(s.id).background_tasks == []
    again.state.monitor.tick()
    assert again.state.sessions.get(s.id).background_tasks == ["1 shell"]


@pytest.mark.parametrize("how", ["linked", "shared"])
def test_a_linked_pane_or_a_shared_thread_has_none(
    app: FastAPI, tmux: FakeTmux, how: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = Started(app, tmux, images=[])
    s.shows(screen(SHELL))
    live = app.state.sessions.live_of(s.id)
    if how == "linked":
        live.linked = True
    else:
        monkeypatch.setattr(type(live), "shared", property(lambda _: True))
    assert app.state.monitor.tick().sessions_changed
    assert s.view()["background_tasks"] == []


def test_a_node_s_go_over_the_link_and_not_while_it_is_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub, source, _ = nodes(tmp_path)
    name, _ = hub.claim("mac")
    assert isinstance(source, NodeSource)
    older = report(id="a2")
    del older["background_tasks"]  # a node from before the field
    hub.on_event(name, "sessions", [report(id="a1", background_tasks=["1 shell"]), older])
    assert source.get("mac~a1").offline and source.get("mac~a1").background_tasks == []
    monkeypatch.setattr(type(hub.all()[name]), "online", property(lambda _: True))
    assert source.get("mac~a1").background_tasks == ["1 shell"]
    assert source.get("mac~a2").background_tasks == []
    # An older hub reads a newer node's session: a field it does not know is no error.
    assert Session.model_validate({**report(id="a1"), "a_field_of_later": ["1 shell"]}).id == "a1"
