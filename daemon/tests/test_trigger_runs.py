"""A run's first line, as the app tells it in the conversation: `trigger_runs.json`, which the app's tests read too."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from muxtower.triggers.messages import first_line, run_message
from muxtower.triggers.plan_store import PlanRow
from muxtower.triggers.plans import Ends, Every, RunBy, Tell

CASES: dict[str, Any] = json.loads(Path(__file__).with_name("trigger_runs.json").read_text())
PLANNED = datetime(2027, 1, 4, 13, 10, tzinfo=UTC)  # 14:10 in the plan's zone


@pytest.mark.parametrize("case", CASES["runs"], ids=lambda c: c["line"])
def test_a_runs_first_line_is_the_one_the_app_knows(case: dict[str, Any]) -> None:
    whose = "agent" if "Your own timer" in case["line"] else "owner"
    plan = PlanRow(
        Every(seconds=600), "Europe/Berlin", Ends(), Tell.ALWAYS, whose, PLANNED, PLANNED + timedelta(minutes=10)
    )
    text = run_message(
        "check-ci", "Look at the CI", plan, case["number"], RunBy(case["by"]), PLANNED, PLANNED, last=False, tools=True
    )
    assert text.splitlines()[0] == f"[trigger check-ci] {case['line']}"
    assert text.startswith(first_line("check-ci", case["number"]))


def test_both_ways_a_run_comes_are_there() -> None:
    """An event's is not written yet: its line comes with its first run."""
    assert {case["by"] for case in CASES["runs"]} == {str(by) for by in RunBy if by is not RunBy.EVENT}
