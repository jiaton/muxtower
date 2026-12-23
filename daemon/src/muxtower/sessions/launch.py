"""How a session is started: in the permission mode asked for (else the configured default, else the
agent's own settings: nothing added), with the configured default arguments, the model and effort
the owner picked (none picked: nothing added), then extra arguments. A pick those arguments already make another way is
refused: whose counts would be the CLI's to say (Codex takes `--model` only once), and the owner's are never taken out.

An agent starting a session (MCP `start_session`) may ask for a mode only up to the configured default
(or the agent's usual one), and never a dangerous one (no asking, or no sandbox) unless the owner allowed
it (`launch.agents_may_escalate`): otherwise an agent kept to asking could start one that is not."""

from collections.abc import Sequence

from muxtower.errors import Forbidden, Invalid
from muxtower.runtimes.spec import PermissionMode, RuntimeConfig

AGENTS_OWN = "agent"  # no flag: the agent's own settings decide
_CONFIG_FLAGS = ("-c", "--config")


def find(config: RuntimeConfig, mode: str | None) -> PermissionMode | None:
    if not mode or mode == AGENTS_OWN:
        return None
    found = next((m for m in config.permission_modes if m.id == mode), None)
    if found is None:
        known = ", ".join(m.id for m in config.permission_modes) or "none"
        raise Invalid(f"{config.name} has no permission mode {mode!r} (it has: {known})")
    return found


def normalize_model(config: RuntimeConfig, model: str | None, *, headless: bool = False) -> str | None:
    """Validates and normalizes `model`. Returns None when omitted, '' for agent default, or the trimmed id."""
    if model is None:
        return None
    cleaned = model.strip()
    if not cleaned or cleaned == AGENTS_OWN:
        return ""
    if cleaned.startswith("-") or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise Invalid(f"invalid model {model!r}")
    if not headless and not config.model_args:
        raise Invalid(f"{config.name} does not accept a model option")
    return cleaned


def normalize_effort(config: RuntimeConfig, effort: str | None, *, headless: bool = False) -> str | None:
    """Validates and normalizes `effort`. Returns None when omitted, '' for agent default, or a known level id."""
    if effort is None:
        return None
    cleaned = effort.strip()
    if not cleaned or cleaned == AGENTS_OWN:
        return ""
    if not config.effort_levels or (not headless and not config.effort_args):
        raise Invalid(f"{config.name} does not accept an effort level")
    known = [level.id for level in config.effort_levels]
    if cleaned not in known:
        raise Invalid(f"{config.name} has no effort level {cleaned!r} (it has: {', '.join(known)})")
    return cleaned


def has_option(args: Sequence[str], options: Sequence[str]) -> bool:
    """Whether `args` give one of `options`: `--model x`, `--model=x`, or a bare name as a config key (`-c name=x`)."""
    keys = [o for o in options if not o.startswith("-")]
    for i, arg in enumerate(args):
        flag, _, value = arg.partition("=")
        if flag in options and flag.startswith("-"):
            return True
        if flag in _CONFIG_FLAGS:
            said = value if value else args[i + 1] if i + 1 < len(args) else ""
            if said.split("=", 1)[0].strip() in keys:
                return True
    return False


def _picked(
    config: RuntimeConfig, what: str, value: str | None, args: list[str], options: list[str], given: list[str]
) -> list[str]:
    """The arguments that give the owner's pick; none without one."""
    if not value:
        return []
    if has_option(given, options):
        raise Invalid(
            f"the arguments for {config.display_label} already set its {what} (launch.args, or the extra arguments): "
            f"take it out of them, or leave {what} at the agent's default"
        )
    return [part.replace("{" + what + "}", value) for part in args]


def launch_args(
    config: RuntimeConfig,
    mode: str | None,
    defaults: list[str],
    extra: list[str],
    *,
    model: str | None = None,
    effort: str | None = None,
) -> list[str]:
    chosen = find(config, mode)
    chosen_model = normalize_model(config, model)
    chosen_effort = normalize_effort(config, effort)

    given = [*defaults, *extra]
    picks = [
        *_picked(config, "model", chosen_model, config.model_args, config.model_options, given),
        *_picked(config, "effort", chosen_effort, config.effort_args, config.effort_options, given),
    ]
    return [*(chosen.args if chosen else []), *defaults, *picks, *extra]


def mode_of(args: list[str] | None, config: RuntimeConfig) -> str | None:
    """The permission mode a session was started in, read back from its arguments."""
    for mode in config.permission_modes:
        n = len(mode.args)
        if any((args or [])[i : i + n] == mode.args for i in range(len(args or []) - n + 1)):
            return mode.id
    return None


def _rank(config: RuntimeConfig, mode: str | None) -> int:
    ids = [m.id for m in config.permission_modes]
    if mode and mode != AGENTS_OWN and mode in ids:
        return ids.index(mode)
    usual = next((i for i, m in enumerate(config.permission_modes) if m.usual), 0)
    return usual


def agent_may_ask(config: RuntimeConfig, mode: str | None, default: str | None, may_escalate: bool) -> None:
    """Raises Forbidden when an agent asks for more than the owner set up (`agents_may_escalate`)."""
    chosen = find(config, mode)
    if chosen is None or may_escalate:
        return
    if chosen.dangerous:
        raise Forbidden(
            f"an agent cannot start a session in {chosen.id} (the owner's to choose: launch.agents_may_escalate)"
        )
    if _rank(config, mode) > _rank(config, default):
        raise Forbidden(
            f"an agent cannot start a session above the default mode ({default or AGENTS_OWN}) in {chosen.id}"
        )
