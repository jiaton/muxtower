"""The part of `SessionService` a start asks of its own machine, for tests whose directory is a stand-in: the shipped
runtimes, and the owner's default mode for each (none given: the agent's own settings)."""

from types import SimpleNamespace

from muxtower.errors import Invalid
from muxtower.runtimes.spec import Runtime, load_runtimes


def local_service(**modes: str) -> SimpleNamespace:
    """`modes`: the owner's default by runtime, `_` for `-` (claude_code="plan")."""
    runtimes = load_runtimes(None)

    def resolve_runtime(name: str) -> Runtime:
        found = next((r for r in runtimes.values() if name in (r.name, r.config.binary)), None)
        if found is None:
            raise Invalid(f"unknown runtime {name!r}")
        return found

    return SimpleNamespace(
        runtimes=runtimes,
        resolve_runtime=resolve_runtime,
        launch_defaults=lambda name: (modes.get(name.replace("-", "_"), "agent"), []),
    )
