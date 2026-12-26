"""Guidance an agent draws in its empty input box is no draft, for a runtime with no `[submit]` too (`[layout.ghost]`).

Every screen here is made up. Nobody captured Antigravity's guidance with its colours: its words, the codes it is drawn
with and where the cursor stands are assumptions (`GUIDANCE`, `STYLES`, the cursor on its first cell)."""

import logging
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import BoxTaken, Conflict
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.spec import ANSI, Runtime, load_runtimes
from muxtower.terminal.models import Sender, SendInput
from tests import screens
from tests.fakes import FakeTmux
from tests.test_submit import launch

RUNTIMES = load_runtimes(None)
AGY = RUNTIMES["antigravity"]
EMPTY, TAKEN = BoxState.EMPTY, BoxState.TAKEN

GUIDANCE = "Auto mode: made-up words that say what the agent may do on its own"  # made up
STYLES = {  # made up: each way a terminal program commonly draws grey
    "dim": "2",
    "bright black": "90",
    "256 colours": "38;5;244",
    "truecolour": "38;2;128;128;128",
}
OFF = "\x1b[0m"
WIDTHS = {"wide": 100, "narrow": 32, "very narrow": 18}
AT = (2, 1)  # the cursor on the first cell after "> ", in `box`


def wrap(words: str, width: int) -> list[str]:
    lines = [""]
    for word in words.split():
        if lines[-1] and len(lines[-1]) + 1 + len(word) > width - 2:
            lines.append("")
        lines[-1] = f"{lines[-1]} {word}".strip()
    return lines


def box(*lines: str, width: int = 100, sign: str = ">") -> str:
    """A box holding these lines, as captured with their colours."""
    first, *rest = lines
    rule = "─" * width
    return "\n".join([rule, f"{sign} {first}", *(f"  {line}" for line in rest), rule, "? for shortcuts"])


def drawn(style: str, width: int, sign: str = ">") -> str:
    """The guidance, each line opening with its style."""
    return box(*(f"\x1b[{style}m{line}{OFF}" for line in wrap(GUIDANCE, width)), width=width, sign=sign)


def drawn_once(style: str, width: int) -> str:
    """The same as tmux writes it when nothing changes the style between two lines: said once, on the first."""
    first, *rest = wrap(GUIDANCE, width)
    return box(f"\x1b[{style}m{first}", *rest, width=width).replace("\n─", f"\n{OFF}─")


SHOWN = {
    f"{style}, {wide}{how}": draw(STYLES[style], WIDTHS[wide])
    for style in STYLES
    for wide in WIDTHS
    for how, draw in (("", drawn), (", style said once", drawn_once))
}


# --- the guidance is no draft -----------------------------------------------------------------------------------------


def test_the_guidance_wraps_in_the_narrow_boxes() -> None:
    assert [len(wrap(GUIDANCE, width)) > 1 for width in WIDTHS.values()] == [False, True, True]


@pytest.mark.parametrize("name", SHOWN)
def test_a_box_that_shows_guidance_is_empty(name: str) -> None:
    assert AGY.box_state((SHOWN[name], AT)) is EMPTY
    assert AGY.composer_empty(SHOWN[name], AT)


@pytest.mark.parametrize("name", SHOWN)
def test_a_first_message_goes_in_over_the_guidance(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, name: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, "antigravity")
    pane.ansi, pane.screen, pane.cursor = SHOWN[name], ANSI.sub("", SHOWN[name]), AT
    for sender in Sender:
        app.state.terminal.send(sid, SendInput(text="Hi", enter=True), sender)
    assert pane.sent == [("text", "Hi"), ("key", "Enter")] * len(Sender)


def test_the_owners_first_message_goes_in(
    client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, "antigravity")
    pane.ansi, pane.cursor = SHOWN["dim, narrow, style said once"], AT
    said = client.post(f"/v1/sessions/{sid}/input", json={"text": "Hi", "enter": True}, headers=auth)
    assert said.status_code == 204 and pane.sent == [("text", "Hi"), ("key", "Enter")]


def test_a_teammates_first_message_goes_in(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, "antigravity")
    pane.ansi, pane.cursor = SHOWN["truecolour, narrow, style said once"], AT
    app.state.terminal.send(sid, SendInput(text="Hi", enter=True), Sender.TEAM)
    assert pane.sent == [("text", "Hi"), ("key", "Enter")]


