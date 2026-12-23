"""A first start waits on the owner (the theme, then how to sign in) before there is any input box: it needs
an answer, with its choices as they read, never approved for the owner; the same words quoted in a diff or
a reply above the input box are no dialog."""

import pytest
from fastapi import FastAPI

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import dialog_captures as captures
from tests import screens
from tests.fakes import FakeTmux
from tests.test_held_persisted import _client

CLAUDE = load_runtimes(None)["claude-code"]
THEMES = {
    "older": (screens.FIRST_THEME, 100),
    "100": (captures.THEME, 100),
    "45": (captures.THEME_PHONE, 45),
    "scrolled": (captures.THEME_SHORT, 100),
    "13 rows": (captures.THEME_13_HIGH, 100),
    "13 rows, 45": (captures.THEME_13_HIGH_PHONE, 45),
}


def test_each_first_start_dialog_needs_the_owner_with_its_choices_as_they_read() -> None:
    runtimes = load_runtimes(None)
    claude, codex = runtimes["claude-code"], runtimes["codex"]

    theme = claude.classify(screens.FIRST_THEME)
    assert (theme.state, theme.rule) == (AgentState.NEEDS_ANSWER, "first-start-theme")
    assert [o.label for o in theme.options][:3] == ["Auto (match terminal)", "Dark mode", "Light mode"]
    assert len(theme.options) == 7 and theme.menu is not None and theme.menu.cursor == 1  # "❯ ✔ Dark mode"

    login = claude.classify(screens.FIRST_LOGIN)
    assert (login.state, login.rule) == (AgentState.NEEDS_ANSWER, "first-start-login")
    assert [(o.key, o.label) for o in login.options] == [
        ("1", "Claude account with subscription · Individual, Team, or Enterprise"),
        ("2", "Anthropic Console account · API usage billing"),
        ("3", "3rd-party platform · Amazon Bedrock, Microsoft Foundry, Google Vertex AI"),
    ]

    sign_in = codex.classify(screens.CODEX_FIRST_SIGN_IN)
    assert (sign_in.state, sign_in.rule) == (AgentState.NEEDS_ANSWER, "first-start-sign-in")
    assert [o.label for o in sign_in.options] == [
        "Sign in with ChatGPT · Usage included with Plus, Pro, Business, and Enterprise plans",
        "Sign in with Device Code · Sign in from another device with a one-time code",
        "Use an OpenAI API key · Pay for what you use",
        "Use Amazon Bedrock · Connect using your AWS credentials",
    ]
    assert sign_in.menu is not None and [s.key for s in codex.select_steps(sign_in.menu, "2")] == ["Down", "Enter"]

    for runtime, result in ((claude, theme), (claude, login), (codex, sign_in)):
        assert AgentState.NEEDS_ANSWER not in runtime.config.auto_approve_states
        assert runtime.choose_option(result.state, result.options) is None  # the owner picks, always


def test_the_same_words_quoted_above_the_input_box_are_no_dialog() -> None:
    runtimes = load_runtimes(None)
    claude, codex = runtimes["claude-code"], runtimes["codex"]
    assert claude.classify(screens.BUSY_QUOTING_FIRST_START).state == AgentState.BUSY
    idle = claude.classify(screens.IDLE_QUOTING_FIRST_START)
    assert idle.state == AgentState.IDLE and idle.rule is None
    codex_idle = codex.classify(screens.CODEX_IDLE_QUOTING_FIRST_START)
    assert codex_idle.state == AgentState.IDLE and codex_idle.rule is None


def test_first_start_dialogs_are_found_under_a_long_screen() -> None:
    runtimes = load_runtimes(None)
    for runtime, screen in (
        ("claude-code", screens.FIRST_THEME),
        ("claude-code", screens.FIRST_LOGIN),
        ("codex", screens.CODEX_FIRST_SIGN_IN),
    ):
        assert runtimes[runtime].classify(screens.LONG_IDLE.rsplit(">", 1)[0] + screen).state == AgentState.NEEDS_ANSWER


@pytest.mark.parametrize("name", THEMES)
def test_the_theme_is_known_by_whichever_of_its_lines_show(name: str) -> None:
    """Its title off a short pane, or its last lines not drawn yet: idle there, a message would pick a theme."""
    screen, width = THEMES[name]
    lines = screen.rstrip().split("\n")
    for shown in [lines[at:] for at in range(len(lines) - 2)] + [lines[:end] for end in range(5, len(lines))]:
        if "".join(shown).strip():
            found = CLAUDE.classify("\n".join(shown) + "\n", width=width)
            assert found.state == AgentState.NEEDS_ANSWER and not found.deliver_after, shown
    whole = CLAUDE.classify(screen, width=width)
    assert whole.rule == "first-start-theme"


@pytest.mark.parametrize(("screen", "width"), [(captures.SIGN_IN, 100), (captures.SIGN_IN_PHONE, 45)])
def test_how_to_sign_in_is_known_with_its_choices_wrapped(screen: str, width: int) -> None:
    found = CLAUDE.classify(screen, width=width)
    assert (found.state, found.rule, found.login) == (AgentState.NEEDS_ANSWER, "first-start-login", True)
    assert [o.label.split(" · ")[0] for o in found.options] == [
        "Claude account with subscription",
        "Anthropic Console account",
        "3rd-party platform",
    ]


@pytest.mark.parametrize(
    "short",
    [
        "\n".join(screens.FIRST_THEME.rstrip().split("\n")[-13:]) + "\n",
        captures.THEME_13_HIGH.rpartition(" ↑/↓ to navigate")[0],
    ],
    ids=["its title off the pane", "its footer not drawn"],
)
def test_a_message_sent_at_the_theme_in_a_short_pane_waits(app: FastAPI, tmux: FakeTmux, short: str) -> None:
    client, auth = _client(app)
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen, pane.width = short, 100
    app.state.monitor.tick()
    [session] = client.get("/v1/sessions", headers=auth).json()
    sent = client.post(f"/v1/sessions/{session['id']}/input", headers=auth, json={"text": "Hi", "enter": True})
    assert sent.status_code == 202
    for _ in range(3):
        app.state.monitor.tick()
        app.state.directory.deliver_held()
    assert pane.sent == []  # its Enter would pick a theme for the owner
    held = client.get(f"/v1/sessions/{session['id']}", headers=auth).json()["held_inputs"]
    assert len(held) == 1
