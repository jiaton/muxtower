#!/usr/bin/env python3
"""A screen is read by what its lines are (`[layout]`, `last_item`, `status_bar`), never by how many there are: the same
words must read the same at any width, height, draft or status bar (ARCHITECTURE rule: detection by position is refused).

Finds, in the runtime files: a setting that counts lines (`*_lines`, `*_rows`), or one left at a default that counts; a
pattern that takes up to so many lines or characters across lines (`(?:[^\\n]*\\n){0,5}`, `(?s).{0,400}`), or passes two or
more lines whatever they say (`[^\\n]*\\n[^\\n]*\\n`). In the daemon: a slice of the last lines of a screen (`lines[-n:]`). In
`runtimes/`, also those patterns, a setting that would let a runtime file count, every read of one, and a number of two
or more on a line's place: in a slice, an index, a `range` or a comparison, `lines[-3]`, `islice`, `deque(maxlen=)`.
Each fails unless screen-positions-allowed.txt lists it, as often as it is there, with why: those from before the rule,
each to go with its dialog, and what is no distance. An entry that no longer matches fails too.

It reads forms, it does not follow values. Not seen: a number kept in a name first (`n = 6; lines[box : box + n]`,
`far = i - box; far < 6`), a loop that counts its own steps, a setting read by `getattr`, a pattern put together from
parts or given its flags apart from it (`re.compile(".{0,400}", re.S)`), and, outside `runtimes/`, all but the slice.
`--self-test` checks the check."""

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
COUNTS = re.compile(r"(?:^|_)(?:lines|rows)$")
# What a screen's lines are called in the daemon.
LINES = re.compile(
    r"(?:^|_)(?:lines?|rows?|screen|shown|seen|dialog|above|below|under|where|captured?|pane)(?:$|_)"
)
# What a line's own number is called there.
PLACE = re.compile(r"^(?:i|j|n|at|index|row|line|first|last|top|start|end|box)$")
NEWLINE = 10
# A count a runtime file leaves at its default still counts: (table, the key that puts it to use, the count).
DEFAULTS = (
    ("", "prompt", "prompt_last_lines"), ("", "panel_rule", "panel_lines"), ("menu", "cursor", "search_last_lines"),
    ("context", "detail", "last_lines"), ("context", "tool", "tool_lines"), ("submit", "box", "last_lines"),
    ("send_queued", "shown", "last_lines"),
)  # fmt: skip
# Lines that are no agent's screen, or one shown and not judged: nothing about a session's state is told from them.
# Each held to how often it does so today: one more there is looked at.
NO_SCREEN = {
    ("infra/tmux.py", "TmuxCli.started"): (1, "what a failed tmux command said"),
    ("mcp/service.py", "McpTools.read_session"): (
        1,
        "how much of a screen an agent is shown",
    ),
    ("sessions/claude_files.py", "_continued_in"): (1, "the end of a transcript file"),
}
WHOLE = re.compile(
    r"^rules(?::[^.]*)?\.(?:pattern|scope_repository)$"
)  # the engine matches these with DOTALL
REPEATS = (sre.MAX_REPEAT, sre.MIN_REPEAT, sre.POSSESSIVE_REPEAT)
KINDS = {sre.CATEGORY_SPACE: True, sre.CATEGORY_NOT_SPACE: False, sre.CATEGORY_DIGIT: False,
         sre.CATEGORY_NOT_DIGIT: True, sre.CATEGORY_WORD: False, sre.CATEGORY_NOT_WORD: True}  # fmt: skip


def _takes_newline(item: object, dotall: bool) -> bool:
    """Whether one character of a pattern (a literal, `.`, a class) can be a newline."""
    if not isinstance(item, tuple):
        return False
    kind, value = item
    if kind is sre.LITERAL:
        return bool(value == NEWLINE)
    if kind is sre.NOT_LITERAL:
        return bool(value != NEWLINE)
    if kind is sre.ANY:
        return dotall
    if kind is not sre.IN:
        return False
    held = any(
        (k is sre.LITERAL and v == NEWLINE)
        or (k is sre.RANGE and v[0] <= NEWLINE <= v[1])
        or (k is sre.CATEGORY and KINDS.get(v, False))
        for k, v in value
    )
    return held != (value[0][0] is sre.NEGATE)


