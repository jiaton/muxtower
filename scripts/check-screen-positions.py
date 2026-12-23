#!/usr/bin/env python3
"""A screen is read by what its lines are (`[layout]`, `last_item`, `status_bar`), never by how many there are: the same
words must read the same at any width, height, draft or status bar (ARCHITECTURE rule: detection by position is refused).

Finds, in the runtime files, a setting that counts lines (`*_lines`) and a pattern that takes a bounded run of lines
(`(?:[^\\n]*\\n){0,5}`) or skips lines whatever they say (`[^\\n]*\\n[^\\n]*\\n`), and a setting left at a default that counts;
in the daemon, a slice of the last lines of a screen (`lines[-n:]`), a distance taken from such a setting (`box + n_lines`)
and a setting that would let a runtime file count them. Each fails unless screen-positions-allowed.txt lists it, as often as it is there, with why:
those from before the rule, each to go with its dialog, and what is no distance. An entry that no longer matches fails
too. `--self-test` checks the check."""

import ast
import re
import re._constants as sre
import re._parser as sre_parse
import sys
import tomllib
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DAEMON = ROOT / "daemon" / "src" / "muxtower"
ALLOWED = ROOT / "scripts" / "screen-positions-allowed.txt"
COUNTS = re.compile(r"(?:^|_)lines$")
# What a screen's lines are called in the daemon.
LINES = re.compile(r"(?:^|_)(?:lines?|rows?|screen|shown|seen|dialog|above|below|under|where|captured?|pane)(?:$|_)")
NEWLINE = 10
# A count a runtime file leaves at its default still counts: (table, the key that puts it to use, the count).
DEFAULTS = (
    ("", "prompt", "prompt_last_lines"), ("", "panel_rule", "panel_lines"), ("menu", "cursor", "search_last_lines"),
    ("context", "detail", "last_lines"), ("context", "tool", "tool_lines"), ("submit", "box", "last_lines"),
    ("send_queued", "shown", "last_lines"), ("interaction", "hints", "bottom_lines"),
)  # fmt: skip
# Lines that are no agent's screen, or one shown and not judged: nothing about a session's state is told from them.
NO_SCREEN = {
    ("infra/tmux.py", "TmuxCli.started"): "what a failed tmux command said",
    ("mcp/service.py", "McpTools.read_session"): "how much of a screen an agent is shown",
    ("sessions/claude_files.py", "_continued_in"): "the end of a transcript file",
}


def _holds_newline(items: object) -> bool:
    if isinstance(items, sre_parse.SubPattern):
        return any(_holds_newline(item) for item in items)
    if isinstance(items, tuple):
        if len(items) == 2 and items == (sre.LITERAL, NEWLINE):
            return True
        return any(_holds_newline(part) for part in items if isinstance(part, (tuple, list, sre_parse.SubPattern)))
    return isinstance(items, list) and any(_holds_newline(item) for item in items)


def bounded_runs(pattern: str) -> int:
    """How many times it takes up to so many lines. An optional line (`?`) is no count."""
    try:
        parsed = sre_parse.parse(pattern)
    except (re.error, OverflowError):
        return 0
    found = 0

    def walk(part: object) -> None:
        nonlocal found
        if isinstance(part, tuple) and len(part) == 2 and part[0] in (sre.MAX_REPEAT, sre.MIN_REPEAT):
            _least, most, inner = part[1]
            found += most is not sre.MAXREPEAT and most > 1 and _holds_newline(inner)
        if isinstance(part, (tuple, list, sre_parse.SubPattern)):
            for inner in part:
                walk(inner)

    walk(parsed)
    return found


def _any_line(item: object, end: object) -> bool:
    """`[^\\n]*` or `.*` (a line, whatever it says), then its end."""
    if not (isinstance(item, tuple) and item[0] in (sre.MAX_REPEAT, sre.MIN_REPEAT) and end == (sre.LITERAL, NEWLINE)):
        return False
    _least, most, inner = item[1]
    return most is sre.MAXREPEAT and list(inner) in ([(sre.NOT_LITERAL, NEWLINE)], [(sre.ANY, None)])


