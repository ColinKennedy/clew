"""End-to-end checks of the combined experiment without a model or QML."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from benchmarks.splitter.generalization.matching_trials import Combined


import csv
import json

import pytest

from clew import SearchIndex, load_library
from request_suite import (
    FIXTURES,
    REFUSALS,
    SUCCESSES,
    SUPPORTED,
    WITHDRAWALS,
    UnexpectedAI,
    assert_refusal,
    initial,
    modifiers,
)
from test_request_regressions import check_answer, resolve
from test_selective_matching import BENCHMARKS, REPLAY, Recorded, SplitRecorder

# Recorded responses from the local model. Any additional splitter or judge
# call raises. All other requests run with both plugins forbidden.
REPLIES = {
    "prior-original-Fresh2 unsupported 18: Flag this version for review": (
        ["Flag this version for review"],
        1,
    ),
    "prior-original-B12a": (["split ORBIT_sh0040_anim", "create task"], None),
    "prior-challenge-Archive the active project": (["Archive my active project ORBIT"], 1),
    "prior-pairs-Task state requires stopping": (["put task ORBIT_sh0040_anim into blocked"], 0),
    "archive-ph0_010": (["show all the shots for this project"], 1),
    "archive-ph0_079": (["go to the animation task", "set it to in progress"], 0),
    "pairs-pair11-no": (["Finish the job"], 0),
    "rewrite-013": (["read shot list sh0040"], 0),
    "rewrite-030": (["set in progress ORBIT_sh0040_anim"], 0),
    "rewrite-090": (["read shot list shot description"], 1),
    "rewrite-127": (["read version notes description", "read frame range"], None),
    "rewrite-158": (["read version status the resolution of the selected version"], 0),
    "rewrite-160": (["read shot list"], 0),
    "rewrite-187": (["set in progress the shot status"], 1),
}


@pytest.fixture(scope="module")
def planners() -> Iterator[Callable[[UnexpectedAI | SplitRecorder | Recorded], Combined]]:
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(BENCHMARKS))
        # NOTE: benchmark code is loaded only by the tests that exercise it.
        from benchmarks.splitter.generalization.matching_trials import Combined

        library = load_library(FIXTURES / "scenarios")
        index = SearchIndex.build(library)

        def make(model: UnexpectedAI | SplitRecorder | Recorded) -> Combined:
            return Combined(
                library,
                index,
                itemizer=model,
                judge=model,
                resolve_phrase=resolve,
                text_slots=("body",),
            )

        yield make


@pytest.fixture(scope="module")
def local(planners: Callable[[UnexpectedAI | SplitRecorder | Recorded], Combined]) -> Combined:
    return planners(UnexpectedAI())


def test_keep_every_previously_local_plan_without_ai(local: Combined) -> None:
    """Keep previously local routes independent of AI plugins."""
    for case in SUCCESSES:
        check_answer(local, case)


def test_refusals_and_scope_changes_never_produce_a_partial_plan(
    planners: Callable[[UnexpectedAI | SplitRecorder | Recorded], Combined],
) -> None:
    """Block partial plans when scope changes or a clause is refused."""
    planner = planners(SplitRecorder())

    for case in REFUSALS:
        plan = planner.plan_request(case["request"], initial(case["screen"]))
        assert_refusal(plan, case["request"])

    for case in SUPPORTED:
        for text in modifiers(case["request"]):
            assert ["GAP"] == planner.plan_request(text, initial(case["screen"])).path, text


@pytest.mark.parametrize(
    "key,steps,review",
    [
        ("prior-original-B11a", ["pick-task", "start-task"], False),
        ("archive-ph0_040", ["write-note"], True),
        ("archive-ph0_045", ["submit-review"], False),
        ("archive-ph0_056", ["inspect-failed-review"], False),
        ("archive-ph0_074", ["read-version-notes", "write-note"], True),
        ("archive-ph0_078", ["check-review", "inspect-failed-review"], True),
        ("archive-ph0_080", ["pick-task", "send-task-for-review"], False),
    ],
)
# API-002: pytest passes the fixture.
def test_whole_requests_recovered_without_an_ai_call(  # colint: ignore[API-002]
    local: Combined, key: str, steps: list[str], review: bool
) -> None:
    """Recover complete requests without invoking an AI plugin."""
    case = REPLAY[key]
    plan = local.plan_request(case["request"], initial(case["screen"]))
    assert plan.request == case["request"]
    assert [step.step_id for step in plan.steps] == steps
    assert plan.requires_review is review


# API-002: pytest passes the fixture.
def test_abbreviated_playback_checks_the_actual_version(  # colint: ignore[API-002]
    local: Combined
) -> None:
    """Resolve abbreviated playback against the actual version."""
    state = initial("screen-35")
    plan = local.plan_request("play version latest", state)
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert ["review_version/open-latest", "play_version/play-preview"] == plan.path
    assert "ORBIT_sh0040_anim_v002" == state.selection["version"]
    assert "ORBIT_sh0040_anim_v003" == plan.steps[-1].guard["version"]


@pytest.mark.parametrize(
    "text",
    [
        "read frame range fRame rahge",
        "read frame range tje frame range",
        "read frame range of xhot",
        "read frame range frame range",
    ],
)
# API-002: pytest passes the fixture.
def test_ranked_look_returns_the_requested_answer(  # colint: ignore[API-002]
    local: Combined, text: str
) -> None:
    """Return the requested value when ranking an inspection step."""
    state = initial("screen-35")
    plan = local.plan_request(text, state)
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert ["inspect_shot/read-shot-frames"] == plan.path
    assert "range" == plan.steps[0].answer
    assert plan.steps[0].guard["shot"] == state.selection["shot"]


def _measured_cases(root: Path) -> dict[str, dict[str, str]]:
    """Add the reserved rewrites under ``root`` to the replay cases, keyed by case name."""
    cases = dict(REPLAY)

    for line in (root / "reserved.tsv").read_text(encoding="utf-8").splitlines():
        number, _, text = line.split("\t", 2)
        cases[f"rewrite-{int(number):03}"] = {"request": text, "screen": "screen-35"}

    return cases


# API-002: pytest passes the fixture.
def test_replay_every_measured_plan_and_target(  # colint: ignore[API-002]
    planners: Callable[[UnexpectedAI | SplitRecorder | Recorded], Combined], local: Combined
) -> None:
    """Reproduce each measured route and its exact UI targets."""
    root = BENCHMARKS / "splitter" / "generalization"
    cases = _measured_cases(root)

    assert len(cases) == 433 + 201

    with (root / "matching-audit.tsv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE):
            key = row["case"]
            case = cases.pop(key)
            expected = json.loads(row["combined_plan"])
            text = case["request"]
            calls = 0

            if key in REPLIES:
                intents, choice = REPLIES[key]
                model = Recorded(text, intents, choice)
                plan = planners(model).plan_request(text, initial(case["screen"]))
                calls = int(model.intents is None)
                calls += int(choice is not None and model.choice is None)
            else:
                plan = local.plan_request(text, initial(case["screen"]))

            if text in WITHDRAWALS:
                # The historical run recorded a gap. Withdrawal now has
                # no work at all. Keep every other field under comparison.
                assert expected["path"] == ["GAP"] and plan.cancelled
                expected["path"] = []

            actual = dict(
                path=plan.path,
                bindings=plan.bindings,
                review=plan.requires_review,
                calls=calls,
                targets=[
                    [str(s.step.action_target or s.step.explanation_target), s.answer, s.guard]
                    for s in plan.steps
                    if s.step
                ],
            )
            assert actual == expected, (key, text)

    assert not cases
