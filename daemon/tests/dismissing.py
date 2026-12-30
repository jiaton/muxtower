"""Helpers for tests in which Escape closes a question's dialog."""

from fastapi import FastAPI

from muxtower.terminal.ports import PaneRef
from tests.fakes import FakePane, FakeTmux


def dismiss_on_escape(tmux: FakeTmux, pane: FakePane, after_screen: str) -> None:
    """Wrap `tmux.send_key` so pressing Escape closes the question dialog and shows `after_screen`."""
    orig = tmux.send_key

    def send_key(ref: PaneRef, key: str) -> None:
        orig(ref, key)
        if ref.pane_id == pane.info.pane_id and key == "Escape":
            pane.screen = after_screen

    tmux.send_key = send_key  # type: ignore[method-assign]


def fast_dismiss(app: FastAPI) -> None:
    app.state.directory._sleep = lambda _: None
    app.state.directory._dismiss_poll = 0.01
    app.state.directory._dismiss_wait = 0.05
