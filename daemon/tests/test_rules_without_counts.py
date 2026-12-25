"""An owner's runtime file from when screens were read by a number of lines (`last_lines`, `prompt_last_lines`): a
dialog is told however far down it is, and one that cannot be told from a draft that quotes it is never answered or
typed at."""

import logging
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import BoxTaken, Conflict
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Runtime, load_runtimes
from muxtower.terminal.models import Sender, SendInput
from tests.fakes import FakeTmux
from tests.test_submit import launch

ASKS = '[[rules]]\nname = "ask"\nstate = "needs_permission"\npattern = \'(?m)^ *Do you want to proceed\\?$\'\n'
WORKS = '[[rules]]\nname = "work"\nstate = "busy"\npattern = "esc to stop"\nlast_lines = 3\n'
ONE_LINE, TO_THE_END = "'^> ?[^\\n]*$'", "'^> ?[^\\n]*(?:\\n(?:  [^\\n]*)?)*\\Z'"
PROMPTS = {"one line": ONE_LINE, "to the end": TO_THE_END}
SUBMIT = "[submit]\nbox = '^> ?([^\\n]*(?:\\n(?:  [^\\n]*)?)*)\\Z'\n"
LAYOUT = "[layout]\nbottom = '>'\nunder = '[ \\t]|$'\ncomposer = '>'\nitem = '[•>]'\ntyped = '> ?([^\\n]*)'\n"

DIALOG = " Run this command\n   made-up --go\n\n Do you want to proceed?\n ❯ 1. Yes\n   2. No\n\n Esc to cancel\n"
GAPS = [0, 3, 8, 30, 200]


def load(folder: Path, prompt: str = "", more: str = "", rules: str = ASKS) -> Runtime:
    said = f"prompt = {prompt}\nprompt_last_lines = 12\n" if prompt else ""
    (folder / "acme.toml").write_text(f'name = "acme"\nbinary = "acme"\n{said}{more}{rules}')
    return load_runtimes(folder)["acme"]


def dialog(gap: int, above: str = "> do the thing") -> str:
    return f"{above}\n\n" + "".join(f"made-up output {n}\n" for n in range(gap)) + "\n" + DIALOG


def draft(lines: int) -> str:
    """A draft of so many lines that quotes a dialog, as an agent draws one: its other lines indented."""
    quote = [f"  {line}".rstrip() for line in DIALOG.rstrip().splitlines()]
    return "\n".join(["• Done.", "", "> Look at this:", *quote, *(f"  word {n}" for n in range(lines - len(quote)))])


SCREENS = {
    **{f"dialog {gap} lower": dialog(gap) for gap in GAPS},
    **{f"dialog {gap} under an empty box": dialog(gap, ">") for gap in GAPS},
    **{f"draft of {lines}": draft(lines) for lines in (5, 12, 60, 200)},
}


@pytest.mark.parametrize("more", ["", SUBMIT], ids=["no submit", "submit"])
@pytest.mark.parametrize("gap", GAPS)
@pytest.mark.parametrize("above", ["> do the thing", ">"], ids=["a message", "an empty box"])
def test_a_dialog_is_told_however_far_down(tmp_path: Path, above: str, gap: int, more: str) -> None:
    screen = dialog(gap, above)
    found = load(tmp_path, ONE_LINE, more).classify(screen, width=80)
    assert (found.state, found.rule) == (AgentState.NEEDS_PERMISSION, "ask")
    assert found.unsure and found.cut and found.more_choices and not found.options and not found.box_shown
    found = load(tmp_path, TO_THE_END, more).classify(screen, width=80)  # no such box reaches past a dialog
    assert found.state is AgentState.NEEDS_PERMISSION and [o.label for o in found.options] == ["Yes", "No"]
    assert not found.unsure