def _inner(
    item: tuple[object, object], dotall: bool
) -> Iterator[tuple[list[tuple[object, object]], bool]]:
    """The sequences inside an item of a pattern, each with whether `.` takes a newline there."""
    kind, value = item
    if kind in REPEATS:
        yield list(value[2]), dotall  # type: ignore[index]
    elif kind is sre.SUBPATTERN:
        _group, add, without, inner = value  # type: ignore[misc]
        yield list(inner), (dotall or bool(add & re.S)) and not without & re.S
    elif kind is sre.BRANCH:
        yield from ((list(each), dotall) for each in value[1])  # type: ignore[index]
    elif kind in (sre.ASSERT, sre.ASSERT_NOT):
        yield list(value[1]), dotall  # type: ignore[index]
    elif kind is sre.ATOMIC_GROUP:
        yield list(value), dotall  # type: ignore[call-overload]
    elif kind is sre.GROUPREF_EXISTS:
        yield from ((list(each), dotall) for each in value[1:] if each)  # type: ignore[index]


def _holds_newline(items: list[tuple[object, object]], dotall: bool) -> bool:
    return any(
        _takes_newline(item, dotall)
        or (
            item[0] not in (sre.ASSERT, sre.ASSERT_NOT)
            and any(_holds_newline(*each) for each in _inner(item, dotall))
        )
        for item in items
    )


def _parsed(pattern: str, dotall: bool) -> tuple[list[tuple[object, object]], bool]:
    try:
        parsed = sre_parse.parse(pattern)
    except (re.error, OverflowError, RecursionError):
        return [], False
    return list(parsed), dotall or bool(parsed.state.flags & re.S)


def bounded_runs(pattern: str, dotall: bool = False) -> int:
    """How many times it takes up to so many lines, or characters across lines. An optional line (`?`) is no count."""

    def runs(items: list[tuple[object, object]], dotall: bool) -> int:
        found = 0
        for item in items:
            if item[0] in REPEATS:
                _least, most, inner = item[1]  # type: ignore[misc]
                found += (
                    most is not sre.MAXREPEAT
                    and most > 1
                    and _holds_newline(list(inner), dotall)
                )
            found += sum(runs(*each) for each in _inner(item, dotall))
        return found

    return runs(*_parsed(pattern, dotall))


def _flat(
    items: list[tuple[object, object]], dotall: bool
) -> Iterator[tuple[tuple[object, object], bool]]:
    """The items with their groups opened, and what is optional taken as there."""
    for item in items:
        optional = item[0] in REPEATS and item[1][1] == 1  # type: ignore[index]
        if optional or item[0] in (sre.SUBPATTERN, sre.ATOMIC_GROUP):
            for inner, how in _inner(item, dotall):
                yield from _flat(inner, how)
        else:
            yield item, dotall


def _part(item: tuple[object, object], dotall: bool) -> str:
    """What an item is to a line: the `rest` of one whatever it says, its `end`, only `space`, or something it says."""
    if item == (sre.LITERAL, NEWLINE):
        return "end"
    if item[0] is sre.AT:
        return "end" if item[1] in (sre.AT_END, sre.AT_END_STRING) else "says"
    if item[0] in REPEATS and item[1][0] and list(item[1][2]) == [(sre.LITERAL, NEWLINE)]:  # type: ignore[index]
        return "end"
    if (
        item[0] not in REPEATS
        or item[1][1] == 1
        or len(item[1][2]) != 1
    ):  # type: ignore[index]
        return "says"
    one = item[1][2][0]  # type: ignore[index]
    if one[0] is sre.ANY:
        return "says" if dotall else "rest"
    if one == (sre.NOT_LITERAL, NEWLINE):
        return "rest"
    if one[0] is sre.IN and one[1][0][0] is sre.NEGATE:
        others = set(one[1][1:])
        return (
            "rest"
            if (sre.LITERAL, NEWLINE)
            in others
            <= {(sre.LITERAL, NEWLINE), (sre.LITERAL, 13)}
            else "says"
        )
    blanks = (
        (sre.LITERAL, 32),
        (sre.LITERAL, 9),
        (sre.CATEGORY, sre.CATEGORY_SPACE),
    )
    said = one[1] if one[0] is sre.IN else [one]
    return "space" if all(each in blanks for each in said) else "says"


