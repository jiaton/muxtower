"""What a change to the screen rules changes: every screen the tests show, read by the old code and by the new one.

    poetry run python -m tests.screen_proof [--base origin/main] [--all]

The screens are those of `tests/screens.py`, as they are and as the base has them, and every other one the screen tests
read (recorded as they run), and Antigravity's by two made-up files of an owner's, with a
`[layout]` and without, each at
several widths, heights, draft lengths and with more conversation above it, with its own words quoted above it or in
it, and between a resize and the redraw. Both trees read the same text. It prints each group of differences, then the
choices and details lost, by rule and screen; the prompts that would flicker on a resize, or say something else; and
the longest read. Every difference is to be explained in the pull request, a rule that changed as much as a choice
lost: another rule that still reads the choices hides a rule that is cut short. Not collected by pytest.

A screen with colours is read for what only they tell (a suggestion, a hint, a draft) as the test showed it, not at
other sizes: a colour runs over the lines the sizes above would move. Not covered: what is told over time or from
hooks (how long a state has shown, a prompt that a hook opened or closed): each screen is read by itself. The
monitor's tests are the proof there."""

import argparse
import ast
import functools
import inspect
import json
import os
import re
import runpy
import subprocess
import sys
import tempfile
import textwrap
import time
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

DAEMON = Path(__file__).resolve().parents[1]
RECORD = "SCREEN_PROOF_RECORD"
RUNTIMES = {"CODEX_": "codex", "OPENCODE_": "opencode", "AGY_": "antigravity"}  # by a screen's name; else Claude Code
WIDTHS = (45, 60, 80, 120, 200)
HEIGHTS = (13, 20, 24, 50)
PHONE = (45, 20)
DRAFTS = (1, 3, 12, 30)
GROUPS, RUNS = 16, 4  # the test files that show screens, in so many groups, so many run at once
READERS = 2  # processes that read them, for the old code and for the new one
TALL = 300  # lines of conversation, for the longest read
RULE = re.compile(r"^([─▔╌])\1{7,}$")
FRAMED = re.compile(r"[│┃╭╰┌└]")
HEAD = re.compile(r"[ \t]*(?:(?:[●⏺•■❯›>⎿△▲◦][ \t]+)?(?:\d+\.[ \t]+)?(?:\[.\][ \t]+)?)")
SAID = re.compile(r"[●⏺•▸┃]|❯ (?!\d+\.)")
ITEM = {"claude-code": "● ", "codex": "• ", "opencode": "┃  ", "antigravity": "▸ "}
# Read on the screens of Antigravity, whose input box is a plain ">", with settings from when lines were counted.
OWNERS = {
    "own-with-layout": "[layout]\nbottom = '>'\nunder = '[ \\t]|$|─{8,}'\ncomposer = '>'\nitem = '[>▲▸]'\n"
    "typed = '> ?([^\\n]*)'\n",
    "own-without": "prompt = '^>(?! \\d+\\.)[^\\n]*$'\nprompt_last_lines = 12\n",
}
OWN_RULES = """[menu]
cursor = ">"
[[rules]]
name = "ask"
state = "needs_permission"
pattern = '(?m)^ *(?:Run this command|Accept this file edit|Allow calling this tool)\\?'
last_lines = 30
[[rules]]
name = "work"
state = "busy"
pattern = 'esc to (?:cancel|interrupt)'
last_lines = 3
"""
ITEM.update(dict.fromkeys(OWNERS, "▸ "))
Case = dict[str, Any]


