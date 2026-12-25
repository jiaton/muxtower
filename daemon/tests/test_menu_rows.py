"""A list's rows, read off the screen: a wrapped label continues its choice, while a row of the list's own (a
multi-select's submit row, indented less deep than the labels and without a checkbox) is a choice of its own."""

import logging
from pathlib import Path

import pytest

from muxtower.matching import TIMED_OUT
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import screens


def claude():  # type: ignore[no-untyped-def]
    return load_runtimes(None)["claude-code"]


SERVERS = ["acme-metrics", "build-box", "ci-runner", "notes", "acme-metrics-admin"]


def test_a_multi_select_s_submit_row_is_a_choice_of_its_own() -> None:
    rt = claude()
    result = rt.classify(screens.MULTISELECT_SUBMIT)
    assert result.state == AgentState.NEEDS_ANSWER
    assert result.menu is not None
    assert [o.label for o in result.menu.options] == [f"[✔] {name}" for name in SERVERS] + ["Enable selected"]
    assert [o.key for o in result.menu.options] == ["1", "2", "3", "4", "5", "6"]
    assert result.menu.cursor == 0
    # Picking it moves down to it and confirms; a server's row is reached the same way as before.
    assert [s.key for s in rt.select_steps(result.menu, "6")] == ["Down"] * 5 + ["Enter"]
    assert [s.key for s in rt.select_steps(result.menu, "2")] == ["Down", "Enter"]


def test_the_cursor_on_the_submit_row_keeps_every_row() -> None:
    rt = claude()
    menu = rt.parse_menu(screens.MULTISELECT_SUBMIT_FOCUSED)
    assert menu is not None
    assert [o.label for o in menu.options] == [f"[✔] {name}" for name in SERVERS] + ["Enable selected"]
    assert menu.cursor == 5
    assert [s.key for s in rt.select_steps(menu, "1")] == ["Up"] * 5 + ["Enter"]


def test_a_wrapped_label_after_a_checkbox_stays_one_choice() -> None:
    menu = claude().parse_menu(screens.MULTISELECT_WRAPPED)
    assert menu is not None
    assert [o.label for o in menu.options] == [
        "[ ] src/services/billing/invoices/generated/templates and the fixtures they read",
        "[x] docs",
        "[ ] scripts/release/notes/drafts/unreleased/changelog and its backups",
        "Index selected",
    ]


def test_a_shallower_wrap_above_another_checkbox_row_continues_its_choice() -> None:
    # Only a row after the list's last checkbox can be its action: a line wrapped shallower mid-list is a label.
    rt = claude()
    screen = (
        "─" * 40 + "\n"
        "  Pick the folders to index\n"
        "\n"
        "  ❯ [ ] alpha with a long label that\n"
        "      wraps short\n"
        "    [ ] beta\n"
        "      Submit\n"
    )  # fmt: skip
    menu = rt.parse_menu(screen)
    assert menu is not None
    assert [o.label for o in menu.options] == ["[ ] alpha with a long label that wraps short", "[ ] beta", "Submit"]
    assert [s.key for s in rt.select_steps(menu, "2")] == ["Down", "Enter"]
    assert [s.key for s in rt.select_steps(menu, "3")] == ["Down", "Down", "Enter"]


def test_wrapped_labels_without_checkboxes_still_continue_their_choice() -> None:
    rt = claude()
    width = 50
    single = (
        "─" * width + "\n"
        "  Which branch should the release go out from?\n"
        "\n"
        "  ❯ main\n"
        "    release/next, cut from the last tag with every\n"
        "      fix since then cherry-picked onto it\n"  # wrapped two deeper, as a description sits
        "    a new branch\n"
    )  # fmt: skip
    menu = rt.parse_menu(single)
    assert menu is not None
    assert [o.label for o in menu.options] == [
        "main",
        "release/next, cut from the last tag with every fix since then cherry-picked onto it",
        "a new branch",
    ]
    numbered = (
        "─" * width + "\n"
        " Do you want to proceed?\n"
        " ❯ 1. Yes\n"
        "   2. Yes, and don't ask again for build-box commands\n"
        "      in /tmp/example\n"
        "   3. No\n"
    )  # fmt: skip
    menu = rt.parse_menu(numbered)
    assert menu is not None
    assert [o.label for o in menu.options] == [
        "Yes",
        "Yes, and don't ask again for build-box commands in /tmp/example",
        "No",
    ]


def test_numbered_choices_with_checkboxes_keep_their_descriptions() -> None:
    # A question's multi-select numbers its choices: a description under one, at any depth, continues it.
    screen = (
        "─" * 60 + "\n"
        " Which checks should run?\n"
        " ❯ 1. [ ] Lint\n"
        "      Style and formatting\n"
        "   2. [ ] Tests\n"
        "    The whole suite\n"
        "   3. [ ] Type something\n"
    )  # fmt: skip
    menu = claude().parse_menu(screen)
    assert menu is not None
    assert [o.label for o in menu.options] == [
        "[ ] Lint Style and formatting",
        "[ ] Tests The whole suite",
        "[ ] Type something",
    ]