@pytest.mark.parametrize("lines", [5, 12, 60, 200])
def test_a_draft_that_quotes_a_dialog_offers_nothing(tmp_path: Path, lines: int) -> None:
    unknown = load(tmp_path, ONE_LINE)
    found = unknown.classify(draft(lines), width=80)
    assert (found.state, found.unsure, found.options) == (AgentState.NEEDS_PERMISSION, True, [])
    assert unknown.parse_menu(draft(lines)) is None and unknown.box_state((draft(lines), None)) is BoxState.TAKEN
    for prompt, more in ((TO_THE_END, ""), (TO_THE_END, SUBMIT), (ONE_LINE, SUBMIT)):  # it says how far a draft goes
        runtime = load(tmp_path, prompt, more)
        found = runtime.classify(draft(lines), width=80)
        assert (found.rule, found.options, found.unsure, found.box_shown) == (None, [], False, True), (prompt, more)
        assert runtime.parse_menu(draft(lines)) is None
        assert runtime.box_state((draft(lines), None)) is (BoxState.TAKEN if more else BoxState.NOT_KNOWN)


def test_nothing_below_the_lowest_box_is_as_before(tmp_path: Path) -> None:
    """A dialog quoted above the box is none, whatever looks like a box above that."""
    runtime = load(tmp_path, ONE_LINE)
    for screen in (dialog(3) + "\n> \n", dialog(3) + "\n> \n\n  a status line\n", "> hi\n\nDone.\n\n> more"):
        found = runtime.classify(screen, width=80)
        assert (found.rule, found.unsure, found.box_shown) == (None, False, True)


def test_a_cursor_on_a_choice_is_no_box_below_the_question(tmp_path: Path) -> None:
    runtime = load(tmp_path, ONE_LINE, "[menu]\ncursor = '>'\n")
    screen = dialog(3).replace(" ❯ 1", "> 1")
    assert runtime.classify(screen, width=80).unsure
    only = runtime.classify(screen.replace("> do the thing", ""), width=80)  # as before: it may be the box
    assert not only.unsure and not only.options


def test_a_dialog_that_takes_words_is_not_typed_at_either(tmp_path: Path) -> None:
    rule = '[[rules]]\nname = "words"\nstate = "needs_answer"\npattern = "Which branch"\ntakes_text = true\n'
    found = load(tmp_path, ONE_LINE, rules=rule).classify("> go\n\n Which branch?\n   my secret words\n", width=80)
    assert found.unsure and not found.takes_text and found.detail is None


def test_a_panel_that_takes_the_boxs_place_takes_no_message(tmp_path: Path) -> None:
    rule = '[[rules]]\nname = "own"\nstate = "idle"\nkind = "panel"\npattern = "Settings of its own"\n'
    runtime = load(tmp_path, ONE_LINE, rules=rule + "replaces_prompt = true\n")
    screen = "> go\n\n Settings of its own\n   one   on\n"
    found = runtime.classify(screen, width=80)
    assert (found.rule, found.kind, found.unsure) == ("own", "panel", True)
    assert runtime.box_state((screen, None)) is BoxState.TAKEN


