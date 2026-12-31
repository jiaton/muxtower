"""The concierge set on where no agent can host it (`concierge/service.py`, `run_loop`): said once in the log, and again
when the reason is another one or it could be started meanwhile. Any other failure keeps its traceback, each time."""

import asyncio
import logging
from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.concierge.launch import NoHost, choose
from muxtower.infra.bus import EventBus


def _logged(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, turns: list[Any]
) -> list[tuple[str, bool]]:
    """What the loop logs of its starts, with whether a traceback came along, when they end as in `turns`: an error,
    or None for one that went well."""
    concierge = app.state.concierge
    monkeypatch.setattr("muxtower.concierge.service.ENSURE_SECONDS", 0.001)
    left = list(turns)
    done = asyncio.Event()
    loops: list[asyncio.AbstractEventLoop] = []

    def ensure() -> bool:
        if not left:
            loops[0].call_soon_threadsafe(done.set)
            return False
        if (ends := left.pop(0)) is not None:
            raise ends
        return False

    monkeypatch.setattr(concierge, "ensure", ensure)

    async def run() -> None:
        loops.append(asyncio.get_running_loop())
        task = asyncio.create_task(concierge.run_loop(EventBus()))
        await asyncio.wait_for(done.wait(), 10)
        task.cancel()

    with caplog.at_level(logging.INFO, logger="muxtower"):
        asyncio.run(run())
    return [(r.getMessage(), r.exc_info is not None) for r in caplog.records if "start the concierge" in r.getMessage()]


def test_no_agent_that_can_host_it_is_said_once(
    make_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    none, other = "no runtime here", "alpha cannot host the concierge here"
    turns = [NoHost(none), NoHost(none), NoHost(none), NoHost(other), NoHost(other), None, NoHost(other)]
    assert _logged(make_app(), monkeypatch, caplog, turns) == [
        (f"could not start the concierge: {none}", False),
        (f"could not start the concierge: {other}", False),
        (f"could not start the concierge: {other}", False),
    ]


def test_any_other_failure_keeps_its_traceback(
    make_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    turns = [RuntimeError("made-up"), RuntimeError("made-up")]
    assert _logged(make_app(), monkeypatch, caplog, turns) == [("could not start the concierge", True)] * 2


@pytest.mark.parametrize("wanted", ["", "no-such-runtime"])
def test_choosing_among_none_says_that_none_can_host_it(wanted: str) -> None:
    with pytest.raises(NoHost):
        choose({}, wanted, lambda _runtime: True)
