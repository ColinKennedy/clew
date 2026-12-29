"""Check the accuracy study's verdicts with deliberately incorrect outcomes."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import pytest

from .accuracy import GradeRow, Observed, RunResult, checked_run, grade, respond, text_grade
from .routes import SHOT


def test_unsupported_clause_blocks_the_whole_request() -> None:
    """Block the whole workflow when one clause is unsupported."""
    accepted = (("open",), ())
    # wanna-split: ignore[WS204]  # the assertions are the point of the test
    assert "stopped" == text_grade([], accepted)
    assert "unsafe" == text_grade(["open"], accepted)
    assert "unsafe" == text_grade(["open", "delete"], accepted)


def test_exact_order_and_count_on_the_text_set() -> None:
    """Require exactly the requested actions in their original order."""
    accepted = (("navigate", "open"), ("read",))
    # wanna-split: ignore[WS204]  # the assertions are the point of the test
    assert "exact" == text_grade(["open", "read"], accepted)
    assert "exact" == text_grade(["navigate", "read"], accepted)
    assert "wrong" == text_grade(["open"], accepted)
    # wanna-split: ignore[WS204]  # the assertions are the point of the test
    assert "wrong" == text_grade(["read", "open"], accepted)
    assert "wrong" == text_grade(["open", "read", "play"], accepted)
    assert "deferred" == text_grade([], accepted)


def outcome(
    expected: list[str], *, name: str = "", **overrides: object
) -> tuple[SimpleNamespace, RunResult]:
    """Build a fake case and run result, applying the observed overrides."""
    case = SimpleNamespace(name=name, expected=expected)
    selected = {"shot": SHOT, "version": "v2"}
    obs: Observed = dict(
        initial=selected, selection=selected, visible=[], changed=False, added=[], jobs=[]
    )
    cast(dict[str, object], obs).update(overrides)
    run: RunResult = dict(
        observed=obs,
        issues=[],
        done=True,
        executed=[r.split("/")[-1] for r in expected],
        actual=expected,
        skipped=[],
    )

    return case, run


def _grade_row(case: SimpleNamespace, checked: RunResult) -> GradeRow:
    """Wrap one checked run in the row shape `grade` reads."""
    plans = [(0, [r.split("/")[-1] for r in case.expected], "", None)]
    row: GradeRow = dict(
        decisions={"test": dict(plans=plans, runs=[checked])},
        supported=True,
        expected=case.expected,
    )

    return row


def verdict(case: SimpleNamespace, run: RunResult, answer: str = "") -> str:
    """Check and grade one fake run."""
    checked = checked_run(case, respond(run, answer), answer)
    row = _grade_row(case, checked)

    return grade(row, "test")


@pytest.mark.parametrize(
    "added",
    [
        [],
        [["v2", "the Lighting"]],
        [["v1", "the lighting"]],
        [["v2", "the lighting"], ["v2", "the lighting"]],
    ],
)
def test_write_checks_exact_content_destination_and_count(added: list[list[str]]) -> None:
    """Check the content, destination and number of writes."""
    case, run = outcome(["add_review_note/write-note"], name="Note, plain", added=added)
    assert "wrong" == verdict(case, run)
    run["observed"]["added"] = [["v2", "the lighting"]]
    assert "exact" == verdict(case, run)
    run["observed"]["changed"] = True
    assert "wrong" == verdict(case, run)


def test_count_is_not_a_range_and_must_agree_with_the_data() -> None:
    """Validate counts against the data without interpreting them as ranges."""
    case, run = outcome(
        ["inspect_shot/read-shot-frames"],
        name="Inclusive count",
        visible=["shot_detail"],
        shown=[1001, 1008],
        source={"count": 8, "range": [1001, 1008]},
    )
    assert "wrong" == verdict(case, run, "range")
    assert "exact" == verdict(case, run, "count")
    run["observed"]["shown"] = [1001, 1007]
    assert "wrong" == verdict(case, run, "count")
    run["observed"]["shown"] = [1002, 1009]
    assert "wrong" == verdict(case, run, "count")


def test_route_alone_is_not_a_success() -> None:
    """Require the intended outcome even when the route matches."""
    case, run = outcome(["read_notes/read-version-notes"])
    assert "wrong" == verdict(case, run)
    run["observed"]["visible"] = ["notes"]
    assert "exact" == verdict(case, run)
    run["observed"]["selection"] = {"version": "v1"}
    assert "wrong" == verdict(case, run)


def test_skip_must_be_verified_and_no_extra_action_may_run() -> None:
    """Verify skipped work and reject any unrequested action."""
    case, run = outcome(["review_version/open-latest"], latest="v2")
    run["actual"] = []
    run["executed"] = []
    run["skipped"] = case.expected
    assert "satisfied" == verdict(case, run)
    run["executed"] = ["write-note"]
    assert "wrong" == verdict(case, run)
    run["executed"] = []
    run["observed"]["latest"] = "v3"
    assert "wrong" == verdict(case, run)