def cells(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def cut(text: str, width: int) -> int:
    """How many characters of `text` fit in `width` cells."""
    used = 0
    for i, char in enumerate(text):
        used += cells(char)
        if used > width:
            return i
    return len(text)


def redrawn(text: str, width: int) -> str:
    """The screen as its agent would draw it at `width`: rules across all of it, frames cut, words wrapped under
    where they start. A stand-in for a capture, near enough to move every line."""
    out: list[str] = []
    for line in text.split("\n"):
        if RULE.match(line):
            out.append(line[0] * width)
        elif cells(line) <= width:
            out.append(line)
        elif FRAMED.search(line):
            out.append(line[: cut(line, width - 1)] + line.rstrip()[-1])
        else:
            head = HEAD.match(line)
            under = " " * min(cells(head.group()) if head else 0, width // 2)
            rest = line
            while cells(rest) > width:
                at = cut(rest, width)
                space = rest.rfind(" ", len(under) + 1, at + 1)
                at = space if space > 0 else at
                out.append(rest[:at])
                rest = under + rest[at:].lstrip()
            out.append(rest)
    return "\n".join(out)


def width_of(text: str) -> int:
    """The pane's width: its widest rule's, else its widest line's."""
    lines = text.split("\n")
    rules = [cells(line) for line in lines if RULE.match(line)]
    return max(rules or [cells(line) for line in lines] or [80])


def bottom(text: str, rows: int) -> str:
    return "\n".join(text.rstrip("\n").split("\n")[-rows:]) + "\n"


def wrapped_rows(text: str, width: int) -> list[int]:
    return [max(1, -(-cells(line) // width)) for line in text.rstrip("\n").split("\n")]


def with_draft(runtime: Any, text: str, count: int) -> str | None:
    """The screen with `count` lines typed in its input box; None when it shows none."""
    lines = text.rstrip("\n").split("\n")
    read = runtime.layout.read(lines) if runtime.layout else None
    if read is None or read.composer is None:
        return None
    at = read.composer
    lead = "  ┃  " if "┃" in lines[at] else "  "
    more = [f"{lead}line {n} of the draft" for n in range(2, count + 1)]
    first = lines[at].rstrip() + (" plan the launch" if "┃" not in lines[at] else "  plan the launch")
    return "\n".join([*lines[:at], first, *more, *lines[at + 1 :]]) + "\n"


def talk(runtime: str, lines: int) -> str:
    item = ITEM[runtime]
    said = [
        f"{item}Checked step {n} of the launch plan\n  It is written down in docs/launch.md\n" for n in range(lines)
    ]
    return "\n".join("".join(said).split("\n")[:lines]) + "\n\n"


def quoted(runtime: str, text: str) -> str:
    """A reply that shows the screen itself, drawn above it."""
    return f"{ITEM[runtime]}The dialog looks like this:\n\n{textwrap.indent(text, '  ')}\n"


def inside(text: str) -> str | None:
    """A dialog about a command, a diff or a message whose words are that dialog's own, under its title."""
    lines = text.split("\n")
    said = max((i for i, line in enumerate(lines) if SAID.match(line)), default=-1)
    top = next((i for i in range(said + 1, len(lines) - 1) if RULE.match(lines[i]) and lines[i][0] in "─▔"), None)
    title = next((i for i in range((top or 0) + 1, len(lines)) if lines[i].strip()), None) if top is not None else None
    if top is None or title is None:
        return None
    own = textwrap.indent("\n".join(lines[top:]).strip("\n"), "   ").split("\n")
    return "\n".join([*lines[: title + 1], "", *own, "", *lines[title + 1 :]])


def variants(runtime: Any, text: str) -> Iterator[tuple[str, str, int]]:
    """(what was done to it, the screen, the pane's width)."""
    name, wide = runtime.name, width_of(text)
    text = text.rstrip("\n") + "\n"
    yield "as is", text, wide
    for width in WIDTHS:
        yield f"{width} wide", redrawn(text, width), width
    for rows in HEIGHTS:
        yield f"{rows} high", bottom(text, rows), wide
    yield "phone", bottom(redrawn(text, PHONE[0]), PHONE[1]), PHONE[0]
    for count in DRAFTS:
        if (typed := with_draft(runtime, text, count)) is not None:
            yield f"draft of {count}", typed, wide
    yield "after talk", talk(name, 40) + text, wide
    yield "after its quote", quoted(name, text) + "\n" + text, wide
    if (own := inside(text)) is not None:
        yield "with itself in it", own, wide
        yield "with itself in it, phone", bottom(redrawn(own, PHONE[0]), PHONE[1]), PHONE[0]
    yield "tall", talk(name, TALL) + text, wide
    if name in OWNERS:  # an earlier message looks like its input box
        yield "under a message", f"> Please go on\n\n{text}", wide
        yield "far under a message", f"> Please go on\n\n{talk(name, 40)}{text}", wide
        draft = "\n".join(f"  {line}".rstrip() for line in text.rstrip("\n").split("\n"))
        yield "quoted in a draft", f"{talk(name, 4)}> Look at this:\n{draft}\n", wide
    # Resized, not yet drawn again: the lines as they were (tmux joins what it wrapped), fewer of them in the pane.
    for width in (PHONE[0], WIDTHS[-1]):
        lines, rows = text.rstrip("\n").split("\n"), wrapped_rows(text, width)
        first = next(i for i in range(len(rows)) if sum(rows[i:]) <= max(HEIGHTS[-1], rows[-1]))
        yield f"resize to {width}", "\n".join(lines[first:]) + "\n", width


def with_owners(load_runtimes: Any) -> Any:
    """The shipped runtimes, and two made up as an owner's files are (`OWNERS`)."""
    with tempfile.TemporaryDirectory() as folder:
        for name, layout in OWNERS.items():
            (Path(folder) / f"{name}.toml").write_text(f'name = "{name}"\nbinary = "{name}"\n{layout}{OWN_RULES}')
        return load_runtimes(Path(folder))


def runtime_named(constant: str) -> str:
    return next((name for prefix, name in RUNTIMES.items() if constant.startswith(prefix)), "claude-code")


Shown = tuple[str, str, str, list[int] | None, bool]


def recorded_in_tests() -> list[Shown]:
    """(runtime, name, screen, cursor, whether it is read for its colours) of every screen a test
    reads, from the test files that hold one."""
    files = []
    for path in sorted((DAEMON / "tests").glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        said = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        drawn = any(s.count("\n") > 1 and re.search(r"[❯›┃]|[─▔]{4}|\n> ", s) for s in said)
        if drawn or any(
            {"screens", "dialog_captures"} & {getattr(n, "id", None), getattr(n, "name", None)} for n in ast.walk(tree)
        ):
            files.append(f"tests/{path.name}")
    with tempfile.TemporaryDirectory() as temp, ThreadPoolExecutor(RUNS) as runs:

        def show(n: int) -> list[Shown]:
            out = Path(temp) / f"{n}.jsonl"
            done = subprocess.run(  # noqa: S603 - this interpreter, our own tests
                [sys.executable, "-m", "pytest", "-q", "-x", "-p", "tests.screen_proof", *files[n::GROUPS]],
                cwd=DAEMON, env={**os.environ, RECORD: str(out)}, capture_output=True, text=True, check=False,
            )  # fmt: skip
            if done.returncode:
                sys.exit(f"the tests that show the screens fail:\n{done.stdout[-3000:]}")
            said = out.read_text(encoding="utf-8").splitlines() if out.exists() else []
            return [tuple(json.loads(line)) for line in said]  # type: ignore[misc]

        return [each for group in runs.map(show, range(GROUPS)) for each in group]


def pytest_configure(config: Any) -> None:
    """As a pytest plugin: keeps each screen a shipped agent's rules read."""
    path = os.environ.get(RECORD)
    if path is None:
        return
    from muxtower.runtimes.spec import Runtime

    seen: set[tuple[Any, ...]] = set()

    def keeping(reader: str, coloured: bool) -> None:
        plain = getattr(Runtime, reader)

        @functools.wraps(plain)  # `timed` asks what it takes
        def kept(self: Any, screen: str, *args: Any, **kwargs: Any) -> Any:
            cursor = (args[0] if args else kwargs.get("cursor")) if reader == "typed_text" else None
            key = (self.name, screen.rstrip(), cursor, coloured)
            if self.name in ITEM and screen.strip() and key not in seen:
                seen.add(key)
                test = os.environ.get("PYTEST_CURRENT_TEST", "").split(" ")[0].removeprefix("tests/")
                with open(path, "a", encoding="utf-8") as out:
                    out.write(json.dumps([self.name, test, screen, cursor, coloured]) + "\n")
            return plain(self, screen, *args, **kwargs)

        setattr(Runtime, reader, kept)

    keeping("classify", False)
    keeping("typed_text", True)
    keeping("suggestion_of", True)


def constants(module: dict[str, Any]) -> dict[str, str]:
    return {k: v for k, v in module.items() if k.isupper() and isinstance(v, str)}


def corpus(base: Path | None = None) -> list[Case]:
    """Every reading to do. `base`: the base's own `screens.py`, whose samples that changed or went are read too."""
    from muxtower.runtimes.spec import load_runtimes
    from tests import screens

    runtimes = with_owners(load_runtimes)
    now = constants(vars(screens))
    was = constants(runpy.run_path(str(base))) if base else {}
    named: list[Shown] = [(runtime_named(k), k, v, None, False) for k, v in now.items()]
    named += [(runtime_named(k), f"{k} (as in the base)", v, None, False) for k, v in was.items() if now.get(k) != v]
    named += [(own, k, v, None, False) for own in OWNERS for k, v in now.items() if k.startswith("AGY_")]
    found: list[Case] = []
    seen: set[tuple[str, str]] = set()
    drawn: set[tuple[str, str, int]] = set()
    shown: Counter[str] = Counter()  # a test may show many: each its own number
    for runtime, name, raw, cursor, coloured in named + recorded_in_tests():
        text = re.sub(r"\x1b(?:\[[0-9;:]*m|\]8;[^\x07\x1b]*(?:\x07|\x1b\\))", "", raw)
        if coloured:
            shown[name] += 1
            case = {"runtime": runtime, "screen": f"{name} #{shown[name]}", "how": "in colour", "text": text}
            found.append({**case, "width": width_of(text), "ansi": raw, "cursor": cursor})
            continue
        if "\n" not in text.strip("\n") or (runtime, text.rstrip()) in seen:
            continue
        seen.add((runtime, text.rstrip()))
        shown[name] += 1
        name = f"{name} #{shown[name]}" if "::" in name else name
        for how, screen, width in variants(runtimes[runtime], text):
            if how == "as is" or how.startswith("resize") or (runtime, screen, width) not in drawn:
                found.append({"runtime": runtime, "screen": name, "how": how, "text": screen, "width": width})
            drawn.add((runtime, screen, width))
    return found


def timed(runtime: Any, case: Case) -> tuple[Any, float]:
    given = {"width": case["width"]} if "width" in inspect.signature(runtime.classify).parameters else {}
    started = time.perf_counter()
    found = runtime.classify(case["text"], **given)
    return found, time.perf_counter() - started


def read(cases: list[Case]) -> list[Case]:
    """What this process's code reads off each: all an owner or an agent is told, or that decides what is typed."""
    from muxtower.runtimes.spec import load_runtimes

    runtimes = with_owners(load_runtimes)
    out = []
    for case in cases:
        runtime = runtimes[case["runtime"]]
        c, took = timed(runtime, case)
        repository = c.rule in runtime.trust_options and runtime.trusts_repository(c.rule, case["text"])
        menu = runtime.parse_menu(case["text"])  # as an approval reads it before it presses a key
        ansi, at = case.get("ansi"), case.get("cursor")
        trusting = runtime.trust_options.get(c.rule or "")
        out.append({
            "state": str(c.state), "rule": c.rule, "kind": c.kind, "tool": c.tool_name, "detail": c.detail,
            "options": [[o.key, o.label] for o in c.options], "cursor": c.menu.cursor if c.menu else None,
            "more": getattr(c, "more_choices", False) or None,  # nor this
            "unsure": getattr(c, "unsure", False) or None,
            "recommended": None if getattr(c, "more_choices", False) else runtime.choose_option(c.state, c.options),
            "takes_text": c.takes_text, "login": c.login,
            "deliver_after": c.deliver_after, "sender": c.sender, "box": c.box_shown,
            "live": getattr(c, "live_choices", None),  # not said by a base from before it
            "trust": [o.key for o in c.options if trusting and trusting.search(o.label)],
            "whole_repository": bool(repository), "queue": str(runtime.queue_of(case["text"])),
            "running": getattr(runtime, "background_tasks_of", lambda _: [])(case["text"]),  # nor this
            "suggestion": runtime.suggestion_line_of(case["text"]), "typed": runtime.typed_in(case["text"]),
            "holds": str(runtime.box_state((case["text"], None))),
            "menu": [menu.cursor, *([o.key, o.label] for o in menu.options)] if menu else None,
            "in_colour": [runtime.suggestion_of(ansi), runtime.typed_text(ansi, tuple(at) if at else None)]
            if ansi is not None else None,
            "took": took, "slowest": list(c.slowest) if c.slowest else None,
        })  # fmt: skip
    for i in sorted(range(len(out)), key=lambda i: -out[i]["took"])[:20]:  # a busy moment is no slow rule: again
        for _ in range(3):
            c, took = timed(runtimes[cases[i]["runtime"]], cases[i])
            if took < out[i]["took"]:
                out[i].update(took=took, slowest=list(c.slowest) if c.slowest else None)
    return out


def read_all(sources: list[Path], cases: list[Case], temp: Path) -> list[list[Case]]:
    """What each source's code reads off every case, a few processes at once."""
    parts = []
    for n in range(READERS):
        parts.append(temp / f"cases-{n}.json")
        parts[n].write_text(json.dumps(cases[n::READERS]), encoding="utf-8")
    with ThreadPoolExecutor(READERS * len(sources)) as readers:
        asked = [[readers.submit(read_in, source, part) for part in parts] for source in sources]
    said = []
    for each in asked:
        whole: list[Case] = [{}] * len(cases)
        for n, part in enumerate(each):
            whole[n::READERS] = part.result()
        said.append(whole)
    return said


def read_in(source: Path, cases: Path) -> list[Case]:
    done = subprocess.run(  # noqa: S603 - this interpreter, this file
        [sys.executable, "-m", "tests.screen_proof", "--read", str(cases)],
        cwd=DAEMON, env={**os.environ, "PYTHONPATH": str(source)}, capture_output=True, text=True, check=False,
    )  # fmt: skip
    if done.returncode:
        sys.exit(done.stderr[-3000:])
    said = json.loads(done.stdout)
    if not Path(said["code"]).is_relative_to(source.resolve()):
        sys.exit(f"read by {said['code']}, not by {source}")
    return said["read"]  # type: ignore[no-any-return]


def lost(field: str, old: Case, new: Case) -> bool:
    return bool(old[field]) and (not new[field] if field == "detail" else len(new[field]) < len(old[field]))


PROMPTS = ("needs_", "plan_")


def resized(cases: list[Case], reads: list[Case]) -> Iterator[tuple[Case, Case, Case]]:
    """(case, how its prompt reads, how it reads between a resize and the redraw), for each screen that is one."""
    whole = {(c["runtime"], c["screen"]): r for c, r in zip(cases, reads, strict=True)
             if c["how"] == "as is" and r["state"].startswith(PROMPTS)}  # fmt: skip
    for c, r in zip(cases, reads, strict=True):
        if c["how"].startswith("resize") and (prompt := whole.get((c["runtime"], c["screen"]))):
            yield c, prompt, r


def flickers(cases: list[Case], reads: list[Case]) -> list[str]:
    """The prompts that stop being one between a resize and the redraw: they would come back as new, pushed again."""
    return [
        f"{c['runtime']} {c['screen']}, {c['how']}: {now['state']}"
        for c, _was, now in resized(cases, reads)
        if not now["state"].startswith(PROMPTS)
    ]


def says_otherwise(cases: list[Case], reads: list[Case]) -> list[str]:
    """The prompts that stay one there and say another tool, detail or choices meanwhile."""
    return [
        f"{c['runtime']} {c['screen']}, {c['how']}: "
        + "; ".join(f"{f} {was[f]!r} -> {now[f]!r}" for f in ("tool", "detail", "options") if was[f] != now[f])
        for c, was, now in resized(cases, reads)
        if now["state"].startswith(PROMPTS) and any(was[f] != now[f] for f in ("tool", "detail", "options"))
    ]


def report(cases: list[Case], old: list[Case], new: list[Case], every: bool) -> int:
    fields = [f for f in new[0] if f not in ("took", "slowest")]
    groups: dict[tuple[Any, ...], list[int]] = defaultdict(list)
    for i, (was, now) in enumerate(zip(old, new, strict=True)):
        if changed := tuple(f for f in fields if was[f] != now[f]):
            groups[cases[i]["runtime"], was["rule"], now["rule"], changed].append(i)
    print(f"{len({(c['runtime'], c['screen']) for c in cases})} screens, {len(cases)} readings, "
          f"{sum(map(len, groups.values()))} read otherwise")  # fmt: skip
    for (runtime, was, now, changed), at in sorted(groups.items(), key=str):
        print(f"\n{runtime}: {was} -> {now}, {', '.join(changed)}: {len(at)} readings")
        for i in at if every else at[:3]:
            print(f"  {cases[i]['screen']}, {cases[i]['how']}")
            for f in changed:
                print(f"    {f}: {old[i][f]!r} -> {new[i][f]!r}")
    other = {(c["runtime"], c["screen"]) for c, a, b in zip(cases, old, new, strict=True) if a["rule"] != b["rule"]}
    print(f"\nScreens another rule reads: {len(other)}")
    for field in ("options", "detail"):
        by_rule: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        for case, was, now in zip(cases, old, new, strict=True):
            if lost(field, was, now):
                by_rule[f"{case['runtime']} {was['rule']}"][case["screen"]].append(case["how"])
        print(f"\nScreens that lose {field}: {len({n for names in by_rule.values() for n in names})}")
        for rule, screens in sorted(by_rule.items()):
            print(f"  {rule}: {len(screens)}")
            for name, how in screens.items():
                print(f"    {name}: {', '.join(how)}")
    for said, of in (("that flicker", flickers), ("that say something else", says_otherwise)):
        for name, reads in (("old", old), ("new", new)):
            those = of(cases, reads)
            print(f"\nPrompts {said} on a resize, {name}: {len(those)}", *(those if every else those[:12]), sep="\n  ")
    for name, reads in (("old", old), ("new", new)):
        i = max(range(len(cases)), key=lambda i: reads[i]["took"])
        s = max((j for j in range(len(cases)) if reads[j]["slowest"]), key=lambda j: reads[j]["slowest"][1])
        print(f"\nLongest read, {name}: {reads[i]['took'] * 1000:.1f} ms ({cases[i]['screen']}, {cases[i]['how']}); "
              f"longest match: {reads[s]['slowest'][1] * 1000:.1f} ms ({reads[s]['slowest'][0]}, {cases[s]['screen']}, "
              f"{cases[s]['how']})")  # fmt: skip
    return len(groups)


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--base", default="origin/main", help="what the new code is compared with")
    parser.add_argument("--all", action="store_true", help="every reading of each difference, not the first three")
    parser.add_argument("--read", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.read:
        import muxtower

        print(json.dumps({"code": muxtower.__file__, "read": read(json.loads(args.read.read_text(encoding="utf-8")))}))
        return
    base = subprocess.run(  # noqa: S603 - where this branch left it: what came there since is not its change
        ["git", "merge-base", "HEAD", args.base],  # noqa: S607
        cwd=DAEMON,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    with tempfile.TemporaryDirectory() as temp:
        archive = subprocess.run(  # noqa: S603
            ["git", "archive", base, "daemon/src/muxtower", "daemon/tests/screens.py"],  # noqa: S607
            cwd=DAEMON.parent, capture_output=True, check=True,
        )  # fmt: skip
        subprocess.run(["tar", "-x", "-C", temp], input=archive.stdout, check=True)  # noqa: S603, S607
        started = time.perf_counter()
        cases = corpus(Path(temp) / "daemon" / "tests" / "screens.py")
        found = time.perf_counter()
        old, new = read_all([Path(temp) / "daemon" / "src", DAEMON / "src"], cases, Path(temp))
        done = time.perf_counter()
        print(f"Compared with {base[:8]}; screens found in {found - started:.0f} s, read in {done - found:.0f} s")
        report(cases, old, new, args.all)


if __name__ == "__main__":
    main()
