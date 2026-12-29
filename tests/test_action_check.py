"""Offline action checks for whole-scenario matches that contain extra work."""

from __future__ import annotations

from typing import TYPE_CHECKING, Unpack

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from benchmarks.splitter.generalization.selective import HybridPlanner, PlanningOptions


import csv
from pathlib import Path

import pytest

from clew import (
    Fact,
    ObservedState,
    PhraseResolution,
    Plan,
    PlannedStep,
    Planner,
    Scenario,
    SearchIndex,
    Step,
    StepKind,
    StepRole,
    Target,
    load_library,
)
from request_suite import FIXTURES, initial
from test_request_regressions import resolve
from test_selective_matching import FAIL, REPLAY, REVIEW, SHOTS, START, Recorded, SplitRecorder

BENCHMARKS = Path(__file__).resolve().parents[1] / "benchmarks"


@pytest.fixture(scope="module")
def check() -> Iterator[Callable[[Planner, str, ObservedState, Plan], Plan]]:
    """Import the benchmark's ``check_actions`` with its folder on the path."""
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(BENCHMARKS))
        # NOTE: benchmark code is loaded only by the tests that exercise it.
        from benchmarks.splitter.generalization.action_check import check_actions

        yield check_actions


@pytest.fixture(scope="module")
def checked(
    check: Callable[[Planner, str, ObservedState, Plan], Plan],
) -> Callable[[dict[str, str], Recorded | SplitRecorder], Plan]:
    """Build a runner that applies the action check to fallback plans."""
    # NOTE: benchmark code is loaded only by the tests that exercise it.
    from benchmarks.splitter.generalization.selective import HybridPlanner

    class Checked(HybridPlanner):
        def fallback(
            self, request: str, state: ObservedState, **kwargs: Unpack[PlanningOptions]
        ) -> Plan | None:
            plan = super().fallback(request, state, **kwargs)

            if plan and self.allows(request, plan):
                return check(self, request, state, plan)

            return plan

    lib = load_library(FIXTURES / "scenarios")
    index = SearchIndex.build(lib)

    def run(case: dict[str, str], reasoner: Recorded | SplitRecorder) -> Plan:
        planner = Checked(
            lib,
            index,
            itemizer=reasoner,
            judge=reasoner,
            resolve_phrase=resolve,
            text_slots=("body",),
        )

        return planner.plan_request(case["request"], initial(case["screen"]))

    return run


@pytest.mark.parametrize(
    "number, path, intents, choice",
    [
        (8, SHOTS[1:], None, None),
        (9, SHOTS[1:], None, None),
        (10, SHOTS[1:], ["show all the shots for this project"], 1),
        (33, ["play_version/play-preview"], None, None),
        (51, FAIL, None, None),
        (52, FAIL, None, None),
        (59, REVIEW[1:], None, None),
        (62, REVIEW[1:], None, None),
        (79, [START[0], START[-1]], ["go to the animation task", "set it to in progress"], 0),
    ],
)
def test_keep_the_nine_successes_without_reselecting(
    checked: Callable[[dict[str, str], Recorded | SplitRecorder], Plan],
    number: int,
    path: list[str],
    intents: list[str] | None,
    choice: int | None,
) -> None:
    """Preserve the nine known successes without repeating a selection."""
    case = REPLAY[f"archive-ph0_{number:03}"]
    model = Recorded(case["request"], intents, choice)
    plan = checked(case, model)
    assert plan.path == path and not plan.requires_review
    assert model.intents is None and model.choice is None


def test_decline_previous_unsupported_suggestions(
    checked: Callable[[dict[str, str], Recorded | SplitRecorder], Plan],
) -> None:
    """Keep previously rejected suggestions from becoming executable."""
    source = BENCHMARKS / "splitter" / "generalization" / "selective-audit.tsv"

    with source.open(encoding="utf-8", newline="") as stream:
        cases = [
            REPLAY[r["case"]]
            for r in csv.DictReader(stream, delimiter="\t")
            if r["hybrid_outcome"] == "suggested"
        ]

    assert 14 == len(cases)

    for case in cases:
        assert ["GAP"] == checked(case, SplitRecorder()).path, case["request"]


