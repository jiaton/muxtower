"""The input box and what waits in the agent's queue are read where they are, however tall: no count of lines says how
far up to look. The same words quoted in a reply, an older message or a draft are neither."""

import asyncio
import logging
import time
from collections.abc import Callable
from importlib import resources
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.approval.auto import AutoApprover
from muxtower.errors import Conflict
from muxtower.matching import TIMED_OUT
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState, Queue
from muxtower.runtimes.spec import Runtime, load_runtimes
from muxtower.sessions.models import UpdateSession
from tests import screens
from tests.fakes import FakeTmux
from tests.screen_proof import redrawn
from tests.test_submit import Clock, after, given_up, launch, send

RUNTIMES = load_runtimes(None)
CLAUDE = RUNTIMES["claude-code"]
RULE = "─" * 60
HINT = "  ⎿  Queued · ctrl+x ctrl+s to send now\n"
CHORD = [("key", "C-x"), ("key", "C-s")]


# --- the queue ------------------------------------------------------------------------------------------------


def queued(lines: int, screen: str = screens.QUEUED_TOOL) -> str:
    """`screen` with its waiting message `lines` lines tall."""
    more = "".join(f"  and look at part {n} of the demo\n" for n in range(1, lines))
    return screen.replace("❯ Then open the pull request\n", f"❯ Then open the pull request\n{more}")


@pytest.mark.parametrize("width", [45, 60, 120])
@pytest.mark.parametrize("lines", [1, 29, 60, 200])
def test_a_queued_message_is_told_however_tall(lines: int, width: int) -> None:
    for screen, queue in ((screens.QUEUED_TOOL, Queue.READY), (screens.QUEUED_DRAFT, Queue.DRAFT)):
        assert CLAUDE.queue_of(redrawn(queued(lines, screen), width)) is queue


def test_two_waiting_and_what_is_left_to_do_under_the_spinner() -> None:
    two = queued(40).replace(HINT, "❯ And tag it\n" + "  with the made-up name\n" * 40 + HINT)
    assert CLAUDE.queue_of(two) is Queue.READY and CLAUDE.queue_of(screens.QUEUED_TODO) is Queue.READY


@pytest.mark.parametrize("lines", [1, 60])
def test_the_hint_quoted_elsewhere_is_no_queue(lines: int) -> None:
    waiting, taken = queued(lines), queued(lines, screens.QUEUED_TOOL.replace(HINT, ""))
    after_it = {
        "a reply under it": waiting.replace(HINT, f"{HINT}\n● It waits no more.\n"),
        "a newer message, taken": waiting.replace(HINT, f"{HINT}\n❯ And the docs\n"),
        "a reply that quotes it": taken.replace("\n❯ Then", f"\n{HINT}\n❯ Then"),
        "a draft that quotes it": taken.replace("❯ Press up to edit queued messages", f"❯ What is this?\n{HINT}  Hm"),
    }
    for why, screen in after_it.items():
        assert screen not in (waiting, taken) and CLAUDE.queue_of(screen) is Queue.NONE, why


def test_a_waiting_message_whose_first_line_is_off_the_screen_is_not_known() -> None:
    """A known limit (`docs/design.md`): it could be the end of anything."""
    assert CLAUDE.queue_of("\n".join(queued(60).splitlines()[10:]) + "\n") is Queue.NONE


