"""The permission mode a trigger's start action starts a session in: `triggers.start_mode` for its runtime,
held to what an agent's start_session may ask (`sessions/launch.py` `agent_may_ask`): above the launch's
default, unless `launch.agents_may_escalate`, it starts in the default instead, and the firing says so."""

from collections.abc import Callable

from pydantic import BaseModel, Field

from muxtower.errors import Forbidden, Invalid
from muxtower.runtimes.spec import RuntimeConfig
from muxtower.sessions.launch import AGENTS_OWN, above, agent_may_ask


class StartMode(BaseModel):
    runtime: str
    mode: str = Field(description='what a trigger\'s session of this runtime starts in: a mode id, or "agent"')
    label: str = Field(description="the mode as the agent names it")
    configured: str | None = Field(description="triggers.start_mode for this runtime; null: none, the launch default")
    held: str | None = Field(
        default=None, description='why the configured mode is not used: "auto is above it"; it starts in the default'
    )


def shipped_start_modes(runtimes: dict[str, RuntimeConfig]) -> dict[str, str]:
    """Each runtime's own `trigger_start_mode`: what `triggers.start_mode` is until set."""
    return {name: config.trigger_start_mode for name, config in runtimes.items() if config.trigger_start_mode}


class StartModes:
    def __init__(
        self, runtimes: Callable[[], dict[str, RuntimeConfig]], configured: Callable[[], dict[str, str]],
        default: Callable[[str], str], may_escalate: Callable[[], bool],
    ) -> None:  # fmt: skip
        self.runtimes = runtimes  # each runtime by name
        self.configured = configured  # `triggers.start_mode`
        self.default = default  # a runtime's launch default (`launch.<runtime>_mode`)
        self.may_escalate = may_escalate  # `launch.agents_may_escalate`

    def all(self) -> list[StartMode]:
        return [self.of(name) for name in self.runtimes()]

    def _config(self, runtime: str) -> RuntimeConfig | None:
        return next((c for c in self.runtimes().values() if runtime in (c.name, c.binary)), None)

    def has(self, runtime: str, mode: str) -> bool:
        """Whether an agent known here has it, or had; one that is not known says so as it is started."""
        config = self._config(runtime)
        return config is None or mode == AGENTS_OWN or any(m.id == mode for m in config.permission_modes)

    def label(self, runtime: str, mode: str) -> str:
        return _label(self._config(runtime), mode)

    def above_default(self, runtime: str, mode: str) -> bool:
        config = self._config(runtime)
        return config is not None and above(config, mode, self.default(config.name))

    def of(self, runtime: str) -> StartMode:
        config = self._config(runtime)
        name = config.name if config else runtime
        default = self.default(name)
        configured = self.configured().get(name)
        mode, held = default, None
        if configured is not None and config is not None and configured != default:
            try:
                agent_may_ask(config, configured, default, self.may_escalate())  # start_session's own rule
                mode = configured
            except Forbidden:
                held = f"{configured} is above it"
            except Invalid:
                held = f"{name} has no mode {configured}"
        return StartMode(runtime=name, mode=mode, label=_label(config, mode), configured=configured, held=held)


def _label(config: RuntimeConfig | None, mode: str) -> str:
    found = next((m for m in config.permission_modes if m.id == mode), None) if config else None
    if found is not None:
        return found.label
    return "Its own settings" if mode == AGENTS_OWN else mode