def skips(pattern: str) -> int:
    """How many times it passes two or more whole lines, whatever they say: a fixed number of lines."""
    try:
        parsed = sre_parse.parse(pattern)
    except (re.error, OverflowError):
        return 0
    found = 0

    def walk(part: object) -> None:
        nonlocal found
        if isinstance(part, sre_parse.SubPattern):
            items, at, run = list(part), 0, 0
            while at < len(items):
                if at + 1 < len(items) and _any_line(items[at], items[at + 1]):
                    run, at = run + 1, at + 2
                    found += run == 2
                else:
                    run, at = 0, at + 1
        if isinstance(part, (tuple, list, sre_parse.SubPattern)):
            for inner in part:
                walk(inner)

    walk(parsed)
    return found


def in_runtime_file(source: str) -> Iterator[tuple[str, str]]:
    """(where, form) of each: the rule's name, or the table, and its key."""

    def walk(value: object, where: str) -> Iterator[tuple[str, str]]:
        if isinstance(value, dict):
            named = value.get("name") if where else None
            where = f"{where}:{named}" if isinstance(named, str) else where
            for key, inner in value.items():
                at = f"{where}.{key}" if where else key
                if COUNTS.search(key) and isinstance(inner, int):
                    yield at, "count"
                yield from walk(inner, at)
        elif isinstance(value, list):
            for inner in value:
                yield from walk(inner, where)
        elif isinstance(value, str):
            for _ in range(bounded_runs(value)):
                yield where, "run"
            for _ in range(skips(value)):
                yield where, "skip"

    data = tomllib.loads(source)
    yield from walk(data, "")
    for table, used, count in DEFAULTS:
        settings = data.get(table, {}) if table else data
        if settings.get(used) and count not in settings:
            yield f"{table}.{count}" if table else count, "default"


def _words(node: ast.expr) -> str:
    """The name of what is sliced: `lines`, `self.lines`, `text.splitlines()`, `lines[:box]`, `[l for l in lines]`."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Call):
        return "lines" if isinstance(node.func, ast.Attribute) and node.func.attr == "splitlines" else _words(node.func)
    if isinstance(node, ast.Subscript):
        return _words(node.value)
    if isinstance(node, (ast.ListComp, ast.GeneratorExp)):
        return _words(node.generators[0].iter)
    return ""


def _counts(node: ast.expr) -> bool:
    """A setting that says how far to look; `choice_lines` says how a choice is drawn."""
    return isinstance(node, ast.Attribute) and node.attr.endswith("_lines") and node.attr != "choice_lines"


def in_code(source: str, settings: bool = False) -> Iterator[tuple[str, str]]:
    """(function, form) of each. `settings`: also the settings of a runtime file, declared here, and patterns."""

    def visit(node: ast.AST, scope: list[str]) -> Iterator[tuple[str, str]]:
        for child in ast.iter_child_nodes(node):
            inner = scope
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                inner = [*scope, child.name]
            where = ".".join(scope) or "<module>"
            if isinstance(child, ast.Subscript) and isinstance(child.slice, ast.Slice):
                lower = child.slice.lower
                if (
                    isinstance(lower, ast.UnaryOp)
                    and isinstance(lower.op, ast.USub)
                    and LINES.search(_words(child.value))
                ):
                    yield where, "slice"
            # So many lines from a place, or more than so many: `box + self.config.panel_lines`, `n > config.bottom_lines`.
            if settings and isinstance(child, ast.BinOp) and isinstance(child.op, (ast.Add, ast.Sub)):
                if _counts(child.left) or _counts(child.right):
                    yield where, "distance"
            if settings and isinstance(child, ast.Compare) and any(map(_counts, [child.left, *child.comparators])):
                if any(isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for op in child.ops):
                    yield where, "distance"
            if settings and isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
                if COUNTS.search(child.target.id) and scope and ast.unparse(child.annotation) == "int":
                    yield f"{where}.{child.target.id}", "count"
            if settings and isinstance(child, ast.Constant) and isinstance(child.value, str):
                for _ in range(bounded_runs(child.value)):
                    yield where, "run"
            yield from visit(child, inner)

    return visit(ast.parse(source), [])


def found_in(root: Path) -> Counter[tuple[str, str, str]]:
    found: Counter[tuple[str, str, str]] = Counter()
    for path in sorted(root.rglob("*")):
        if path.suffix not in (".py", ".toml") or "vendor" in path.parts:
            continue
        source, rel = path.read_text(encoding="utf-8"), path.relative_to(root).as_posix()
        runtimes = rel.startswith("runtimes/")
        if path.suffix == ".toml":
            each = in_runtime_file(source) if "/defaults/" in rel else iter(())
        else:
            each = in_code(source, runtimes)
        found.update((rel, where, form) for where, form in each if (rel, where) not in NO_SCREEN)
    return found


def self_test() -> None:
    clean = "prompt = '^>'\nprompt_last_lines = 4\n[[rules]]\nname = \"a\"\npattern = '(?m)^x[^\\n]*(?:\\n[ \\t][^\\n]*)*\\n─{8,}\\Z'\n"
    assert list(in_runtime_file(clean)) == [("prompt_last_lines", "count")]
    assert list(in_runtime_file(clean.replace("prompt_last_lines = 4\n", ""))) == [("prompt_last_lines", "default")]
    clean = clean.replace("prompt = '^>'\nprompt_last_lines = 4\n", "")
    assert list(in_runtime_file(clean)) == []
    # Each form, added to a file that has none, is found.
    for line, new in (
        ("last_lines = 3", ("rules:a.last_lines", "count")),
        ("detail = ['\\A(?:[^\\n]*\\n){0,4}(x)']", ("rules:a.detail", "run")),
        ("resets = 'x(?:\\n[^\\n]*){2}\\Z'", ("rules:a.resets", "run")),
        ("resets = 'x(?:\\n(?!>)[^\\n]*){0,5}?\\Z'", ("rules:a.resets", "run")),
        ("detail = ['\\A[^\\n]*\\n[^\\n]*\\n(x)']", ("rules:a.detail", "skip")),
        ("[submit]\nbox = 'x'", ("submit.last_lines", "default")),
    ):
        assert list(in_runtime_file(clean + line + "\n")) == [new], line
    assert list(in_runtime_file("prompt_last_lines = 4\n" + clean)) == [("prompt_last_lines", "count")]
    assert list(in_runtime_file(clean + "[submit]\nlast_lines = 9\n")) == [("submit.last_lines", "count")]
    code = """class R:
    tail_lines: int = 4
    def read(self, lines, n, name):
        name[-3:], lines[:-1], lines[2:]
        return X