def skips(pattern: str, dotall: bool = False) -> int:
    """How many times it passes two or more whole lines, whatever they say: a fixed number of lines."""

    def passed(items: list[tuple[object, object]], dotall: bool) -> int:
        found, run, rest = 0, 0, False
        for item, how in _flat(items, dotall):
            part = _part(item, how)
            if part == "end" and rest:
                run, rest = run + 1, False
                found += run == 2
            elif part == "rest":
                rest = True
            elif part != "space":
                run, rest = 0, False
            found += sum(passed(*each) for each in _inner(item, how))
            if item[0] in REPEATS and item[1][0] >= 2 and item[1][1] is sre.MAXREPEAT:  # type: ignore[index]
                parts = [_part(*each) for each in _flat(list(item[1][2]), how)]  # type: ignore[index]
                found += "rest" in parts and "end" in parts and "says" not in parts
        return found

    return passed(*_parsed(pattern, dotall))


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
            dotall = bool(WHOLE.match(where))
            for _ in range(bounded_runs(value, dotall)):
                yield where, "run"
            for _ in range(skips(value, dotall)):
                yield where, "skip"

    data = tomllib.loads(source)
    yield from walk(data, "")
    for table, used, count in DEFAULTS:
        settings = data.get(table, {}) if table else data
        if count == "prompt_last_lines" and data.get("layout"):
            continue  # not read then: the layout says where the box is
        if settings.get(used) and count not in settings:
            yield f"{table}.{count}" if table else count, "default"