# --- what is pressed and typed ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("more", ["", SUBMIT, "auto_approve_states = ['needs_permission']\n"])
@pytest.mark.parametrize("name", SCREENS)
def test_no_one_answers_it_or_types_at_it(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, name: str, more: str
) -> None:
    (tmp_path / "config" / "runtimes").mkdir(parents=True)
    load(tmp_path / "config" / "runtimes", ONE_LINE, more)
    app = make_app()
    client = TestClient(app)
    auth = {"Authorization": f"Bearer {app.state.tokens.create('phone')[1]}"}
    sid, pane = launch(client, auth, tmux, tmp_path, "acme")
    pane.screen = SCREENS[name]
    app.state.monitor.tick()
    pane.sent.clear()
    quoted = name.startswith("draft") and more == SUBMIT  # the file says it is a draft: held back as one
    for sender in Sender:
        for text in ("1", "/compact"):
            for enter in (True, False):
                for into in (True, False):
                    with pytest.raises(BoxTaken):
                        body = SendInput(text=text, enter=enter, box_unseen_ok=True)
                        app.state.terminal.send(sid, body, sender, into_dialog=into)
    assert app.state.terminal.box_state(sid) is BoxState.TAKEN
    for body in ({"option": "1"}, {}):
        assert client.post(f"/v1/sessions/{sid}/approve", json=body, headers=auth).status_code == 409
    assert client.post(f"/v1/sessions/{sid}/deny", headers=auth).status_code == 409
    for strict in (True, False):
        with pytest.raises(Conflict):
            app.state.approvals.approve(sid, None, strict)
    body = {"text": "1", "enter": True, "box_unseen_ok": True}
    client.post(f"/v1/sessions/{sid}/input", json=body, headers=auth)
    app.state.monitor.tick()
    assert pane.sent == []
    said = client.get(f"/v1/sessions/{sid}", headers=auth).json()
    assert quoted or said["state"] == "needs_permission" and not said["pending"]["options"]
    assert quoted or said["pending"]["more_choices"]


# --- a rule that counted lines ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [1, 3, 10, 40])
def test_a_sign_of_work_is_read_from_the_last_item_on(tmp_path: Path, status: int) -> None:
    runtime = load(tmp_path, more=LAYOUT, rules=WORKS)
    under = "\n\n> \n" + "\n".join(f"  status {n}" for n in range(status))
    for shown in ("• Working (2s • esc to stop)", "• Reading\n  a file\n  esc to stop", "• Done.\n  Press esc to stop"):
        assert runtime.classify(f"> go\n\n• Earlier.\n\n{shown}{under}").rule == "work", shown
    assert runtime.classify(f"> go\n\n• Done.{under}\n  esc to stop").rule == "work"  # its sign in the status bar
    earlier = f"> go\n\n• It said: esc to stop\n\n• Done.{under}"
    assert runtime.classify(earlier).rule is None


def test_above_the_box_it_ends_there(tmp_path: Path) -> None:
    runtime = load(tmp_path, more=LAYOUT, rules=WORKS + "above_prompt = true\n")
    assert runtime.classify("• One.\n\n• Now: esc to stop\n\n> \n  a status").rule == "work"
    assert runtime.classify("• One.\n\n• Now.\n\n> \n  esc to stop").rule is None


def told(caplog: pytest.LogCaptureFixture) -> str:
    [said] = [r.getMessage() for r in caplog.records if "[layout]" in r.getMessage() or "last_lines" in r.getMessage()]
    return said


def test_without_a_layout_the_rule_is_left_out_and_the_one_warning_says_what_to_add(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, "muxtower.runtimes"):
        runtime = load(tmp_path, ONE_LINE, "panel_rule = '^─{8,}$'\n", ASKS + WORKS)
    assert [rule.name for rule in runtime.config.rules] == ["ask"]
    said = told(caplog)
    for words in ("acme.toml", "rules.work.last_lines", "prompt_last_lines", "rule work is left out", "a [layout]"):
        assert words in said
    assert "stops every message" in said and "above its input box" in said and "`item`" in said


def test_with_one_it_is_only_told_what_is_ignored(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, "muxtower.runtimes"):
        runtime = load(tmp_path, "'^>'", LAYOUT, ASKS + "last_lines = 4\n" + WORKS)
    assert {rule.name: rule.since_last_item for rule in runtime.config.rules} == {"ask": False, "work": True}
    said = told(caplog)
    assert "rules.ask.last_lines" in said and "rules.work.last_lines" in said and "add a [layout]" not in said