"""
    assert list(in_code(code)) == []
    assert list(in_code(code, True)) == [("R.tail_lines", "count")]
    for slice_ in ("lines[-n:]", "lines[-5:]", "self.dialog_lines[-n:]", "s.splitlines()[-n:]", "lines[:n][-3:]",
                   "[l for l in lines if l][-n:]", "seen[-rule.many :]", "screen.rstrip().splitlines()[-8:-1]"):  # fmt: skip
        assert list(in_code(code.replace("X", slice_))) == [("R.read", "slice")], slice_
    for distance in ("box + self.config.panel_lines", "max(len(lines) - s.last_lines, 0)", "len(x) > c.bottom_lines"):
        assert list(in_code(code.replace("X", distance), True))[1:] == [("R.read", "distance")], distance
    assert list(in_code(code.replace("X", 'r"(?:\\n[^\\n]*){0,5}"'), True))[1:] == [("R.read", "run")]


def main() -> int:
    if sys.argv[1:] == ["--self-test"]:
        self_test()
        return 0
    allowed: dict[tuple[str, str, str], int] = {}
    for line in ALLOWED.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            path, where, form, times, why = line.split("\t")
            if not why.strip():
                raise ValueError(f"{path} {where}: say why")
            allowed[(path, where, form)] = int(times)
    found = found_in(DAEMON)
    says = {
        "count": "counts lines",
        "run": "a pattern over a bounded run of lines",
        "slice": "the last lines, by number",
        "skip": "a pattern that passes a number of lines whatever they say",
        "default": "counts lines by a default it does not set",
        "distance": "so many lines from a place on the screen",
    }
    for (path, where, form), times in sorted(found.items()):
        if times > allowed.get((path, where, form), 0):
            print(f"daemon/src/muxtower/{path}: {where}: {says[form]}. Say what the lines look like instead: a rule with "
                  "last_item or status_bar, and [layout] (docs/adding-a-runtime.md)")  # fmt: skip
    for key, times in sorted(allowed.items()):
        if times > found.get(key, 0):
            print(
                f"scripts/screen-positions-allowed.txt: found {found.get(key, 0)} times, not {times}: {' '.join(key)}"
            )
    return int(dict(found) != allowed)


if __name__ == "__main__":
    sys.exit(main())