def test_the_cursor_can_be_the_agents_own_cell() -> None:
    """Reverse video over the first character, or over a blank one before the words."""
    for first in (f"\x1b[7mA{OFF}\x1b[2m{GUIDANCE[1:]}{OFF}", f"\x1b[7m {OFF}\x1b[2m{GUIDANCE}{OFF}"):
        assert AGY.box_state((box(first), AT)) is EMPTY


def test_no_enter_is_pressed_again_and_nothing_is_said_to_be_checked(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    """How its box is read turns on none of `[submit]`."""
    assert AGY.config.submit is None
    sid, pane = launch(client, auth, tmux, tmp_path, "antigravity")
    pane.ansi, pane.cursor = SHOWN["dim, wide"], AT
    app.state.terminal.send(sid, SendInput(text="Hi", enter=True))
    pane.ansi, pane.cursor = box("Hi"), (4, 1)
    for _ in range(3):
        app.state.monitor.tick()
    assert pane.sent == [("text", "Hi"), ("key", "Enter")]
    session = client.get(f"/v1/sessions/{sid}", headers=auth).json()
    assert session["capabilities"]["submit_checked"] is False


# --- a draft still is one ---------------------------------------------------------------------------------------------

GREY = f"\x1b[2m{GUIDANCE}{OFF}"
RGB = f"\x1b[38;2;128;128;128m{GUIDANCE}{OFF}"
NARROW = wrap(GUIDANCE, 32)
DRAFTS = {
    "words of the owner's": (box("half a draft"), (14, 1)),
    "the cursor back at its start": (box("half a draft"), AT),
    "the guidance's own words": (box(GUIDANCE), (2 + len(GUIDANCE), 1)),
    "the guidance's own words, the cursor at their start": (box(GUIDANCE), AT),
    "the guidance's own words, wrapped": (box(*NARROW, width=32), AT),
    "in another colour": (box(f"\x1b[38;2;200;60;60m{GUIDANCE}{OFF}"), AT),
    "in the light grey of plain text": (box(f"\x1b[38;2;204;204;204m{GUIDANCE}{OFF}"), AT),
    "in the dark grey of plain text on a light screen": (box(f"\x1b[38;2;60;60;60m{GUIDANCE}{OFF}"), AT),
    "in white": (box(f"\x1b[37m{GUIDANCE}{OFF}"), AT),
    "before the guidance": (box(f"mine {GREY}"), (7, 1)),
    "before the guidance, the cursor at its start": (box(f"mine {GREY}"), AT),
    "after the guidance": (box(f"{GREY} mine"), AT),
    "beside the guidance, far off": (box(f"{RGB}{' ' * 10}mine"), AT),
    "under the guidance": (box(GREY, "mine"), AT),
    "over the guidance": (box("mine", GREY), AT),
    "under a blank line": (box("", "mine"), (6, 2)),
    "wrapped": (box("please look at the parser", "and write a test", width=32), (18, 2)),
    "of several lines, the cursor at its start": (box("one", "", "two"), AT),
    "before a grey completion of it, the cursor at its start": (box(f"/br\x1b[2mowser{OFF}"), AT),
    "before a grey completion of it, the cursor after it": (box(f"/br\x1b[2mowser{OFF}"), (5, 1)),
    "before a grey completion of it, the cursor at the end": (box(f"/br\x1b[90mowser{OFF}"), (10, 1)),
    "a pasted picture": (box("[Image]"), (9, 1)),
    "a pasted picture, the cursor before it": (box("[Image]"), AT),
    "a pasted picture under the guidance": (box(GREY, "[Image]"), AT),
}


@pytest.mark.parametrize("name", DRAFTS)
def test_a_draft_is_never_joined(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, name: str
) -> None:
    screen, cursor = DRAFTS[name]
    assert AGY.box_state((screen, cursor)) is TAKEN
    sid, pane = launch(client, auth, tmux, tmp_path, "antigravity")
    pane.ansi, pane.screen, pane.cursor = screen, ANSI.sub("", screen), cursor
    for sender in Sender:
        with pytest.raises(BoxTaken):
            app.state.terminal.send(sid, SendInput(text="Hi", enter=True, box_unseen_ok=True), sender)
    assert pane.sent == []


@pytest.mark.parametrize("x", [2, 5, 10], ids=["at its start", "after it", "at the end"])
@pytest.mark.parametrize("tail", ["", f"\x1b[2mowser{OFF}", f"\x1b[38;5;244mowser{OFF}"], ids=["no", "dim", "grey"])
@pytest.mark.parametrize("name", ["AGY_COMPLETIONS", "AGY_QUEUED"])
def test_a_draft_over_completions_or_a_retained_queue_is_never_joined(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, name: str, tail: str, x: int
) -> None:
    lines = getattr(screens, name).split("\n")
    at = next(n for n, line in enumerate(lines) if line in (">", "> /br"))
    lines[at] = f"> /br{tail}"
    screen = "\n".join(lines)
    assert AGY.box_state((screen, (x, at))) is TAKEN
    sid, pane = launch(client, auth, tmux, tmp_path, "antigravity")
    pane.ansi, pane.screen, pane.cursor = screen, ANSI.sub("", screen), (x, at)
    for sender in Sender:
        with pytest.raises(BoxTaken):
            app.state.terminal.send(sid, SendInput(text="Hi", enter=True), sender)
    assert pane.sent == []


# --- not sure is no yes -----------------------------------------------------------------------------------------------

END = 2 + len(GUIDANCE)
UNSURE = {
    "no cursor": (box(GREY), None),
    "the cursor after the words": (box(GREY), (END, 1)),
    "the cursor one cell in": (box(GREY), (3, 1)),
    "the cursor on the sign": (box(GREY), (0, 1)),
    "the cursor under the box": (box(GREY), (2, 3)),
    "an escape that cannot be read": (box(f"\x1b[2mAuto\x1b[3C mode{OFF}"), AT),
    "a colour that cannot be read": (box(f"\x1b[2m\x1b[38;9;1m{GUIDANCE}{OFF}"), AT),
    "partly grey": (box(f"\x1b[2mAuto mode{OFF}: made-up words"), AT),
    "its second line not grey": (box(f"\x1b[2m{NARROW[0]}", f"{OFF}{NARROW[1]}", width=32), AT),
    "reverse video past the first cell": (box(f"\x1b[7mAu{OFF}\x1b[2mto mode{OFF}"), AT),
    "reverse video at the end": (box(f"{GREY}\x1b[7m {OFF}"), AT),
    "a grey nobody declared": (box(f"\x1b[38;5;236m{GUIDANCE}{OFF}"), AT),
    "a colour that cannot be read, on an earlier line": (f"\x1b[38;9;1mdone\n{box(GREY)}", (2, 2)),
}


@pytest.mark.parametrize("name", UNSURE)
def test_what_is_not_surely_guidance_holds_the_box(name: str) -> None:
    assert AGY.box_state(UNSURE[name]) is TAKEN


@pytest.mark.parametrize("name", ["words of the owner's", "before the guidance", "the guidance's own words"])
def test_a_slash_command_waits_for_the_draft_too(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, name: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, "antigravity")
    for screen, cursor in (DRAFTS[name], UNSURE["no cursor"], UNSURE["the cursor after the words"]):
        pane.ansi, pane.screen, pane.cursor = screen, ANSI.sub("", screen), cursor
        for sender in Sender:
            with pytest.raises(BoxTaken):
                app.state.terminal.send(sid, SendInput(text="/model", enter=True), sender)
    assert pane.sent == []


GREYS = {  # the first and last declared, and what is just past them
    "38;2;96;96;96": EMPTY,
    "38;2;95;95;95": TAKEN,
    "38;2;160;160;160": EMPTY,
    "38;2;161;161;161": TAKEN,
    "38;2;120;132;120": EMPTY,
    "38;2;120;133;120": TAKEN,
    "38;5;241": EMPTY,
    "38;5;240": TAKEN,
    "38;5;247": EMPTY,
    "38;5;248": TAKEN,
    "38;5;244": EMPTY,
    "38;5;245": TAKEN,  # a draft's own grey, in a box without the focus
    "38;5;246": EMPTY,
    "38;5;8": EMPTY,
    "38;5;7": TAKEN,
    "38;5;15": TAKEN,
    "38;5;255": TAKEN,
    "38;2;255;255;255": TAKEN,
    "90": EMPTY,
    "30": TAKEN,
    "37": TAKEN,
    "39": TAKEN,
    "97": TAKEN,
    "1": TAKEN,
}


@pytest.mark.parametrize("style", GREYS)
def test_only_a_middle_grey_is_guidance(style: str) -> None:
    for width in WIDTHS.values():
        assert AGY.box_state((drawn(style, width), AT)) is GREYS[style]


@pytest.mark.parametrize("rows", [1, 2, 3])
def test_a_half_drawn_box_is_not_empty(rows: int) -> None:
    lines = drawn_once("2", 32).split("\n")
    assert len(lines) > 5
    assert AGY.box_state(("\n".join(lines[: 1 + rows]), AT)) is not EMPTY


# --- a dialog keeps its keys ------------------------------------------------------------------------------------------

BARE = ">"
ASKED = {
    **{name: f"{box('')}\n\n{getattr(screens, name)}" for name in (
        "AGY_TRUST", "AGY_EDIT", "AGY_TOOL", "AGY_COMMAND", "AGY_QUESTION", "AGY_QUESTION_FORM", "AGY_SIGN_IN",
    )},
    "AGY_QUOTA_DIALOG": screens.AGY_QUOTA_DIALOG,
    "a question under a retained queue": f"{screens.AGY_QUEUED}\n{screens.AGY_QUESTION}",
    "a permission under a retained queue": f"{screens.AGY_QUEUED}\n{screens.AGY_EDIT}",
}  # fmt: skip


def with_guidance(screen: str, style: str = "2") -> tuple[str, tuple[int, int]]:
    """`screen`, the guidance in its empty box, and the cursor there."""
    lines = screen.split("\n")
    at = next(n for n, line in enumerate(lines) if line.rstrip() == BARE)
    lines[at] = f"> \x1b[{style}m{GUIDANCE}{OFF}"
    return "\n".join(lines), (2, at)


@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize("name", ASKED)
def test_nothing_is_typed_at_a_dialog_under_the_guidance(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, name: str, style: str
) -> None:
    screen, cursor = with_guidance(ASKED[name], STYLES[style])
    assert AGY.box_state((screen, cursor)) is not EMPTY and not AGY.composer_empty(screen, cursor)
    sid, pane = launch(client, auth, tmux, tmp_path, "antigravity")
    pane.ansi, pane.screen, pane.cursor = screen, ANSI.sub("", screen), cursor
    for sender in Sender:
        with pytest.raises(Conflict):
            app.state.terminal.send(sid, SendInput(text="Hi", enter=True), sender)
        with pytest.raises(Conflict):
            app.state.terminal.send(sid, SendInput(text="/model", enter=True), sender)
    assert pane.sent == []


@pytest.mark.parametrize("name", ASKED)
def test_a_dialog_under_the_guidance_lets_through_no_more_than_over_a_draft(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, name: str
) -> None:
    """Of the dialogs its layout names. Said to be taken, not "not known": that would let these through to one that no
    rule reads there."""
    screen, cursor = with_guidance(ASKED[name])
    assert AGY.box_state((screen, cursor)) is TAKEN
    sid, pane = launch(client, auth, tmux, tmp_path, "antigravity")
    pane.ansi, pane.screen, pane.cursor = screen, ANSI.sub("", screen), cursor
    for body in (
        SendInput(text="/model", enter=True),
        SendInput(text="no enter"),
        SendInput(text="Hi", enter=True, box_unseen_ok=True),
    ):
        for sender in Sender:
            with pytest.raises(BoxTaken):
                app.state.terminal.send(sid, body, sender)
    assert pane.sent == []


UNNAMED = f"""\
{box("")}
Pick a made-up plan
  Basic
  Larger"""  # made up: nothing in it is one of the layout's signs of a dialog (`not_composer`)


def test_a_dialog_the_layout_does_not_name_is_the_same_under_the_guidance_as_under_a_bare_box(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    """The limit of both: the box reads empty, and what is sent goes there."""
    sid, pane = launch(client, auth, tmux, tmp_path, "antigravity")
    screen, cursor = with_guidance(UNNAMED)
    said = []
    for shown in (UNNAMED, screen):
        assert AGY.box_state((shown, cursor)) is EMPTY
        pane.ansi, pane.screen, pane.cursor = shown, ANSI.sub("", shown), cursor
        for text in ("Hi", "/model"):
            for sender in Sender:
                app.state.terminal.send(sid, SendInput(text=text, enter=True), sender)
        said.append(list(pane.sent))
        pane.sent.clear()
    assert said[0] == said[1] != []


@pytest.mark.parametrize("name", ["AGY_READY", "AGY_BUSY", "AGY_QUEUED", "AGY_TASK", "AGY_QUOTA_CLOSED"])
def test_a_screen_reads_the_same_with_the_guidance_as_without(name: str) -> None:
    bare = getattr(screens, name)
    screen, cursor = with_guidance(bare)
    assert AGY.box_state((screen, cursor)) is AGY.box_state((bare, cursor)) is EMPTY
    shown, plain = AGY.classify(ANSI.sub("", screen)), AGY.classify(bare)
    assert (shown.state, shown.rule, shown.options) == (plain.state, plain.rule, plain.options)


def test_completions_are_the_owners_draft() -> None:
    assert AGY.box_state((screens.AGY_COMPLETIONS, AT)) is TAKEN
    grey = screens.AGY_COMPLETIONS.replace("> /br\n", f"> /br\x1b[2mowser{OFF}\n")
    assert AGY.box_state((grey, AT)) is TAKEN


# --- the other runtimes -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("runtime", "sign"), [("claude-code", "❯"), ("codex", "›")])
def test_a_grey_no_capture_showed_is_still_a_draft_elsewhere(runtime: str, sign: str) -> None:
    def shown(style: str, width: int) -> str:
        screen = drawn(style, width, sign)
        return screen if runtime == "claude-code" else f"{screen.rpartition(chr(10) + '─')[0]}\n\n  a-model · ~/demo"

    for style in ("90", "38;5;244", "38;2;128;128;128"):
        for width in WIDTHS.values():
            assert RUNTIMES[runtime].box_state((shown(style, width), AT)) is TAKEN
    assert RUNTIMES[runtime].box_state((shown("2", 100), AT)) is EMPTY


def test_only_the_runtime_that_declares_it_has_it() -> None:
    assert [n for n, r in RUNTIMES.items() if r.config.layout and r.config.layout.ghost] == ["antigravity"]


# --- runtime files ----------------------------------------------------------------------------------------------------


def loaded(folder: Path, name: str, text: str) -> Runtime:
    (folder / f"{name}.toml").write_text(text)
    return load_runtimes(folder)[name]


BOXY = """name = "boxy"
binary = "boxy"
[layout]
bottom = '>'
under = '.|$'
closing = '─{8,}'
composer = '>'
typed = '>[ \\t]?([^\\n]*(?:\\n(?!─{8,})[^\\n]*)*)\\n─{8,}'
item = '>'
"""


def test_a_file_that_declares_no_ghost_reads_as_before(tmp_path: Path) -> None:
    boxy = loaded(tmp_path, "boxy", BOXY)
    assert boxy.box_state((box(""), AT)) is EMPTY
    assert boxy.box_state((box(GREY), AT)) is TAKEN


def test_a_file_of_the_owners_can_declare_one(tmp_path: Path) -> None:
    boxy = loaded(tmp_path, "boxy", BOXY + "[layout.ghost]\nfaint = true\n")
    assert boxy.config.submit is None
    assert boxy.box_state((box(GREY), AT)) is EMPTY
    assert boxy.box_state((box(RGB), AT)) is TAKEN


def test_a_bad_ghost_goes_alone(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR, "muxtower.runtimes"):
        boxy = loaded(tmp_path, "boxy", BOXY + "[layout.ghost]\npalette = [999]\n")
    assert "ignoring [layout.ghost] in runtime file" in caplog.text
    assert boxy.box_state((box("half a draft"), AT)) is TAKEN and boxy.box_state((box(GREY), AT)) is TAKEN


def test_an_overlay_adds_a_grey_and_a_bad_one_keeps_the_shipped(tmp_path: Path) -> None:
    dark = box(f"\x1b[38;5;236m{GUIDANCE}{OFF}")
    added = loaded(tmp_path, "antigravity", 'name = "antigravity"\n[layout.ghost]\npalette = [236]\n')
    assert added.box_state((dark, AT)) is EMPTY and added.box_state((box(GREY), AT)) is EMPTY
    bad = loaded(tmp_path, "antigravity", 'name = "antigravity"\n[layout.ghost]\npalette = [999]\n')
    assert bad.box_state((box(GREY), AT)) is EMPTY and bad.box_state((dark, AT)) is TAKEN