@pytest.mark.parametrize(
    "text, path",
    [
        ("read job result job monitor", ["check_job/check-review"]),
        ("set pending review", REVIEW[1:]),
        ("set pending review animation", REVIEW[1:]),
        ("set in progress task status", START[-1:]),
        ("set in progress", START[-1:]),
        ("set in progress teh task", START[-1:]),
        ("set in progress task statujs", START[-1:]),
        ("read frame range of sh0040", ["inspect_shot/read-shot-frames"]),
        ("read version notes THE", ["read_notes/read-version-notes"]),
        ("play version sh0040", ["GAP"]),
        ("play version loop", ["GAP"]),
        ("read version notes shot description", ["GAP"]),
        ("submit review job lighting", ["GAP"]),
    ],
)
def test_short_requests_preserve_scope_and_outcome(
    checked: Callable[[dict[str, str], Recorded | SplitRecorder], Plan], text: str, path: list[str]
) -> None:
    """Preserve the target and expected result when shortening a request."""
    plan = checked({"request": text, "screen": "screen-35"}, SplitRecorder())
    assert plan.path == path


def test_shortened_text_request_still_requires_a_validated_body(
    checked: Callable[[dict[str, str], Recorded | SplitRecorder], Plan],
) -> None:
    """Require validated text even when the user abbreviates a write command."""
    case = {"request": "add review note about the comp", "screen": "screen-35"}
    assert "the comp" == checked(case, SplitRecorder()).bindings["body"]
    case["request"] = "add review note Maybe add one"
    assert ["GAP"] == checked(case, SplitRecorder()).path


@pytest.fixture(scope="module")
def original(check: Callable[[Planner, str, ObservedState, Plan], Plan]) -> HybridPlanner:
    """Build the hybrid planner without the action check, for comparison."""
    # NOTE: benchmark code is loaded only by the tests that exercise it.
    from benchmarks.splitter.generalization.selective import HybridPlanner

    library = load_library(FIXTURES / "scenarios")

    return HybridPlanner(
        library,
        SearchIndex.build(library),
        itemizer=SplitRecorder(),
        judge=SplitRecorder(),
        resolve_phrase=resolve,
        text_slots=("body",),
    )


@pytest.mark.parametrize(
    "number, changed",
    [
        (51, "Fire off a review job that will fail tomorrow"),
        (51, "Fire off a review job that will not fail on purpose"),
        (51, "Fire off a review job that will fail later on purpose"),
        (52, "Start a fake failing review job tomorrow"),
        (52, "Start a failing review job again"),
        (52, "Do not start a fake failing review job"),
        (59, "Delete the task over for review"),
        (59, "Read the task over for review"),
        (59, "Hand the task over for review unless I cancel"),
        (33, "Play my version"),
    ],
)
def test_even_a_good_proposal_must_respect_the_original_wording(
    check: Callable[[Planner, str, ObservedState, Plan], Plan],
    original: HybridPlanner,
    number: int,
    changed: str,
) -> None:
    """Reject plausible actions that conflict with the original request."""
    case = REPLAY[f"archive-ph0_{number:03}"]
    state = initial(case["screen"])
    plan = original.plan_request(case["request"], state)
    assert not plan.gaps
    assert ["GAP"] == check(original, changed, state, plan).path


def test_rebuild_only_the_prerequisites_the_host_authorizes(
    check: Callable[[Planner, str, ObservedState, Plan], Plan],
) -> None:
    """Restrict prerequisite repairs to those the host permits."""
    selected = Fact.of("selected", folder="work")
    pick = Step(
        "pick",
        action="open a folder",
        action_target=Target("folders"),
        phrases=("open the work folder",),
        results_in=frozenset({selected}),
    )
    read = Step(
        "read",
        look="the folder details",
        explanation_target=Target("details"),
        phrases=("read the folder details",),
        requires=frozenset({selected}),
    )
    lib = {"files": Scenario("files", (pick, read))}
    planner = Planner(lib, SearchIndex.build(lib))
    text = "read folder details"
    steps = tuple(
        PlannedStep(StepKind.GUIDED, StepRole.MATCH, text, (0,), "files", step)
        for step in (pick, read)
    )
    broad = Plan((text,), steps, 1)
    # A ranked match is not enough to pick a missing record on its own.
    assert ["GAP"] == check(planner, text, ObservedState(), broad).path
    planner.resolve_phrase = lambda match, state: PhraseResolution(
        before=() if state.has(selected) else ("files/pick",)
    )
    needed = check(planner, text, ObservedState(), broad)
    assert ["files/pick", "files/read"] == needed.path
    assert needed.steps[0].role == StepRole.FILL
    current = ObservedState(selection={"folder": "work"}, facts=frozenset({selected}))
    assert ["files/read"] == check(planner, text, current, broad).path
