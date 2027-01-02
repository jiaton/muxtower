#!/usr/bin/env python3
"""The daemon's tests in parts that run beside each other in CI, and the proof that together they were all of them
(the jobs `daemon` and `daemon-proof` of .github/workflows/ci.yml and release-candidate.yml).

    daemon-parts.py run I/N --record FILE       run part I of N, and write down which tests ran
    daemon-parts.py prove N --records DIR       compare what the N parts wrote with a fresh collection of every test
    daemon-parts.py newest --into PYTHON        bring the libraries of that environment to the newest allowed
    daemon-parts.py --self-test                 check the check (in `make check`)

A test file is in the part its path's hash names: no list to keep, so a new file is in a part by itself, and moves no
other. `run` and `prove` need the daemon's own environment (`cd daemon && poetry run python ../scripts/ci/…`), on the
same Python. `make check` by hand runs the tests whole, without this.

The release candidate runs them with two sets of libraries: `locked`, poetry.lock's, and `newest`, what an install of
muxtower gets on that day. `newest` makes the second out of the first: pip itself resolves pyproject.toml's
dependencies, and all they need, to the newest allowed; the test tools stay as locked. It runs on a Python that has pip,
outside the environment. `prove --libraries newest --against DIR` holds the newest set to the locked one's records too,
so that green never means "not run": the same tests by name, none skipped there alone, and the two lists of packages
side by side with how many differ."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

DAEMON = Path(__file__).resolve().parents[2] / "daemon"
PATTERNS = ("test_*.py", "*_test.py")  # pytest's own; a file it collects and these miss is missing in the proof
SHOWN = 20
LOCKED, NEWEST = "locked", "newest"


def test_files(daemon: Path) -> list[str]:
    found = {f.relative_to(daemon).as_posix() for p in PATTERNS for f in (daemon / "tests").rglob(p)}
    return sorted(found)


def part_of(file: str, parts: int) -> int:
    return int(hashlib.sha256(file.encode()).hexdigest(), 16) % parts + 1


def files_of(daemon: Path, part: int, parts: int) -> list[str]:
    return [f for f in test_files(daemon) if part_of(f, parts) == part]


def python() -> str:
    return f"{sys.version_info.major}.{sys.version_info.minor}"


def plain(name: str) -> str:
    """A package's name as an index compares it."""
    return re.sub(r"[-_.]+", "-", name).lower()


def packages() -> dict[str, str]:
    """What is installed beside this Python, muxtower itself left out."""
    from importlib.metadata import distributions

    found = {plain(d.metadata["Name"]): d.version for d in distributions()}
    found.pop("muxtower", None)
    return dict(sorted(found.items()))


def side_by_side(one: dict[str, str], two: dict[str, str], names: tuple[str, str]) -> list[str]:
    """Both lists whole, a line a package, those that differ marked; and how many do."""
    every = sorted(one.keys() | two.keys())
    rows = [("package", *names), *((n, one.get(n, "-"), two.get(n, "-")) for n in every)]
    wide = [max(len(r[i]) for r in rows) for i in (0, 1)]
    lines = [
        f"{'*' if i and r[1] != r[2] else ' '} {r[0]:{wide[0]}}  {r[1]:{wide[1]}}  {r[2]}" for i, r in enumerate(rows)
    ]
    differ = sum(one.get(n) != two.get(n) for n in every)
    return [*lines, f"{differ} of {len(every)} packages differ between {names[0]} and {names[1]}"]


class Ran:
    """A pytest plugin: each test that was gone through to its end (passed, failed or skipped), and the skipped."""

    def __init__(self) -> None:
        self.ids: list[str] = []
        self.skipped: list[str] = []

    def pytest_runtest_logreport(self, report: Any) -> None:
        if report.skipped and not hasattr(report, "wasxfail"):
            self.skipped.append(report.nodeid)

    def pytest_runtest_logfinish(self, nodeid: str) -> None:
        self.ids.append(nodeid)


