import gc
import shutil
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.app import create_app
from muxtower.command import places
from muxtower.config import load_settings
from muxtower.mcp.caller import CALLER, Caller
from tests.connection_fakes import NoTailscale
from tests.fakes import FakeTmux
from tests.plan_fakes import NoLogins, refusing_transport


def pytest_configure(config: pytest.Config) -> None:
    """Test this checkout's code: a muxtower imported from elsewhere (an env shared with another checkout or
    worktree) would pass or fail for code that is not the one under test."""
    import muxtower

    here = Path(__file__).resolve().parents[1] / "src" / "muxtower"
    imported = Path(muxtower.__file__).resolve().parent
    if imported != here:
        raise pytest.UsageError(f"muxtower is imported from {imported}, not this checkout's {here}")


@pytest.fixture(autouse=True)
def no_real_plans(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every app a test builds reads no sign-in of this machine and reaches no provider (`subscriptions/`)."""
    from muxtower.subscriptions import wiring
    from muxtower.subscriptions.provider_client import ProviderClient

    monkeypatch.setattr(wiring, "CliLogins", lambda home, *_, **__: NoLogins())
    monkeypatch.setattr(wiring, "ProviderClient", lambda: ProviderClient(refusing_transport()))


@pytest.fixture(autouse=True)
def no_wait_for_a_box(monkeypatch: pytest.MonkeyPatch) -> None:
    """An input box that is not seen is looked for once: a fake screen draws nothing more by itself
    (`terminal/service.py`). A test of the wait puts the seconds back."""
    monkeypatch.setattr("muxtower.terminal.service.UNSEEN_SECONDS", 0.0)
    monkeypatch.setattr("muxtower.terminal.service.STARTING_SECONDS", 0.0)


@pytest.fixture(autouse=True)
def no_wait_before_auto_approve(monkeypatch: pytest.MonkeyPatch) -> None:
    """A fake screen's dialog takes keys at once (`approval/auto.py`). `test_auto_approve_lost_key.py` waits."""
    monkeypatch.setattr("muxtower.approval.auto.SETTLE_SECONDS", 0.0, raising=False)


@pytest.fixture(autouse=True)
def no_real_service(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test starts this machine's muxtower service (`muxtower setup`'s, through systemctl or launchctl) or is
    offered setup: a test that wants either fakes it (`tests/test_cli_setup_*.py`)."""
    monkeypatch.setattr("muxtower.cli.client.start_installed_service", lambda: None)
    monkeypatch.setenv("MUXTOWER_NO_SETUP", "1")


@pytest.fixture(autouse=True)
def no_real_agent_processes(monkeypatch: pytest.MonkeyPatch) -> None:
    """A made-up pane's pid may be a real process of this machine: none is taken for a session's agent, so archiving
    never signals one (`sessions/left_running.py`). A test of it brings its own process table, or puts this back."""
    monkeypatch.setattr("muxtower.infra.reaper.process_mark", lambda *_: None)


@pytest.fixture(autouse=True)
def no_real_tailscale(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test runs this machine's `tailscale`, which `POST /v1/connection/funnel/off` could change: every app a test
    builds, by `make_app` or by `create_app` itself, has none, and the adapter finds no command (a test of it puts a
    script in its place)."""
    monkeypatch.setattr("muxtower.app.TailscaleCli", NoTailscale)
    monkeypatch.setattr("muxtower.app.tailscale_url", lambda _port: None)
    monkeypatch.setattr("muxtower.connection.tailscale.find_tailscale", lambda: None)


@pytest.fixture(autouse=True)
def signed_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """No agent is signed in on the machine a test runs on, whatever this machine's own logins are: the
    concierge's computed default is off and no runtime is usable for summaries, unless a test says otherwise
    (`muxtower.app.signed_in`, `muxtower.builders.signed_in`)."""
    monkeypatch.setattr("muxtower.app.signed_in", lambda _spec: False)
    monkeypatch.setattr("muxtower.builders.signed_in", lambda _spec: False)


@pytest.fixture
def signed_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every agent signed in on the machine a test runs on (`signed_out`'s opposite)."""
    monkeypatch.setattr("muxtower.app.signed_in", lambda _spec: True)
    monkeypatch.setattr("muxtower.builders.signed_in", lambda _spec: True)


@pytest.fixture(autouse=True)
def no_caller_left_over() -> Iterator[None]:
    """Each test starts as no MCP caller and leaves none behind: one set by a test (`CALLER.set`) would otherwise
    be the next test's caller in the same worker, which runs which test after which by the machine's load (a
    concierge's own `list_events` read as another session's watching)."""
    token = CALLER.set(Caller("unknown"))
    yield
    CALLER.reset(token)


@pytest.fixture
def no_collection() -> Iterator[None]:
    """For a test that times one thing once, against a second or less: no full garbage collection falls in it. One stops
    the whole process, 0.3 to 1.2 s in a run of the suite: each app a test builds is some 19,000 objects in cycles,
    which only a collection frees, those of a score of tests at a time."""
    gc.collect()
    gc.disable()
    try:
        yield
    finally:
        gc.enable()


@pytest.fixture
def short(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A folder with a short path (`tmp_path` is too long for a socket on macOS), and in it what stands for /tmp."""
    folder = Path(tempfile.mkdtemp(dir="/tmp", prefix="mxt")).resolve()  # noqa: S108
    (folder / "tmp").mkdir()
    monkeypatch.setattr(places, "TMP", folder / "tmp")
    yield folder
    shutil.rmtree(folder)


@pytest.fixture
def tmux() -> FakeTmux:
    return FakeTmux()


@pytest.fixture
def make_app(tmp_path: Path, tmux: FakeTmux) -> Callable[..., FastAPI]:
    def factory(**overrides: object) -> FastAPI:
        settings = load_settings(
            config_file=tmp_path / "none.toml",
            env={},
            overrides={
                "state_dir": tmp_path / "state",
                "config_dir": tmp_path / "config",
                "serve_ui": False,
                **overrides,
            },
        )
        app = create_app(settings, tmux=tmux, run_loops=False)
        if app.state.concierge is not None:  # never the real agent's CLI: a test sets its own answer
            app.state.concierge.starts.ask_version = lambda _argv: ""
        app.state.sessions.ask_version = lambda _argv: ""  # nor any other agent's
        return app

    return factory


@pytest.fixture
def app(make_app: Callable[..., FastAPI]) -> FastAPI:
    return make_app()


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.fixture
def auth(app: FastAPI) -> dict[str, str]:
    _, token = app.state.tokens.create("phone")
    return {"Authorization": f"Bearer {token}"}