def test_without_checkboxes_declared_every_deeper_line_continues(tmp_path: Path) -> None:
    (tmp_path / "x.toml").write_text('name = "x"\nbinary = "x"\n')
    menu = load_runtimes(tmp_path)["x"].parse_menu(screens.MULTISELECT_SUBMIT)
    assert menu is not None
    assert menu.options[-1].label == "[✔] acme-metrics-admin Enable selected"


# A rule's `choice_label`: each choice is its label and the description under it, in the same column.
DESCRIBED = "Pick a plan\n\n{}Keep going\n  Carry on with the current\n  model\n{}Stop here\n  Wait until it resets\n"
RULE = (
    'name = "acme"\nbinary = "acme"\n[menu]\ncursor = ">"\n{}[[rules]]\nname = "plan"\nstate = "needs_answer"\n'
    "pattern = '(?m)^Pick a plan\\n\\n(?P<choices>[> ] \\S[^\\n]*(?:\\n[> ] \\S[^\\n]*)*)\\Z'\n"
)
LABEL = "choice_label = '[> ] (?:Keep going|Stop here)'\n"


@pytest.mark.parametrize("menu", ["", "checkboxes = ['\\[.\\]']\n", "rule_only = true\n"])
def test_each_choice_takes_its_description_when_the_rule_says_what_a_label_is(tmp_path: Path, menu: str) -> None:
    (tmp_path / "acme.toml").write_text(RULE.format(menu) + LABEL)
    runtime = load_runtimes(tmp_path)["acme"]
    for at, signs in enumerate((("> ", "  "), ("  ", "> "))):
        found = runtime.classify(DESCRIBED.format(*signs), width=30)
        assert [(o.key, o.label) for o in found.options] == [
            ("1", "Keep going · Carry on with the current model"),
            ("2", "Stop here · Wait until it resets"),
        ]
        assert found.menu is not None and found.menu.cursor == at
    for half in (
        DESCRIBED.format("> ", "> "),
        DESCRIBED.format("  ", "  "),
        DESCRIBED.format("> ", "  ").replace("  Wait until it resets\n", ""),
    ):
        assert not runtime.classify(half, width=30).options


def test_a_labelled_list_without_descriptions_is_read_whole_or_not_at_all(tmp_path: Path) -> None:
    """An owner's file too: a choice its rule does not name, wherever it stands, and none are offered."""
    (tmp_path / "acme.toml").write_text(RULE.format("") + LABEL)
    runtime = load_runtimes(tmp_path)["acme"]
    rows = ["> Keep going", "  Stop here"]
    for width in (None, 30):
        found = runtime.classify("Pick a plan\n\n" + "\n".join(rows), width=width)
        assert [(o.key, o.label) for o in found.options] == [("1", "Keep going"), ("2", "Stop here")]
        for at in range(3):
            for unknown in ("  Start over", "> Start over"):
                known = [row.replace(">", " ") if unknown[0] == ">" else row for row in rows]
                more = [*known[:at], unknown, *known[at:]]
                found = runtime.classify("Pick a plan\n\n" + "\n".join(more), width=width)
                assert not found.options, more


def test_a_rule_that_only_counts_the_lines_of_a_choice_tells_its_dialog_without_choices(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "acme.toml").write_text(RULE.format("") + "choice_lines = 2\n")
    with caplog.at_level(logging.WARNING, "muxtower.runtimes"):
        found = load_runtimes(tmp_path)["acme"].classify(DESCRIBED.format("> ", "  "))
    assert (found.state, found.rule) == (AgentState.NEEDS_ANSWER, "plan")
    assert not found.options and found.cut and found.more_choices
    [said] = [r.getMessage() for r in caplog.records if "choice_l" in r.getMessage()]
    assert "ignoring rules.plan.choice_lines" in said and "`choice_label`" in said


def test_an_owners_copy_of_a_shipped_rule_keeps_its_label(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    (tmp_path / "antigravity.toml").write_text(
        'name = "antigravity"\n[[rules]]\nname = "quota-limit"\nchoice_lines = 2\n'
    )
    with caplog.at_level(logging.WARNING, "muxtower.runtimes"):
        runtime = load_runtimes(tmp_path)["antigravity"]
    assert len(runtime.classify(screens.AGY_QUOTA_DIALOG).options) == 3
    [said] = [r.getMessage() for r in caplog.records if "choice_l" in r.getMessage()]
    assert "ignoring rules.quota-limit.choice_lines" in said and "`choice_label`" not in said


def test_a_label_needs_the_choices_its_pattern_finds(tmp_path: Path) -> None:
    rule = '[[rules]]\nname = "plan"\nstate = "needs_answer"\npattern = "Pick"\n' + LABEL
    (tmp_path / "acme.toml").write_text('name = "acme"\nbinary = "acme"\n' + rule)
    assert not load_runtimes(tmp_path)["acme"].config.rules


def test_a_label_out_of_time_offers_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "acme.toml").write_text(RULE.format("") + LABEL)
    runtime = load_runtimes(tmp_path)["acme"]
    label = runtime.choice_labels["plan"]
    match = label.match
    monkeypatch.setattr(label, "match", lambda text: TIMED_OUT if "Carry" in text else match(text))
    assert not runtime.classify(DESCRIBED.format("> ", "  "), width=30).options
