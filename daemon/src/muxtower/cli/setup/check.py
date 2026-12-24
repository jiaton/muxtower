"""Step 1: what this machine has for muxtower: tmux, and the agents (each runtime's binary on the PATH)."""

from muxtower.cli.serve import INSIDE_CLAUDE_WARNING
from muxtower.cli.setup.steps import Context, Mark, Option, Outcome, Status, Step
from muxtower.infra.requirements import tmux_missing
from muxtower.runtimes.spec import load_runtimes


def agents(ctx: Context) -> tuple[list[str], list[str]]:
    """(found, not found): each runtime's command, as its runtime file names it."""
    found: list[str] = []
    missing: list[str] = []
    for runtime in load_runtimes(ctx.settings.config_dir / "runtimes").values():
        binary = runtime.config.binary
        if binary in found or binary in missing:
            continue
        (found if ctx.system.which(binary) else missing).append(binary)
    return found, missing


def current(ctx: Context) -> Status:
    missing = tmux_missing(ctx.system.which("tmux") is not None, ctx.platform, ctx.system.which)
    found, absent = agents(ctx)
    said = [missing or "tmux found"]
    if found:
        said.append(f"agents found: {', '.join(found)}")
        if absent and ctx.verbose:
            said.append(f"not found: {', '.join(absent)}")
    else:
        said.append(f"no agent found (looked for: {', '.join(absent)})")
    mark = Mark.PROBLEM if missing else Mark.OK if found else Mark.WARNING
    return Status(mark, "; ".join(said))


def options(ctx: Context) -> list[Option]:
    return [Option("continue", "Continue"), Option("again", "Check again", "after installing something")]


def apply(ctx: Context, option: Option) -> Outcome:
    now = current(ctx)
    notes = [f"warning: {INSIDE_CLAUDE_WARNING}"] if ctx.inside_claude else []
    said = {
        Mark.OK: "This machine has what muxtower needs",
        Mark.WARNING: "Install an agent, then run `muxtower setup check`",
        Mark.PROBLEM: "No session can start until tmux is installed",
    }[now.mark]
    if option.key == "again":
        said = f"Now: {now.text}"
    return Outcome(now.mark != Mark.PROBLEM, said, notes, warning=now.mark == Mark.WARNING or bool(notes))


CHECK = Step("check", "Checks", "Go on?", current, options, apply)