def test_a_file_that_replaces_a_shipped_one_is_told_once_too(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """It takes the shipped `[layout]` when it says nowhere what is typed: its rule then has a place to look."""
    head = 'name = "codex"\nreplace = true\nbinary = "codex"\nprompt_last_lines = 9\n'
    with caplog.at_level(logging.WARNING, "muxtower.runtimes"):
        for more, kept in (("", True), (SUBMIT, False)):
            caplog.clear()
            (tmp_path / "codex.toml").write_text(head + more + WORKS)
            runtime = load_runtimes(tmp_path)["codex"]
            assert [r.name for r in runtime.config.rules] == (["work"] if kept else [])
            [said] = [r.getMessage() for r in caplog.records if "last_lines" in r.getMessage()]
            assert "prompt_last_lines" in said and ("rule work is left out" in said) is not kept


UNDER = (
    '[[rules]]\nname = "limit"\nstate = "needs_answer"\nbelow_prompt = true\n'
    "pattern = '(?m)^Limit reached\\n\\n(?P<choices>[> ] \\S[^\\n]*(?:\\n[> ] \\S[^\\n]*)+)\\Z'\n"
)
LIMIT = "Limit reached\n\n> Upgrade\n  Not now"
UNDER_SCREENS = {
    "another dialog": SCREENS["dialog 3 lower"],
    "another, in a draft": SCREENS["draft of 12"],
    "its own under a message": f"> do the thing\n\n• At it.\n\n>\n────────────\n{LIMIT}",
    "its own under its box": f">\n────────────\n{LIMIT}",
    "its own in a draft": "> Look:\n────────────\n" + LIMIT,
}


@pytest.mark.parametrize("menu", ["", "[menu]\ncursor = '>'\nrule_only = true\n"], ids=["", "rule only"])
@pytest.mark.parametrize("name", UNDER_SCREENS)
def test_a_file_with_a_dialog_under_its_box_is_held_to_the_same(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, name: str, menu: str
) -> None:
    (tmp_path / "config" / "runtimes").mkdir(parents=True)
    runtime = load(tmp_path / "config" / "runtimes", ONE_LINE, menu, ASKS + UNDER)
    found = runtime.classify(UNDER_SCREENS[name], width=80)
    assert found.rule == ("ask" if name.startswith("another") else "limit") and found.unsure and not found.options
    app = make_app()
    client = TestClient(app)
    auth = {"Authorization": f"Bearer {app.state.tokens.create('phone')[1]}"}
    sid, pane = launch(client, auth, tmux, tmp_path, "acme")
    pane.screen = UNDER_SCREENS[name]
    app.state.monitor.tick()
    pane.sent.clear()
    for sender in Sender:
        for enter in (True, False):
            with pytest.raises(BoxTaken):
                app.state.terminal.send(sid, SendInput(text="Hi", enter=enter, box_unseen_ok=True), sender)
    for path, body in (("approve", {"option": "1"}), ("approve", {}), ("deny", {})):
        assert client.post(f"/v1/sessions/{sid}/{path}", json=body, headers=auth).status_code == 409
    assert pane.sent == []


def test_what_is_quoted_above_its_box_is_no_dialog_there_either(tmp_path: Path) -> None:
    runtime = load(tmp_path, ONE_LINE, rules=ASKS + UNDER)
    found = runtime.classify(dialog(3) + "\n> \n", width=80)
    assert (found.rule, found.unsure) == (None, False)


def test_a_file_that_says_nothing_of_its_box_takes_messages_as_before(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    (tmp_path / "config" / "runtimes").mkdir(parents=True)
    load(tmp_path / "config" / "runtimes", ONE_LINE)
    app = make_app()
    auth = {"Authorization": f"Bearer {app.state.tokens.create('phone')[1]}"}
    sid, pane = launch(TestClient(app), auth, tmux, tmp_path, "acme")
    pane.screen = dialog(3) + "\n> \n"  # quoted above its box
    pane.sent.clear()
    for sender in Sender:
        app.state.terminal.send(sid, SendInput(text="Hi", enter=True), sender)
    assert [what for kind, what in pane.sent if kind in ("text", "paste")] == ["Hi"] * len(Sender)