def _words(node: ast.expr) -> str:
    """The name of what is sliced: `lines`, `self.lines`, `text.splitlines()`, `lines[:box]`, `[l for l in lines]`."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Call):
        return (
            "lines"
            if isinstance(node.func, ast.Attribute) and node.func.attr == "splitlines"
            else _words(node.func)
        )
    if isinstance(node, ast.Subscript):
        return _words(node.value)
    if isinstance(node, (ast.ListComp, ast.GeneratorExp)):
        return _words(node.generators[0].iter)
    return ""


def _counts(node: ast.AST) -> bool:
    """A setting that says how far to look, read; `choice_lines` says how a choice is drawn."""
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.ctx, ast.Load)
        and bool(COUNTS.search(node.attr))
        and node.attr != "choice_lines"
    )


def _number(node: ast.AST | None) -> int:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_number(node.operand)
    is_number = isinstance(node, ast.Constant) and type(node.value) is int
    return node.value if is_number else 0  # type: ignore[union-attr, return-value]


def _steps(node: ast.AST | None) -> int:
    """How many times a number of two or more is added to or taken from something in it."""
    return sum(
        isinstance(each, ast.BinOp)
        and isinstance(each.op, (ast.Add, ast.Sub))
        and max(abs(_number(each.left)), abs(_number(each.right))) >= 2
        for each in (ast.walk(node) if node is not None else ())
    )


def _numbers(node: ast.AST) -> int:
    """How many places on the screen this one expression gives by number (its parts are asked for themselves)."""
    if isinstance(node, ast.Subscript):
        if not isinstance(node.slice, ast.Slice):
            of_lines = bool(LINES.search(_words(node.value)))
            return _steps(node.slice) + (
                _number(node.slice) < -1 or (of_lines and _number(node.slice) >= 2)
            )
        ends = (node.slice.lower, node.slice.upper)
        of_lines = bool(LINES.search(_words(node.value)))
        return sum(_steps(end) + (of_lines and _number(end) >= 2) for end in ends)
    if isinstance(node, ast.Compare) and any(
        isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for op in node.ops
    ):
        sides = [node.left, *node.comparators]
        apart = any(
            (isinstance(side, ast.BinOp) and isinstance(side.op, ast.Sub))
            or (isinstance(side, ast.Name) and PLACE.search(side.id))
            or (isinstance(side, ast.Call) and _words(side) == "abs")
            for side in sides
        )
        return sum(map(_steps, sides)) + (
            apart and any(abs(_number(side)) >= 2 for side in sides)
        )
    if isinstance(node, ast.Call):
        name = (
            node.func.attr
            if isinstance(node.func, ast.Attribute)
            else getattr(node.func, "id", "")
        )
        if name == "range":
            return sum(map(_steps, node.args)) + any(
                abs(_number(arg)) >= 2 for arg in node.args
            )
        if name in ("min", "max"):
            return sum(map(_steps, node.args))
        if name == "islice":
            return int(any(abs(_number(arg)) >= 2 for arg in node.args[1:])) + sum(
                map(_steps, node.args[1:])
            )
        if name == "deque":
            most = [
                *node.args[1:],
                *(k.value for k in node.keywords if k.arg == "maxlen"),
            ]
            return int(any(_number(arg) >= 2 for arg in most))
    return 0


def in_code(source: str, runtimes: bool = False) -> Iterator[tuple[str, str]]:
    """(function, form) of each. `runtimes`: the code that reads screens, held to every form."""

    # Settings read in a slice already told; and what is called, a method (`self.dialog_lines(…)`), is none.
    tree = ast.parse(source)
    sliced = {id(each.func) for each in ast.walk(tree) if isinstance(each, ast.Call)}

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
                    sliced.update(id(each) for each in ast.walk(lower) if _counts(each))
            if runtimes:
                if _counts(child) and id(child) not in sliced:
                    yield where, "distance"
                for _ in range(_numbers(child)):
                    yield where, "number"
                if isinstance(child, ast.AnnAssign) and isinstance(
                    child.target, ast.Name
                ):
                    if (
                        COUNTS.search(child.target.id)
                        and scope
                        and re.search(r"\bint\b", ast.unparse(child.annotation))
                    ):
                        yield f"{where}.{child.target.id}", "count"
                if isinstance(child, ast.Constant) and isinstance(child.value, str):
                    for _ in range(bounded_runs(child.value)):
                        yield where, "run"
                    for _ in range(skips(child.value)):
                        yield where, "skip"
            yield from visit(child, inner)

    return visit(tree, [])


def found_in(root: Path) -> Counter[tuple[str, str, str]]:
    found: Counter[tuple[str, str, str]] = Counter()
    for path in sorted(root.rglob("*")):
        if path.suffix not in (".py", ".toml") or "vendor" in path.parts:
            continue
        source, rel = (
            path.read_text(encoding="utf-8"),
            path.relative_to(root).as_posix(),
        )
        runtimes = rel.startswith("runtimes/")
        if path.suffix == ".toml":
            each = in_runtime_file(source) if "/defaults/" in rel else iter(())
        else:
            each = in_code(source, runtimes)
        found.update((rel, where, form) for where, form in each)
    return found


def self_test() -> None:
    clean = "prompt = '^>'\nprompt_last_lines = 4\n[[rules]]\nname = \"a\"\npattern = '(?m)^x[^\\n]*(?:\\n[ \\t][^\\n]*)*\\n─{8,}\\Z'\n"
    assert list(in_runtime_file(clean)) == [("prompt_last_lines", "count")]
    assert list(in_runtime_file(clean.replace("prompt_last_lines = 4\n", ""))) == [
        ("prompt_last_lines", "default")
    ]
    placed = clean.replace("prompt_last_lines = 4\n", "") + "[layout]\nbottom = '>'\n"
    assert list(in_runtime_file(placed)) == []
    clean = clean.replace("prompt = '^>'\nprompt_last_lines = 4\n", "")
    assert list(in_runtime_file(clean)) == []
    for fine in (
        "[^\\n(]{1,80}x",
        ".{0,400}x",
        "(?:x[^\\n]*\\n)?y",
        "[^\\n]*\\n(?!x)[^\\n]*\\n",
        "(?:[^\\n]*\\n)*x",
    ):
        assert list(in_runtime_file(clean + f"resets = '{fine}'\n")) == [], fine
    # Each form, added to a file that has none, is found.
    for line, new in (
        ("last_lines = 3", ("rules:a.last_lines", "count")),
        ("detail = ['\\A(?:[^\\n]*\\n){0,4}(x)']", ("rules:a.detail", "run")),
        ("resets = 'x(?:\\n[^\\n]*){2}\\Z'", ("rules:a.resets", "run")),
        ("resets = 'x(?:\\n(?!>)[^\\n]*){0,5}?\\Z'", ("rules:a.resets", "run")),
        ("detail = ['\\A[^\\n]*\\n[^\\n]*\\n(x)']", ("rules:a.detail", "skip")),
        ("resets = '\\n[^\\n]*\\n[^\\n]*\\Z'", ("rules:a.resets", "skip")),
        ("resets = '([^\\n]*)\\n([^\\n]*)\\n'", ("rules:a.resets", "skip")),
        ("resets = '(?:x|y(?:[^\\n]*\\n[^\\n]*\\n))'", ("rules:a.resets", "skip")),
        ("resets = '[^\\r\\n]*\\n[^\\r\\n]*\\n'", ("rules:a.resets", "skip")),
        ("resets = '[^\\n]*\\n\\s*[^\\n]*\\n'", ("rules:a.resets", "skip")),
        ("resets = '[^\\n]*\\n[ \\t]*[^\\n]*\\n'", ("rules:a.resets", "skip")),
        ("resets = '.*\\n+.*\\n+'", ("rules:a.resets", "skip")),
        ("resets = '[^\\n]{0,200}\\n[^\\n]{0,200}\\n'", ("rules:a.resets", "skip")),
        ("resets = '(?:[^\\n]*\\n){2,}x'", ("rules:a.resets", "skip")),
        ("resets = '(?:[^\\n]*\\n)?(?:[^\\n]*\\n)?x'", ("rules:a.resets", "skip")),
        ("resets = '(?s).{0,400}x'", ("rules:a.resets", "run")),
        ("resets = '(?s:.{0,400})x'", ("rules:a.resets", "run")),
        ("resets = '[\\s\\S]{0,300}x'", ("rules:a.resets", "run")),
        ("scope_repository = '.{0,400}x'", ("rules:a.scope_repository", "run")),
        ("rows = 3", ("rules:a.rows", "count")),
        ("[submit]\nbox = 'x'", ("submit.last_lines", "default")),
    ):
        assert list(in_runtime_file(clean + line + "\n")) == [new], line
    assert list(in_runtime_file("prompt_last_lines = 4\n" + clean)) == [
        ("prompt_last_lines", "count")
    ]
    assert list(in_runtime_file(clean + "[submit]\nlast_lines = 9\n")) == [
        ("submit.last_lines", "count")
    ]
    code = """class R:
    tail_lines: int = 4
    def read(self, lines, n, name):
        self.dialog_lines(name), name[2:], lines[:-1], lines[1:], lines[-1], lines[i + 1], range(box - 1, box), len(name) > 5
        return X