class Collected:
    """A pytest plugin: each test a collection found."""

    def __init__(self) -> None:
        self.ids: list[str] = []

    def pytest_collection_finish(self, session: Any) -> None:
        self.ids = [item.nodeid for item in session.items]


def run(part: int, parts: int, record: Path, libraries: str = LOCKED) -> int:
    import pytest

    files = files_of(DAEMON, part, parts)
    if not files:  # pytest given no file would run them all
        print(f"daemon-parts: part {part} of {parts} has no test file", file=sys.stderr)
        return 1
    record = record.resolve()
    record.unlink(missing_ok=True)
    os.chdir(DAEMON)
    print(f"daemon-parts: part {part} of {parts} on Python {python()}, {libraries} libraries: {len(files)} files")
    installed = packages()
    print("daemon-parts: " + " ".join(f"{n}=={v}" for n, v in installed.items()), flush=True)
    ran = Ran()
    code = int(pytest.main(["-q", *files], plugins=[ran]))
    # Only here: a part that is cut off leaves no record, and is missing in the proof.
    written = {"part": part, "parts": parts, "python": python(), "exit": code, "ids": ran.ids, "skipped": ran.skipped}
    written |= {"libraries": libraries, "packages": installed}
    record.write_text(json.dumps(written), encoding="utf-8")
    print(f"daemon-parts: {len(ran.ids)} tests ran", flush=True)
    return code


def problems(
    whole: list[str], records: list[dict[str, Any]], parts: int, version: str, libraries: str = LOCKED
) -> list[str]:
    """What keeps the parts from being the whole: none when each test ran in exactly one part, each part to its end."""
    found: list[str] = []
    if not whole:
        found.append("the fresh collection found no test")
    came = Counter(r["part"] for r in records)
    for part in range(1, parts + 1):
        if came[part] != 1:
            found.append(f"part {part} of {parts}: " + (f"{came[part]} records" if came[part] else "no record"))
    for r in records:
        name = f"part {r['part']} of {r['parts']}"
        if r["parts"] != parts or not 1 <= r["part"] <= parts:
            found.append(f"{name}: not one of the {parts} parts")
        if r["python"] != version:
            found.append(f"{name}: ran on Python {r['python']}, not {version}")
        if r["libraries"] != libraries:
            found.append(f"{name}: ran with the {r['libraries']} libraries, not the {libraries}")
        if r["packages"] != records[0]["packages"]:
            # a library released between two parts: the tests ran, but not all with one set
            first = f"part {records[0]['part']}"
            found.append(f"{name}: other packages than {first}'s (run all jobs again):")
            found += [
                "  " + line
                for line in side_by_side(records[0]["packages"], r["packages"], (first, f"part {r['part']}"))
            ]
        if r["exit"] != 0:
            found.append(f"{name}: its tests ended with exit code {r['exit']}")
    ran = Counter(i for r in records for i in r["ids"])
    expected = set(whole)
    for what, ids in (
        ("in no part", sorted(expected - set(ran))),
        ("run more than once", sorted(i for i, n in ran.items() if n > 1)),
        ("run, but not in the fresh collection", sorted(set(ran) - expected)),
    ):
        if ids:
            found.append(f"{len(ids)} tests {what}:")
            found += [f"  {i}" for i in ids[:SHOWN]]
            if len(ids) > SHOWN:
                found.append(f"  and {len(ids) - SHOWN} more")
    if ran.total() != len(whole):
        found.append(f"the parts ran {ran.total()} tests, the fresh collection has {len(whole)}")
    return found


