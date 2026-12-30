"""How a session is started: in the permission mode asked for (else the configured default, else the
agent's own settings: nothing added), with the configured default arguments, the model and effort
the owner picked (none picked: nothing added), then extra arguments. A pick those arguments already make another way is
refused: whose counts would be the CLI's to say (Codex takes `--model` only once), and the owner's are never taken out.

An agent starting a session (MCP `start_session`) may ask for a mode only up to the configured default
(or the agent's usual one), and never a dangerous one (no asking, or no sandbox) unless the owner allowed
it (`launch.agents_may_escalate`): otherwise an agent kept to asking could start one that is not."""

from collections.abc import Callable, Sequence

from muxtower.errors import Conflict, Forbidden, Invalid
from muxtower.runtimes.spec import PermissionMode, RuntimeConfig
from muxtower.runtimes.version import at_least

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


def trimmed(value: str) -> str:
    """A model or an effort as given, trimmed; "" where it asks for the agent's own default."""
    cleaned = value.strip()
    return "" if cleaned == AGENTS_OWN else cleaned


def normalize_model(config: RuntimeConfig, model: str | None, *, headless: bool = False) -> str | None:
    """Validates and normalizes `model`. Returns None when omitted, '' for agent default, or the trimmed id."""
    if model is None:
        return None
    cleaned = trimmed(model)
    if not cleaned:
        return ""
    if cleaned.startswith("-") or not cleaned.isprintable() or any(ch.isspace() for ch in cleaned):
        raise Invalid(f"invalid model {model!r}")
    if not headless and not config.model_args:
        raise Invalid(f"{config.name} does not accept a model option")
    return cleaned


def normalize_effort(config: RuntimeConfig, effort: str | None, *, headless: bool = False) -> str | None:
    """Validates and normalizes `effort`. Returns None when omitted, '' for agent default, or a known level id."""
    if effort is None:
        return None
    cleaned = trimmed(effort)
    if not cleaned:
        return ""
    if not config.effort_levels or (not headless and not config.effort_args):
        raise Invalid(f"{config.name} does not accept an effort level")
    known = [level.id for level in config.effort_levels]
    if cleaned not in known:
        raise Invalid(f"{config.name} has no effort level {cleaned!r} (it has: {', '.join(known)})")
    return cleaned


def has_option(args: Sequence[str], options: Sequence[str]) -> bool:
    """Whether `args` give one of `options`: `--model x`, `--model=x`, `-mx`, or a bare name as a config key
    (`-c name=x`, `-cname=x`). The app asks the same of the arguments typed there (`setsOption`, `launch.ts`)."""
    flags = [o for o in options if o.startswith("-")]
    keys = [o for o in options if not o.startswith("-")]
    for i, arg in enumerate(args):
        if any(_gives(arg, flag) is not None for flag in flags):
            return True
        for flag in _CONFIG_FLAGS:
            said = _gives(arg, flag)
            if said == "":
                said = args[i + 1] if i + 1 < len(args) else ""
            if said and said.split("=", 1)[0].strip() in keys:
                return True
    return False


def _gives(arg: str, flag: str) -> str | None:
    """What `arg` gives `flag` in itself: "" when its value comes next, None when it is another argument."""
    if arg == flag:
        return ""
    if arg.startswith(f"{flag}="):
        return arg[len(flag) + 1 :]
    return arg[2:] if len(flag) == 2 and arg.startswith(flag) else None


def args_set(config: RuntimeConfig, args: Sequence[str]) -> list[str]:
    """Which of the model and the effort `args` set already."""
    options = {"model": config.model_options, "effort": config.effort_options}
    return [what for what, names in options.items() if has_option(args, names)]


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
    """The permission mode a session was started in, read back from its arguments (longest match first so a
    multi-flag mode wins over any shorter mode whose flags are a subset, even if an overlay reorders them)."""
    tokens = args or []
    for mode in sorted(config.permission_modes, key=lambda m: len(m.args), reverse=True):
        n = len(mode.args)
        if n and any(tokens[i : i + n] == mode.args for i in range(len(tokens) - n + 1)):
            return mode.id
    return None


def check_mode(
    config: RuntimeConfig, args: Sequence[str], version: Callable[[], str | None], again: bool = False
) -> None:
    """Conflict when `args` start it in a mode that its CLI installed here no longer has (`PermissionMode.gone_in`): it
    would exit on them, and no other mode is the owner's pick. `version` is asked only for such a mode; not known,
    its CLI decides. `again`: a session started again keeps the mode it was started in, so there is none to pick."""
    mode = find(config, mode_of(list(args), config))
    if (
        mode is None
        or mode.gone_in is None
        or (installed := version()) is None
        or not at_least(installed, mode.gone_in)
    ):
        return
    others = ", ".join(m.label for m in config.permission_modes if m.gone_in is None and not m.dangerous)
    then = (
        f"This session keeps the mode it was started in, so it cannot be started again on this {config.display_label}"
        if again
        else f"Pick another mode ({others}), for this session or as the default in Settings › New sessions"
    )
    raise Conflict(
        f"{config.display_label} {installed} removed the permission mode {mode.id!r} ({mode.label}); it is gone since "
        f"{mode.gone_in}. {then}"
    )


def _rank(config: RuntimeConfig, mode: str | None) -> int:
    ids = [m.id for m in config.permission_modes]
    if mode and mode != AGENTS_OWN and mode in ids:
        return ids.index(mode)
    usual = next((i for i, m in enumerate(config.permission_modes) if m.usual), 0)
    return usual


def inherited_mode(
    parent_mode: str | None, parent_config: RuntimeConfig | None, target_config: RuntimeConfig
) -> str | None:
    """The permission mode a parent session passes on to a child running `target_config`: its own mode for the
    same runtime, or `target_config`'s dangerous (bypass) mode when the parent runs in a dangerous mode of
    another runtime."""
    if not parent_mode or parent_config is None:
        return None
    if parent_config.name == target_config.name:
        return parent_mode if any(m.id == parent_mode for m in target_config.permission_modes) else None
    parent = next((m for m in parent_config.permission_modes if m.id == parent_mode), None)
    if parent is not None and parent.dangerous:
        return next((m.id for m in target_config.permission_modes if m.dangerous), None)
    return None


def agent_may_ask(
    config: RuntimeConfig,
    mode: str | None,
    default: str | None,
    may_escalate: bool,
    inherited: str | None = None,
) -> None:
    """Raises Forbidden when an agent asks for more than the owner set up (`agents_may_escalate`) or already
    granted the calling session (`inherited`)."""
    chosen = find(config, mode)
    if chosen is None or may_escalate:
        return
    parent = find(config, inherited)
    if chosen.dangerous:
        if parent is not None and parent.dangerous:
            return
        raise Forbidden(
            f"an agent cannot start a session in {chosen.id} (the owner's to choose: launch.agents_may_escalate)"
        )
    ceiling = max(_rank(config, default), _rank(config, inherited)) if parent is not None else _rank(config, default)
    if _rank(config, mode) > ceiling:
        raise Forbidden(
            f"an agent cannot start a session above the default mode ({default or AGENTS_OWN}) in {chosen.id}"
        )