def test_a_tall_one_is_sent_now_and_never_with_a_draft(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = queued(60)
    app.state.monitor.tick()
    [session] = client.get("/v1/sessions", headers=auth).json()
    assert session["queue"] == "ready"
    url = f"/v1/sessions/{session['id']}/send-now"
    assert client.post(url, headers=auth).status_code == 204 and pane.sent == CHORD
    pane.sent.clear()
    pane.screen = queued(60, screens.QUEUED_DRAFT)
    refused = client.post(url, headers=auth)
    assert refused.status_code == 409 and "text is typed" in refused.text and pane.sent == []


# --- a draft --------------------------------------------------------------------------------------------------


def _ruled(sign: str, foot: str) -> Callable[[list[str]], str]:
    def shown(lines: list[str]) -> str:
        typed = "\n".join([f"{sign} {lines[0]}", *(f"  {line}" for line in lines[1:])])
        return f"{RULE}\n{typed}\n{RULE}\n{foot}\n"

    return shown


def _framed(lines: list[str]) -> str:
    rows = "\n".join(f"  ┃  {line}" for line in lines)
    return f"\n  ┃\n{rows}\n  ┃\n  ┃  Build · some-model\n  ╹{'▀' * 60}\n   ~/demo      ctrl+p commands\n"


BOXES: dict[str, tuple[str, str, Callable[[list[str]], str]]] = {  # its command, its reply, its box
    "claude-code": ("claude", "● Done.\n\n", _ruled("❯", "  ? for shortcuts")),
    "codex": ("codex", "• Done.\n\n", _ruled("›", "  a-model default · ~/demo")),
    "antigravity": ("agy", "  Done.\n\n", _ruled(">", "? for shortcuts")),
    "opencode": ("opencode", "     Done.\n", _framed),
}
ASKS = {
    "claude-code": screens.PERMISSION,
    "codex": screens.CODEX_COMMAND,
    "antigravity": screens.AGY_COMMAND,
    "opencode": screens.CODEX_COMMAND,
}


@pytest.mark.parametrize("name", BOXES)
@pytest.mark.parametrize("lines", [1, 41, 60, 200])
def test_a_draft_that_quotes_a_dialog_is_a_draft_however_tall(
    app: FastAPI, tmux: FakeTmux, name: str, lines: int
) -> None:
    command, reply, box = BOXES[name]
    quote = ASKS[name].rstrip().splitlines()
    words = [f"word {n}" for n in range(lines)]
    pane = tmux.add_pane("default", "work", command)
    pane.screen = reply + box(["Look"])
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    if RUNTIMES[name].config.auto_approve_states:
        app.state.directory.local.update(record.id, UpdateSession(auto_approve=True))
    auto = AutoApprover(app.state.approvals, app.state.mcp.session_tools.audit)
    for draft in (["Look", *quote, *words], ["Look", *words, *quote], ["Look", *words, *quote, "What is it?"]):
        pane.screen = reply + box(draft)
        app.state.monitor.tick()
        assert RUNTIMES[name].classify(pane.screen).state not in APPROVABLE_STATES
        assert RUNTIMES[name].box_state((pane.screen, None)) is not BoxState.EMPTY
        assert RUNTIMES[name].parse_menu(pane.screen) is None
        asyncio.run(auto._try(record.id))
        for strict in (True, False):
            with pytest.raises(Conflict):
                app.state.approvals.approve(record.id, None, strict)
    assert pane.sent == []


@pytest.mark.parametrize("foot", ["", "  ? for shortcuts\n"], ids=["bare", "status"])
@pytest.mark.parametrize("top", [f"{RULE}\n❯ Look\n", f"─── ↑ 9 more {'─' * 47}\n  Look\n"], ids=["sign", "scrolled"])
def test_a_scrolled_draft_stays_one_while_its_lower_edge_is_broken_by_a_resize(top: str, foot: str) -> None:
    quote = "".join(f"  {line}\n" for line in screens.PERMISSION.rstrip().splitlines())
    edge = f"─── ↓ 7 more {'─' * 47}"
    for cut in range(1, len(edge)):
        for rest in {edge[cut:], edge[cut:].strip()}:  # a space it breaks at is drawn, or not
            screen = f"● Done.\n\n{top}{quote}{edge[:cut].rstrip()}\n{rest}\n{foot}"
            assert CLAUDE.classify(screen).state not in APPROVABLE_STATES, cut
            assert CLAUDE.parse_menu(screen) is None and CLAUDE.box_state((screen, None)) is not BoxState.EMPTY, cut


@pytest.mark.parametrize("width", [20, 30, 45, 80])
def test_nor_when_it_is_broken_in_many(width: int) -> None:
    """A wide pane made as narrow as a phone's."""
    quote = "".join(f"  {line}\n" for line in screens.PERMISSION.rstrip().splitlines())
    edge = f"─── ↓ 7 more {'─' * 187}"
    parts = "\n".join(edge[at : at + width].rstrip() for at in range(0, len(edge), width))
    screen = f"● Done.\n\n{RULE}\n❯ Look\n{quote}{parts}\n"
    assert CLAUDE.classify(screen).state not in APPROVABLE_STATES and CLAUDE.parse_menu(screen) is None
    for at in range(1, 13):  # broken in its count too, and again after that
        again = screen.replace(edge[:width].rstrip(), f"{edge[:at].rstrip()}\n{edge[at:width].strip()}")
        assert CLAUDE.classify(again).state not in APPROVABLE_STATES, at
    twice = screen.replace(edge[:width].rstrip(), "─── ↓ 7 mo\nre\n" + "─" * 7)  # in a word, and at a space
    assert CLAUDE.classify(twice).state not in APPROVABLE_STATES


@pytest.mark.parametrize("above", ["> Review this\n", "Earlier words\n> Review this\n"])
@pytest.mark.parametrize("asked", [screens.AGY_COMMAND, screens.AGY_QUESTION], ids=["command", "question"])
def test_a_dialog_right_under_an_earlier_message_is_told_and_offers_nothing(above: str, asked: str) -> None:
    """What is drawn from the pane's edge is no line of a draft."""
    found = RUNTIMES["antigravity"].classify(above + asked)
    assert found.state not in (AgentState.IDLE, AgentState.BUSY) and not found.options


@pytest.mark.parametrize("asked", [screens.AGY_COMMAND, screens.AGY_QUESTION], ids=["command", "question"])
def test_an_empty_box_that_stays_drawn_over_a_dialog_hides_none_of_it(asked: str) -> None:
    """Nor is the dialog's own cursor row a box, over a rule as it may be."""
    agy = RUNTIMES["antigravity"]
    alone = agy.classify(asked)
    under = agy.classify(screens.AGY_QUEUED + "\n" + asked)
    assert alone.state is under.state and alone.state not in (AgentState.IDLE, AgentState.BUSY)


@pytest.mark.parametrize("name", ["claude-code", "codex"])
def test_a_tall_message_of_muxtower_s_own_left_in_the_box_gets_its_enter_again(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, name: str
) -> None:
    clock = Clock()
    app.state.terminal.submits.clock = clock
    sid, pane = launch(client, auth, tmux, tmp_path, name)
    lines = [f"made-up line {n}" for n in range(60)]
    send(client, auth, sid, "\n".join(lines))
    _, reply, box = BOXES[name]
    pane.sent.clear()
    pane.screen = reply + box(lines)
    after(app, clock, 3.0)
    assert pane.sent == [("key", "Enter")]
    pane.sent.clear()
    pane.screen = reply + box([*lines, "and a word of the owner's"])
    given_up(app, clock)
    assert pane.sent == []


# --- not known ------------------------------------------------------------------------------------------------

FINDERS = {
    "codex": (screens.CODEX_COMMAND, ["bottom", "under", "composer", "typed", "shell", "item", "dialog_end"]),
    "claude-code": (screens.PERMISSION, ["bottom", "under", "closing", "above", "draft", "typed", "item", "dialog"]),
}


@pytest.mark.parametrize(("name", "part"), [(n, part) for n, (_, parts) in FINDERS.items() for part in parts])
def test_a_box_pattern_out_of_time_approves_nothing(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, name: str, part: str
) -> None:
    """Whether the dialog is quoted in a draft is not known then."""
    pane = tmux.add_pane("default", "work", BOXES[name][0])
    pane.screen = FINDERS[name][0]
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    runtime: Runtime = app.state.sessions.runtimes[name]
    pattern = getattr(runtime.layout, part)
    monkeypatch.setattr(type(pattern), "resting", property(lambda self: self is pattern))
    for how in ("match", "search"):
        real = getattr(type(pattern), how)
        monkeypatch.setattr(
            type(pattern), how, lambda self, *a, real=real, **k: TIMED_OUT if self is pattern else real(self, *a, **k)
        )
    with pytest.raises(Conflict):
        app.state.approvals.approve(record.id, None, True)
    assert pane.sent == []


# --- a runtime with no `[submit] box` keeps its guards ---------------------------------------------------------


@pytest.mark.parametrize("name", BOXES)
def test_a_draft_is_looked_for_wherever_the_layout_says_what_is_typed(name: str) -> None:
    """`_unframed_dialog` asked for `[submit] box` once: without it, every draft that quotes a dialog was one."""
    runtime = load_runtimes(None)[name]
    assert runtime.submit_box is None and runtime.reads_box
    lines = BOXES[name][2](["Look", *ASKS[name].rstrip().splitlines(), "What is it?"]).rstrip().splitlines()
    assert runtime._unframed_dialog(lines, 60) is None


def test_faint_words_over_a_typed_line_are_no_suggestion() -> None:
    """`suggestion_of` too: the whole draft is looked at, not its first line alone."""
    faint = f"● Done.\n\n{RULE}\n❯ \x1b[2myes, open it\x1b[0m\n"
    foot = f"{RULE}\n  ? for shortcuts\n"
    assert CLAUDE.suggestion_of(faint + foot) == "yes, open it"
    assert CLAUDE.suggestion_of(f"{faint}  and my own words\n{foot}") is None


# --- owners' files ----------------------------------------------------------------------------------------------

PLAIN_BOX = r"^─{8,}\n❯ ?([^\n]*(?:\n(?!─{8,})[^\n]*)*)\n─{8,}[^\n]*(?:\n(?!─{8,})[^\n]*)*\Z"
OPEN_BOX = r"^❯ ?([^\n]*(?:\n[^\n]*)*)\Z"
PROMPT = "prompt = '^─{8,}\\n❯[^\\n]*(?:\\n[^─\\n][^\\n]*)*\\n─{8,}'\n"


def _own(tmp_path: Path, more: str = "", box: str = PLAIN_BOX, rest: str = "") -> Runtime:
    said = f'name = "acme"\nbinary = "acme"\n{more}[submit]\nbox = \'{box}\'\n{rest}'
    (tmp_path / "acme.toml").write_text(said)
    return load_runtimes(tmp_path)["acme"]


@pytest.mark.parametrize("prompt", ["", PROMPT], ids=["none", "prompt"])
@pytest.mark.parametrize("lines", [1, 41, 200])
def test_an_owner_s_box_holds_a_draft_however_tall(tmp_path: Path, lines: int, prompt: str) -> None:
    runtime = _own(tmp_path, prompt)
    draft = [f"word {n}" for n in range(lines)]
    screen = "● Done.\n\n" + BOXES["claude-code"][2](draft)
    assert runtime.box_state((screen, None)) is BoxState.TAKEN
    assert (runtime.typed_in(screen) or "").split() == " ".join(draft).split()


def test_two_boxes_of_an_owner_s_are_not_known_and_told_once(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    gate = '[[rules]]\nname = "gate"\nstate = "needs_permission"\npattern = "Go on"\n'
    runtime = _own(tmp_path, box=OPEN_BOX, rest=gate)
    two = "❯ first\n\n● Go on?\n\n❯ 1. Yes\n  2. No\n"
    with caplog.at_level(logging.WARNING, "muxtower"):
        for _ in range(2):
            assert runtime.box_state((two, None)) is BoxState.NOT_KNOWN and runtime.typed_in(two) is None
            assert runtime.classify(two).state not in APPROVABLE_STATES  # which is the draft is not known
    [said] = [r.getMessage() for r in caplog.records if "two input boxes" in r.getMessage()]
    assert said.startswith("acme") and "[layout]" in said and "`typed`" in said
    assert runtime.box_state(("❯ first\n  and more\n", None)) is BoxState.TAKEN


def test_one_box_found_from_two_of_its_lines_is_one(tmp_path: Path) -> None:
    runtime = _own(tmp_path, box=r"^(?:─{8,}\n)?❯ ?([^\n]*)\n─{8,}\Z")
    assert runtime.typed_in(f"{RULE}\n❯ hello\n{RULE}\n") == "hello"


@pytest.mark.parametrize("head", ["", 'replace = true\nbinary = "codex"\n[layout]\n'], ids=["overlay", "replace"])
def test_a_box_beside_a_layout_that_reads_it_is_ignored(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, head: str
) -> None:
    layout = "bottom = '›'\nunder = '[ \\t]|$'\ncomposer = '›'\nitem = '•'\ntyped = '› ([^\\n]*)'\n" if head else ""
    submit = f"[submit]\nbox = '{OPEN_BOX}'\nretry_after = 3.0\n"
    (tmp_path / "codex.toml").write_text(f'name = "codex"\n{head}{layout}{submit}')
    with caplog.at_level(logging.WARNING, "muxtower.runtimes"):
        runtime = load_runtimes(tmp_path)["codex"]
    said = runtime.config.submit
    assert said is not None and (said.box, said.retry_after, runtime.submit_box) == (None, 3.0, None)
    assert len([r for r in caplog.records if "ignoring submit.box in runtime file codex" in r.getMessage()]) == 1


UNTYPED = "[layout]\nbottom = 'x'\nunder = 'x'\ncomposer = 'x'\nitem = 'x'\n"


def _replacing(tmp_path: Path, name: str, layout: str) -> Runtime:
    """The shipped file as one that replaces it, with `layout` in place of its own."""
    kept, skip = [], False
    for line in (resources.files("muxtower.runtimes") / "defaults" / f"{name}.toml").read_text().splitlines():
        skip = line.strip() == "[layout]" if line.startswith("[") else skip
        kept += [] if skip else [line]
    (tmp_path / f"{name}.toml").write_text("replace = true\n" + "\n".join(kept) + f"\n{layout}")
    return load_runtimes(tmp_path)[name]


@pytest.mark.parametrize("layout", ["", UNTYPED], ids=["none", "no typed"])
@pytest.mark.parametrize("name", BOXES)
def test_a_dialog_quoted_in_a_draft_is_none_for_a_file_that_replaces_and_does_not_say_what_is_typed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, name: str, layout: str
) -> None:
    with caplog.at_level(logging.WARNING, "muxtower.runtimes"):
        runtime = _replacing(tmp_path, name, layout)
    assert runtime.config.layout == RUNTIMES[name].config.layout
    [said] = [r.getMessage() for r in caplog.records if "[layout]" in r.getMessage()]
    assert f"{name}.toml" in said and "`typed`" in said and not any("ignoring [submit]" in r for r in caplog.messages)
    asked = {
        k: v
        for k, v in vars(screens).items()
        if k.isupper() and isinstance(v, str) and v.count("\n") > 2 and RUNTIMES[name].classify(v, width=100).options
    }
    assert asked or name == "opencode"
    for key, dialog in (asked or {"CODEX_COMMAND": screens.CODEX_COMMAND}).items():
        quote = dialog.rstrip().splitlines()
        for draft in (["Look:", *quote], ["Look:", *quote, "What is it?"]):
            screen = BOXES[name][1] + BOXES[name][2](draft)
            found = runtime.classify(screen, width=100)
            assert found.state not in APPROVABLE_STATES and not found.options, key
            assert runtime.parse_menu(screen) is None, key


def test_what_nothing_can_read_is_refused(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """`[submit]` with no box and no layout that says what is typed; a queue with no layout to say what a message is."""
    queue = "[send_queued]\nshown = 'to send now'\nbox_empty = '❯'\nkeys = [{ key = \"C-s\" }]\n"
    (tmp_path / "acme.toml").write_text(f'name = "acme"\nbinary = "acme"\n[submit]\nretry_after = 3.0\n{queue}')
    with caplog.at_level(logging.WARNING, "muxtower.runtimes"):
        runtime = load_runtimes(tmp_path)["acme"]
    assert runtime.config.submit is None and runtime.config.send_queued is None and not runtime.reads_box
    assert runtime.queue_of(screens.QUEUED_TOOL) is Queue.NONE
    said = "\n".join(r.getMessage() for r in caplog.records)
    assert "ignoring [submit] in runtime file acme.toml" in said and "ignoring [send_queued] in runtime file" in said


# --- time -------------------------------------------------------------------------------------------------------


@pytest.mark.usefixtures("no_collection")
@pytest.mark.parametrize("name", BOXES)
def test_a_draft_of_2500_lines_is_read_fast(name: str) -> None:
    _, reply, box = BOXES[name]
    screen = reply + box([f"made-up words of line {n}" for n in range(2500)])
    layout = RUNTIMES[name].layout
    assert layout is not None
    took = []
    for _ in range(3):
        started = time.perf_counter()
        assert RUNTIMES[name].box_state((screen, None)) is BoxState.TAKEN
        took.append(time.perf_counter() - started)
    assert min(took) < 1 and not layout.out_of_time, f"{min(took) * 1000:.0f} ms"