def missed(locked: list[dict[str, Any]], newest: list[dict[str, Any]], parts: int) -> list[str]:
    """What the newest set did not run as the locked one did: none when both went through the same tests, by name, and
    the newest skipped none that the locked ran."""
    found: list[str] = []
    wrong = [r["part"] for r in locked if r["libraries"] != LOCKED]
    if sorted(r["part"] for r in locked) != list(range(1, parts + 1)) or wrong:
        found.append(f"the locked set to compare with is not whole: parts {sorted(r['part'] for r in locked)}")
    ids = [{i for r in of for i in r["ids"]} for of in (locked, newest)]
    skipped = [{i for r in of for i in r["skipped"]} for of in (locked, newest)]
    for what, which in (
        ("of the locked set did not run with the newest", sorted(ids[0] - ids[1])),
        ("ran with the newest libraries alone", sorted(ids[1] - ids[0])),
        ("skipped with the newest libraries alone", sorted((skipped[1] - skipped[0]) & ids[0])),
    ):
        if which:
            found += [f"{len(which)} tests {what}:", *(f"  {i}" for i in which[:SHOWN])]
            if len(which) > SHOWN:
                found.append(f"  and {len(which) - SHOWN} more")
    return found


def read_records(folder: Path) -> list[dict[str, Any]]:
    return [json.loads(f.read_text(encoding="utf-8")) for f in sorted(folder.resolve().rglob("*.json"))]


def prove(parts: int, records: Path, libraries: str = LOCKED, against: Path | None = None) -> int:
    import pytest

    read = read_records(records)
    locked = read_records(against) if against else []
    os.chdir(DAEMON)
    collected = Collected()
    code = int(pytest.main(["--collect-only", "-qq"], plugins=[collected]))  # every test, as `pytest` alone finds them
    found = problems(collected.ids, read, parts, python(), libraries)
    if against:
        found += missed(locked, read, parts)
    if code != 0:
        found.insert(0, f"the fresh collection ended with exit code {code}")
    for r in sorted(read, key=lambda r: r["part"]):
        print(f"daemon-parts: part {r['part']} of {r['parts']}: {len(r['ids'])} tests ran, {len(r['skipped'])} skipped")
    print(f"daemon-parts: the fresh collection on Python {python()}: {len(collected.ids)} tests")
    if locked and read:
        print(*side_by_side(locked[0]["packages"], read[0]["packages"], (LOCKED, libraries)), sep="\n")
        if locked[0]["packages"] == read[0]["packages"]:  # poetry.lock may be that new, or nothing was raised
            print("::warning::daemon-parts: the newest libraries are the locked ones: this set proved nothing new")
    sys.stdout.flush()  # the lists above first, in a log that holds both streams
    if found:
        print("daemon-parts: the parts are NOT the whole:", *found, sep="\n  ", file=sys.stderr)
        return 1
    print("daemon-parts: each test ran in exactly one part")
    if against:
        print("daemon-parts: the same tests as with the locked libraries, by name")
    return 0


def wanted(pyproject: dict[str, Any]) -> tuple[list[str], set[str]]:
    """What muxtower asks for, as its package says it, and the test tools that are none of it."""
    asked = list(pyproject["project"]["dependencies"])
    runtime = {plain(re.split(r"[^A-Za-z0-9._-]", a, maxsplit=1)[0]) for a in asked}
    tools = {plain(n) for n in pyproject["tool"]["poetry"]["group"]["dev"]["dependencies"]}
    return asked, tools - runtime


def newest(into: str) -> int:
    import tomllib

    asked, tools = wanted(tomllib.loads((DAEMON / "pyproject.toml").read_text(encoding="utf-8")))
    pip = [sys.executable, "-m", "pip", "--python", into, "--disable-pip-version-check"]

    def installed() -> dict[str, str]:
        ask = [*pip, "list", "--format", "json"]
        listed = subprocess.run(ask, check=True, capture_output=True, text=True).stdout  # noqa: S603
        return {plain(p["name"]): p["version"] for p in json.loads(listed)}

    # given an empty path, pip would raise its own Python and say nothing
    before = installed() if Path(into).is_file() else {}
    if not {"muxtower", *tools} <= before.keys():
        print(f"daemon-parts: not the daemon's environment: {into!r}", file=sys.stderr)
        return 1
    for step in (["install", "--upgrade", "--upgrade-strategy", "eager", *asked], ["check"]):
        code = subprocess.run([*pip, *step]).returncode  # noqa: S603
        if code:
            print(f"daemon-parts: `pip {step[0]}` ended with exit code {code}", file=sys.stderr)
            return 1
    after = installed()
    before.pop("muxtower"), after.pop("muxtower")
    print(*side_by_side(before, after, (LOCKED, NEWEST)), sep="\n", flush=True)
    moved = sorted(t for t in tools if before.get(t) != after.get(t))
    if moved:
        print(f"daemon-parts: test tools that did not stay as locked: {', '.join(moved)}", file=sys.stderr)
        return 1
    return 0