"""
    assert list(in_code(code)) == []
    assert list(in_code(code, True)) == [("R.tail_lines", "count")]
    for slice_ in ("lines[-n:]", "lines[-5:]", "self.dialog_lines[-n:]", "s.splitlines()[-n:]", "lines[:n][-3:]",
                   "[l for l in lines if l][-n:]", "seen[-rule.many :]", "screen.rstrip().splitlines()[-8:-1]"):  # fmt: skip
        assert list(in_code(code.replace("X", slice_))) == [("R.read", "slice")], slice_
    for form, found in (
        ("box + self.config.panel_lines", "distance"), ("max(len(lines) - s.last_lines, 0)", "distance"),
        ("len(x) > c.bottom_lines", "distance"), ("near(lines, c.bottom_rows)", "distance"),
        ("(n := self.config.panel_lines)", "distance"), ("lines[: c.tool_lines]", "distance"),
        ("lines[box : box + 6]", "number"), ("lines[top - 3 : top]", "number"), ("raw[len(raw) - 5 :]", "number"),
        ("lines[-3]", "number"), ("raw[-3]", "number"), ("lines[i + 2]", "number"), ("lines[:5]", "number"),
        ("range(box - 25, box)", "number"), ("i - box < 6", "number"), ("len(lines) - i <= 4", "number"),
        ("i < box + 6", "number"), ("range(6)", "number"), ("abs(i - box) < 6", "number"), ("i < 6", "number"),
        ("min(box + 6, len(lines))", "number"), ("islice(lines, 5)", "number"), ("deque(lines, maxlen=5)", "number"),
        ('r"(?:\\n[^\\n]*){0,5}"', "run"), ('r"\\n[^\\n]*\\n[^\\n]*\\Z"', "skip"),
    ):  # fmt: skip
        assert list(in_code(code.replace("X", form), True))[1:] == [
            ("R.read", found)
        ], form
    for declared in (
        "tail_lines: int | None",
        "tail_rows: int",
        "tail_lines: Annotated[int, Field(ge=1)]",
    ):
        name = declared.split(":")[0]
        assert list(in_code(code.replace("tail_lines: int", declared), True)) == [
            (f"R.{name}", "count")
        ], declared
    assert set(_defaults()) == {
        (table, count) for table, _used, count in DEFAULTS
    }, "DEFAULTS, against the settings"


def _defaults() -> Iterator[tuple[str, str]]:
    """(table, setting) of every count the engine gives a default, from `RuntimeConfig` on; a rule's own aside: it
    counts only when set."""
    classes: dict[str, ast.ClassDef] = {}
    for name in ("spec.py", "interaction.py", "layout.py"):
        tree = ast.parse((DAEMON / "runtimes" / name).read_text(encoding="utf-8"))
        classes.update(
            {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
        )

    def fields(owner: str) -> Iterator[tuple[str, ast.AnnAssign]]:
        for node in classes[owner].body:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                yield node.target.id, node

    def counts(owner: str, table: str) -> Iterator[tuple[str, str]]:
        for name, node in fields(owner):
            if COUNTS.search(name) and node.value is not None:
                yield table, name

    yield from counts("RuntimeConfig", "")
    for table, node in fields("RuntimeConfig"):
        for owner in re.findall(r"\w+", ast.unparse(node.annotation)):
            if owner in classes and owner != "RuleConfig":
                yield from counts(owner, table)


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
    held = True
    for (path, where), (times, _why) in NO_SCREEN.items():
        there = [key for key in found if key[:2] == (path, where)]
        if sum(found[key] for key in there) == times:
            for key in there:
                del found[key]
        else:
            held = False
            print(f"daemon/src/muxtower/{path}: {where}: found {sum(found[key] for key in there)} times, not {times} "
                  "(NO_SCREEN, scripts/check-screen-positions.py)")  # fmt: skip
    says = {
        "count": "counts lines",
        "run": "a pattern over a bounded run of lines",
        "slice": "the last lines, by number",
        "skip": "a pattern that passes a number of lines whatever they say",
        "default": "counts lines by a default it does not set",
        "distance": "a setting that counts lines is read",
        "number": "so many lines from a place on the screen, or a line by its number",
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
    return int(not held or dict(found) != allowed)


if __name__ == "__main__":
    sys.exit(main())
