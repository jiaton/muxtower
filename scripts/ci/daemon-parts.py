#!/usr/bin/env python3
"""The daemon's tests in parts that run beside each other in CI, and the proof that together they were all of them
(the jobs `daemon` and `daemon-proof` of .github/workflows/ci.yml and release-candidate.yml).

    daemon-parts.py run I/N --record FILE       run part I of N, and write down which tests ran
    daemon-parts.py prove N --records DIR       compare what the N parts wrote with a fresh collection of every test
    daemon-parts.py --self-test                 check the check (in `make check`)

A test file is in the part its path's hash names: no list to keep, so a new file is in a part by itself, and moves no
other. `run` and `prove` need the daemon's own environment (`cd daemon && poetry run python ../scripts/ci/…`), on the
same Python. `make check` by hand runs the tests whole, without this."""

import argparse
import hashlib
import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

DAEMON = Path(__file__).resolve().parents[2] / "daemon"
PATTERNS = ("test_*.py", "*_test.py")  # pytest's own; a file it collects and these miss is missing in the proof
SHOWN = 20


def test_files(daemon: Path) -> list[str]:
    found = {f.relative_to(daemon).as_posix() for p in PATTERNS for f in (daemon / "tests").rglob(p)}
    return sorted(found)


def part_of(file: str, parts: int) -> int:
    return int(hashlib.sha256(file.encode()).hexdigest(), 16) % parts + 1


def files_of(daemon: Path, part: int, parts: int) -> list[str]:
    return [f for f in test_files(daemon) if part_of(f, parts) == part]


def python() -> str:
    return f"{sys.version_info.major}.{sys.version_info.minor}"


class Ran:
    """A pytest plugin: each test that was gone through to its end (passed, failed or skipped)."""

    def __init__(self) -> None:
        self.ids: list[str] = []

    def pytest_runtest_logfinish(self, nodeid: str) -> None:
        self.ids.append(nodeid)


class Collected:
    """A pytest plugin: each test a collection found."""

    def __init__(self) -> None:
        self.ids: list[str] = []

    def pytest_collection_finish(self, session: Any) -> None:
        self.ids = [item.nodeid for item in session.items]


def run(part: int, parts: int, record: Path) -> int:
    import pytest

    files = files_of(DAEMON, part, parts)
    if not files:  # pytest given no file would run them all
        print(f"daemon-parts: part {part} of {parts} has no test file", file=sys.stderr)
        return 1
    record = record.resolve()
    record.unlink(missing_ok=True)
    os.chdir(DAEMON)
    print(f"daemon-parts: part {part} of {parts} on Python {python()}: {len(files)} files", flush=True)
    ran = Ran()
    code = int(pytest.main(["-q", *files], plugins=[ran]))
    # Only here: a part that is cut off leaves no record, and is missing in the proof.
    written = {"part": part, "parts": parts, "python": python(), "exit": code, "ids": ran.ids}
    record.write_text(json.dumps(written), encoding="utf-8")
    print(f"daemon-parts: {len(ran.ids)} tests ran", flush=True)
    return code


def problems(whole: list[str], records: list[dict[str, Any]], parts: int, version: str) -> list[str]:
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


def prove(parts: int, records: Path) -> int:
    import pytest

    read = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(records.resolve().rglob("*.json"))]
    os.chdir(DAEMON)
    collected = Collected()
    code = int(pytest.main(["--collect-only", "-qq"], plugins=[collected]))  # every test, as `pytest` alone finds them
    found = problems(collected.ids, read, parts, python())
    if code != 0:
        found.insert(0, f"the fresh collection ended with exit code {code}")
    for r in sorted(read, key=lambda r: r["part"]):
        print(f"daemon-parts: part {r['part']} of {r['parts']}: {len(r['ids'])} tests ran")
    print(f"daemon-parts: the fresh collection on Python {python()}: {len(collected.ids)} tests")
    if found:
        print("daemon-parts: the parts are NOT the whole:", *found, sep="\n  ", file=sys.stderr)
        return 1
    print("daemon-parts: each test ran in exactly one part")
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
        return {"part": part, "parts": 3, "python": "3.12", "exit": 0, "ids": ids, **changed}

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
    proves = commands.add_parser("prove")
    proves.add_argument("parts", type=int)
    proves.add_argument("--records", type=Path, required=True)
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if args.command == "run":
        part, _, parts = args.part.partition("/")
        if not (part.isdigit() and parts.isdigit() and 1 <= int(part) <= int(parts)):
            parser.error(f"not a part: {args.part!r} (I/N, such as 1/3)")
        return run(int(part), int(parts), args.record)
    if args.command == "prove":
        return prove(args.parts, args.records)
    parser.error("run, prove or --self-test")


if __name__ == "__main__":
    sys.exit(main())