def self_test() -> int:
    with tempfile.TemporaryDirectory() as folder:
        daemon = Path(folder)
        deep = daemon / "tests" / "deep"
        deep.mkdir(parents=True)
        for n in range(40):
            ((deep if n % 4 == 0 else daemon / "tests") / f"test_{n}.py").touch()
        (daemon / "tests" / "fakes.py").touch()  # no test file

        def split() -> dict[str, list[int]]:
            placed: dict[str, list[int]] = {}
            for part in (1, 2, 3):
                for file in files_of(daemon, part, 3):
                    placed.setdefault(file, []).append(part)
            return placed

        before = split()
        assert len(before) == 40 and all(len(p) == 1 for p in before.values()), "each file in exactly one part"
        assert {p[0] for p in before.values()} == {1, 2, 3}, "no part is empty"
        new = [deep / "test_new.py", daemon / "tests" / "new_test.py"]
        for file in new:
            file.touch()
        after = split()
        added = {f.relative_to(daemon).as_posix() for f in new}
        assert set(after) - set(before) == added, "a new file is in a part by itself"
        assert all(len(after[f]) == 1 for f in added), "a new file is in one part only"
        assert all(after[f] == p for f, p in before.items()), "a new file moves no other"
        (daemon / "tests" / "test_1.py").unlink()
        gone = split()
        assert set(after) - set(gone) == {"tests/test_1.py"}, "a file taken away is in no part"
        assert all(after[f] == p for f, p in gone.items()), "a file taken away moves no other"

    whole = [f"tests/test_a.py::test_{n}" for n in range(9)]

    def record(part: int, ids: list[str], **changed: Any) -> dict[str, Any]:
        same = {"skipped": [], "libraries": LOCKED, "packages": {"httpx": "0.27.2"}}
        return {"part": part, "parts": 3, "python": "3.12", "exit": 0, "ids": ids, **same, **changed}

    one, two, three = record(1, whole[:3]), record(2, whole[3:6]), record(3, whole[6:])
    assert problems(whole, [three, one, two], 3, "3.12") == [], "the parts are the whole"

    def told(words: str, records: list[dict[str, Any]], of: list[str] = whole) -> None:
        found = "\n".join(problems(of, records, 3, "3.12"))
        assert words in found, f"{words!r} is not told, but: {found or 'nothing'}"

    told("part 2 of 3: no record", [one, three])
    told("part 1 of 3: no record", [])
    told("part 2 of 3: 2 records", [one, two, two, three])
    told("part 4 of 4: not one of the 3 parts", [one, two, three, record(4, [], parts=4)])
    told("part 3 of 3: its tests ended with exit code 2", [one, two, record(3, whole[6:], exit=2)])
    told("part 3 of 3: ran on Python 3.11, not 3.12", [one, two, record(3, whole[6:], python="3.11")])
    told(f"1 tests in no part:\n  {whole[8]}", [one, two, record(3, whole[6:8])])
    told(f"1 tests run more than once:\n  {whole[0]}", [one, two, record(3, [*whole[6:], whole[0]])])
    told(f"1 tests run more than once:\n  {whole[6]}", [one, two, record(3, [whole[6], *whole[6:]])])
    told(f"1 tests run, but not in the fresh collection:\n  {whole[0]}", [one, two, three], whole[1:])
    told("the parts ran 8 tests, the fresh collection has 9", [one, two, record(3, whole[6:8])])
    told("the fresh collection found no test", [record(n, []) for n in (1, 2, 3)], [])
    told("part 3 of 3: ran with the newest libraries, not the locked", [one, two, {**three, "libraries": NEWEST}])
    told("part 3 of 3: other packages than part 1's", [one, two, {**three, "packages": {"httpx": "0.28.0"}}])

    new = [{**r, "libraries": NEWEST, "packages": {"httpx": "0.28.0"}} for r in (one, two, three)]
    assert problems(whole, new, 3, "3.12", NEWEST) == [], "the newest set by itself"
    assert missed([one, two, three], new, 3) == [], "both sets ran the same tests"
    both = {"skipped": whole[6:7]}
    assert missed([one, two, {**three, **both}], [*new[:2], {**new[2], **both}], 3) == [], "skipped in both"
    for words, old, now in (
        (f"1 tests of the locked set did not run with the newest:\n  {whole[8]}", three, {**new[2], "ids": whole[6:8]}),
        (f"1 tests ran with the newest libraries alone:\n  {whole[8]}", record(3, whole[6:8]), new[2]),
        (f"1 tests skipped with the newest libraries alone:\n  {whole[6]}", three, {**new[2], **both}),
        ("the locked set to compare with is not whole: parts [1, 2, 3]", new[2], new[2]),
    ):
        found = "\n".join(missed([one, two, old], [*new[:2], now], 3))
        assert words in found, f"{words!r} is not told, but: {found or 'nothing'}"
    assert "not whole: parts [1, 2]" in missed([one, two], new, 3)[0], "a locked part is missing"
    assert len(missed([one, two, three], [], 3)) > 1, "a newest set that did not run"

    lines = side_by_side({"a": "1", "b": "1"}, {"a": "1", "b": "2", "c": "1"}, (LOCKED, NEWEST))
    assert [line.split() for line in lines[1:4]] == [["a", "1", "1"], ["*", "b", "1", "2"], ["*", "c", "-", "1"]]
    assert lines[4] == "2 of 3 packages differ between locked and newest"
    dev = {"group": {"dev": {"dependencies": {"pytest": "^8", "httpx": "^0.27"}}}}
    asked = ["httpx>=0.27", "uvicorn[standard]>=0.30,<0.55"]
    assert wanted({"project": {"dependencies": asked}, "tool": {"poetry": dev}}) == (asked, {"pytest"})
    print("daemon-parts.py: self-test passed")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="The daemon's tests in parts, and the proof that they were all of them"
    )
    parser.add_argument("--self-test", action="store_true")
    commands = parser.add_subparsers(dest="command")
    runs = commands.add_parser("run")
    runs.add_argument("part", help="I/N")
    runs.add_argument("--record", type=Path, required=True)
    runs.add_argument("--libraries", choices=(LOCKED, NEWEST), default=LOCKED, help="which are installed")
    proves = commands.add_parser("prove")
    proves.add_argument("parts", type=int)
    proves.add_argument("--records", type=Path, required=True)
    proves.add_argument("--libraries", choices=(LOCKED, NEWEST), default=LOCKED, help="which the parts ran with")
    proves.add_argument("--against", type=Path, help="the locked set's records, for the newest")
    raises = commands.add_parser("newest")
    raises.add_argument("--into", required=True, help="the environment's Python")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if args.command == "run":
        part, _, parts = args.part.partition("/")
        if not (part.isdigit() and parts.isdigit() and 1 <= int(part) <= int(parts)):
            parser.error(f"not a part: {args.part!r} (I/N, such as 1/3)")
        return run(int(part), int(parts), args.record, args.libraries)
    if args.command == "prove":
        if (args.libraries == NEWEST) != (args.against is not None):
            parser.error("--libraries newest and --against go together")
        return prove(args.parts, args.records, args.libraries, args.against)
    if args.command == "newest":
        return newest(args.into)
    parser.error("run, prove, newest or --self-test")


if __name__ == "__main__":
    sys.exit(main())
