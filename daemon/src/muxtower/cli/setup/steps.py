"""`muxtower setup`'s steps as data, and the plain question-and-answer runner that walks them.

A step is a title, a question, its current value, its options (the first is the default, so it never
installs anything into the system) and what applying one does. Everything a step touches outside the process (the
daemon, the service managers, the terminal, the clock) comes through `Context`, so tests replace all of it."""

import tempfile
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from muxtower.cli.client import LocalDaemon
from muxtower.cli.setup.system import System
from muxtower.config import Settings


def clean(text: object) -> str:
    """Text safe to print to the terminal: control and format characters (escape sequences, C1, bidi marks) are
    dropped. Device names and other values the daemon or another program give are not ours to trust."""
    return "".join(c for c in str(text) if unicodedata.category(c) not in ("Cc", "Cf"))


class Mark(StrEnum):
    """How something stands, said with every status and result; the word itself is what the screen prints."""

    OK = "ok"
    WARNING = "warning"
    PROBLEM = "problem"


class Screen(Protocol):
    """What setup draws with (`screen.py`). Every text is cleaned there; none is read as markup."""

    def header(self, title: str) -> None: ...

    def status(self, mark: Mark, text: str) -> None: ...

    def line(self, text: str) -> None: ...

    def note(self, text: str) -> None: ...

    def choices(self, question: str, options: "list[Option]") -> None: ...


@dataclass
class Context:
    daemon: LocalDaemon
    load: Callable[[], Settings]  # the settings as the config file says now (a step may change it)
    system: System
    ask: Callable[[str], str]
    screen: Screen
    platform: str
    env: Mapping[str, str]
    home: Path
    now: Callable[[], datetime]  # aware, UTC
    clock: Callable[[], float]  # monotonic seconds
    sleep: Callable[[float], None]
    python: str  # the interpreter a service runs, by a path that outlives an upgrade (`stable_python`)
    prefix: str  # the environment muxtower runs from (`sys.prefix`)
    module_file: str  # muxtower's own `__file__`
    inside_claude: bool = False
    temp_dir: str = field(default_factory=tempfile.gettempdir)  # an install under it lasts for this run only
    verbose: bool = False

    @property
    def settings(self) -> Settings:
        return self.daemon.settings

    def reload(self) -> None:
        """After a step changed the config file, the next steps read it again."""
        settings = self.load()
        self.daemon.settings, self.daemon.url = settings, settings.local_url

    def say(self, *lines: str) -> None:
        for line in lines:
            self.screen.line(line)


@dataclass(frozen=True)
class Option:
    key: str
    label: str
    detail: str = ""


@dataclass(frozen=True)
class Status:
    mark: Mark
    text: str


@dataclass(frozen=True)
class Outcome:
    """What applying an option did: one short result, and only what the owner may need besides."""

    ok: bool
    result: str
    notes: list[str] = field(default_factory=list)  # always shown: a command to run, what happens later
    details: list[str] = field(default_factory=list)  # with --verbose
    changed: bool = False  # something on this machine is not as it was
    warning: bool = False  # done, but not all is well

    @property
    def mark(self) -> Mark:
        return (Mark.WARNING if self.warning else Mark.OK) if self.ok else Mark.PROBLEM


@dataclass(frozen=True)
class Step:
    key: str
    title: str
    question: str
    current: Callable[[Context], Status]
    options: Callable[[Context], list[Option]]
    apply: Callable[[Context, Option], Outcome]


TRIES = 3


def wait_up(ctx: Context, seconds: float = 30.0) -> bool:
    """Whether the daemon answers within `seconds` (a service just started)."""
    end = ctx.clock() + seconds
    while ctx.clock() < end:
        if ctx.daemon.running():
            return True
        ctx.sleep(0.5)
    return ctx.daemon.running()


def choose(ctx: Context, options: list[Option], prompt: str) -> Option:
    """The option picked by number; Enter or end of input: the first. A wrong answer asks again, then the first."""
    if len(options) == 1:
        return options[0]
    for _ in range(TRIES):
        try:
            answer = ctx.ask(prompt).strip()
        except EOFError:
            ctx.say("")  # Ctrl-D leaves the cursor on the question's line
            return options[0]
        if not answer:
            return options[0]
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1]
        ctx.say(f"Type a number from 1 to {len(options)}, or Enter for 1.")
    return options[0]


def yes(ctx: Context, question: str, default: bool, no_answer: bool | None = None) -> bool:
    """Enter: `default`; end of input: `no_answer`, or `default` when not given."""
    try:
        answer = ctx.ask(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
    except EOFError:
        return default if no_answer is None else no_answer
    return default if not answer else answer in ("y", "yes")


def run_step(ctx: Context, step: Step, number: int = 1, total: int = 1) -> Outcome:
    ctx.screen.header(f"Step {number} of {total} · {step.title}" if total > 1 else step.title)
    now = step.current(ctx)
    ctx.screen.status(now.mark, now.text)
    options = step.options(ctx)
    if len(options) > 1:
        ctx.screen.choices(step.question, options)
    picked = choose(ctx, options, "Choice (Enter: 1): ")
    outcome = step.apply(ctx, picked)
    ctx.screen.status(outcome.mark, outcome.result)
    for note in outcome.notes + (outcome.details if ctx.verbose else []):
        ctx.screen.note(note)
    return outcome


def run_steps(ctx: Context, steps: list[Step]) -> list[tuple[Step, Outcome]]:
    """Each step in turn; a failed one is said and the next runs. Ctrl-C ends the walk (what was done stays)."""
    done: list[tuple[Step, Outcome]] = []
    for number, step in enumerate(steps, 1):
        try:
            outcome = run_step(ctx, step, number, len(steps))
        except KeyboardInterrupt:
            ctx.say("", "Setup stopped; what was done stays. `muxtower setup` goes on from here.")
            break
        done.append((step, outcome))
        ctx.reload()
    if done:
        summary(ctx, done, steps[len(done) :])
    return done


def summary(ctx: Context, done: list[tuple[Step, Outcome]], left: list[Step]) -> None:
    """What changed and what did not, each as it stands now."""
    ctx.screen.header("Summary")
    groups = [
        ("Changed", [s for s, o in done if o.ok and o.changed]),
        ("Not changed", [s for s, o in done if o.ok and not o.changed]),
        ("Not done (see above)", [s for s, o in done if not o.ok]),
        ("Not reached", left),
    ]
    for title, steps in groups:
        if steps:
            ctx.say(f"{title}:")
        for step in steps:
            now = step.current(ctx)
            ctx.screen.status(now.mark, f"{step.title}: {now.text}")


def report(ctx: Context, steps: list[Step]) -> None:
    """Each step's current value, changing nothing."""
    for number, step in enumerate(steps, 1):
        now = step.current(ctx)
        ctx.screen.status(now.mark, f"{number}. {step.title}: {now.text}")


def pick_steps(ctx: Context, steps: list[Step]) -> list[Step]:
    """On a machine set up before: which steps to change (numbers); Enter: none."""
    report(ctx, steps)
    try:
        answer = ctx.ask("Change which? (numbers, e.g. 2 3; Enter: nothing) ")
    except EOFError:
        return []
    picked = []
    for word in answer.replace(",", " ").split():
        if word.isdigit() and 1 <= int(word) <= len(steps) and steps[int(word) - 1] not in picked:
            picked.append(steps[int(word) - 1])
    return sorted(picked, key=steps.index)
