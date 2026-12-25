"""A pane made smaller, before Codex draws it again (`codex_resized_captures.py`): what shows is the end of the owner's
draft, the line it opens with above the screen. The dialog it quotes is none, and no key goes into the draft."""

import asyncio

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict
from muxtower.runtimes.spec import load_runtimes
from tests import codex_captures, codex_resized_captures, screens
from tests.fakes import FakeTmux
from tests.test_codex_quoted_approval import Auto

CODEX = load_runtimes(None)["codex"]
RECORDED = {k: v for k, v in vars(codex_resized_captures).items() if k.isupper()}
RESIZED = [k for k in RECORDED if not k.startswith("SAME")]


def width_of(name: str) -> int:
    return 45 if name.startswith("NARROWER") else 100


def test_the_recordings_show_no_line_the_draft_opens_with() -> None:
    assert len(RESIZED) > 20
    for name in RESIZED:
        lines = RECORDED[name].rstrip("\n").split("\n")
        assert not any(line.startswith("›") for line in lines), name
        assert ("default · ~/" in lines[-1]) != name.startswith("CUT"), name


@pytest.mark.parametrize("name", RESIZED)
def test_the_end_of_a_draft_offers_nothing(name: str) -> None:
    assert CODEX.classify(RECORDED[name], width=width_of(name)).options == []
    assert CODEX.parse_menu(RECORDED[name]) is None


@pytest.mark.parametrize("strict", [True, False])
@pytest.mark.parametrize("name", RESIZED)
def test_no_approval_of_the_owner_s_types_into_it(app: FastAPI, tmux: FakeTmux, name: str, strict: bool) -> None:
    auto = Auto(app, tmux)
    auto.pane.screen, auto.pane.width = RECORDED[name], width_of(name)
    app.state.monitor.tick()
    with pytest.raises(Conflict):
        auto.approver.approvals.approve(auto.sid, None, strict)
    assert auto.pane.sent == []


@pytest.mark.parametrize("name", RESIZED)
def test_auto_approve_presses_nothing(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    auto = Auto(app, tmux)
    auto.pane.width = width_of(name)
    assert auto.look(RECORDED[name]) == []
    asyncio.run(auto.approver._try(auto.sid))
    assert auto.pane.sent == []


def test_with_the_status_line_cut_off_too_it_can_be_a_real_dialog_to_the_letter() -> None:
    """Nothing in the words on the screen tells these two then."""
    assert codex_resized_captures.SAME_QUESTION.rstrip() == screens.CODEX_QUESTION.rstrip()
    assert codex_captures.MCP_100X45.rstrip().endswith("\n\n\n" + codex_resized_captures.SAME_TOOL.rstrip())


@pytest.mark.parametrize("above", ["", "  the end of a reply\n  and one more line\n\n"], ids=["alone", "reply"])
def test_a_real_dialog_with_no_footer_keeps_its_choices(above: str) -> None:
    assert len(CODEX.classify(above + screens.CODEX_RATE_LIMIT, width=100).options) == 3
