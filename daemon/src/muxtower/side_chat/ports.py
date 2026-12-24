"""The machine-local side chat ports."""

from pathlib import Path
from typing import Protocol

from muxtower.runtimes.spec import RuntimeConfig
from muxtower.side_chat.models import SideChatMessage


class SideChatRunner(Protocol):
    def ask(
        self,
        runtime: RuntimeConfig,
        home: Path,
        parent: str | None,
        payload: str,
        *,
        home_value: str | None = None,
        model: str | None = None,
    ) -> str:
        """`parent`: what the runtime's adapter forks (`ForkAdapter.parent`), None for a question without it.
        `home_value`: the login folder as the session was told it, None where it was told none (its default).
        `model`: the session's, for a question without its parent."""
        ...


class SideChatStore(Protocol):
    def list(self, session_id: str, thread: str) -> list[SideChatMessage]: ...
    def append(self, session_id: str, thread: str, pair: tuple[SideChatMessage, SideChatMessage]) -> None: ...
    def clear(self, session_id: str) -> None: ...
