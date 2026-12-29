"""Keep the automatic results and the model budget independently checkable offline."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, cast

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from clew.model import Step
    from clew.plugins import JudgeBatch


import csv
from importlib import import_module
from pathlib import Path

import pytest

from clew import Planner, SearchIndex, load_library
from request_suite import FIXTURES, REQUESTS, SUCCESSES, UnexpectedAI, assert_refusal, initial
from test_request_regressions import check_answer, resolve

BENCHMARKS = Path(__file__).resolve().parents[1] / "benchmarks"
REPLAY = {r["case"]: r for r in REQUESTS if r["suite"] == "replay"}

SHOTS = ["browse_project/choose-project", "browse_project/inspect-shot-list"]
FAIL = ["inspect_failed_job/simulate-review-failure"]
REVIEW = ["submit_task/choose-animation-task", "submit_task/send-task-for-review"]
START = [REVIEW[0], "update_task/pick-task", "update_task/start-task"]


class PlannerFactory(Protocol):
    """Factory that builds a named benchmark planner around ``reasoner``."""

    def __call__(self, name: str, reasoner: UnexpectedAI | Recorded | SplitRecorder) -> Planner:
        """Build the planner called ``name``."""


class Recorded(UnexpectedAI):
    """Return only the recorded model replies. A second call is a failure."""

    def __init__(
        self, request: str, intents: list[str] | None = None, choice: int | None = None
    ) -> None:
        """Expect one split and one judgement for ``request``."""
        self.request = request
        self.intents = intents
        self.choice = choice

    def itemize(self, request: str) -> list[str]:
        """Return the scripted intents, only once."""
        assert request == self.request and self.intents is not None
        intents, self.intents = self.intents, None

        return intents

    def judge(self, intent: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
        """Return the scripted choice, only once."""
        assert self.choice is not None and self.choice < len(candidates)
        choice, self.choice = self.choice, None

        return [choice]


class SplitRecorder:
    """Reasoner that records what it is asked to split and judge."""

    def __init__(self) -> None:
        """Start with no recorded calls."""
        self.requests: list[str] = []
        self.batches: list[JudgeBatch] = []

    def itemize(self, request: str) -> list[str]:
        """Record the request and keep it as one intent."""
        self.requests.append(request)

        return [request]

    def judge(self, intent: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
        """Express no preference."""
        return []

    def judge_batch(self, batch: JudgeBatch) -> list[int]:
        """Record the batch and pick the first candidate for each question."""
        self.batches.append(batch)

        return [0] * len(batch.questions)


@pytest.fixture(scope="module")
def planners() -> Iterator[PlannerFactory]:
    """Build a factory for the benchmark's selective planners."""
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(BENCHMARKS))
        selective = import_module("splitter.generalization.selective")

        library = load_library(FIXTURES / "scenarios")
        index = SearchIndex.build(library)

        def make(name: str, reasoner: UnexpectedAI | Recorded | SplitRecorder) -> Planner:
            planner_class = cast(type[Planner], getattr(selective, name))

            return planner_class(
                library,
                index,
                itemizer=reasoner,
                judge=reasoner,
                resolve_phrase=resolve,
                text_slots=("body",),
            )

        yield make


def test_local_successes_need_no_split_or_judgment(planners: PlannerFactory) -> None:
    """Resolve local successes without invoking an itemizer or judge."""
    planner = planners("HybridPlanner", UnexpectedAI())

    for case in SUCCESSES:
        check_answer(planner, case)


@pytest.mark.parametrize(
    "number, path, intents, choice",
    [
        (8, SHOTS, None, None),
        (9, SHOTS[1:], None, None),
        (10, SHOTS, ["show all the shots for this project"], 1),
        (33, ["play_version/play-preview"], None, None),
        (51, FAIL, None, None),
        (52, FAIL, None, None),
        (54, ["GAP"], None, None),
        (56, ["GAP"], None, None),
        (59, REVIEW, None, None),
        (62, REVIEW[1:], None, None),
        (79, START, ["go to the animation task", "set it to in progress"], 0),
    ],
)
def test_nine_classic_wins_and_two_failure_inspections(
    planners: PlannerFactory,
    number: int,
    path: list[str],
    intents: list[str] | None,
    choice: int | None,
) -> None:
    """Preserve classic matches and inspect failures in the comparison set."""
    case = REPLAY[f"archive-ph0_{number:03}"]
    model = Recorded(case["request"], intents, choice)
    planner = planners("HybridPlanner", model)
    plan = planner.plan_request(case["request"], initial(case["screen"]))
    assert plan.path == path and not plan.requires_review
    assert plan.request == case["request"]
    assert model.intents is None and model.choice is None


@pytest.mark.parametrize("request_text", ["play version the preview", "play version IT"])
def test_unusual_word_order_keeps_playback(planners: PlannerFactory, request_text: str) -> None:
    """Recognize playback even when the request uses unusual word order."""
    state = initial("screen-35")
    plan = planners("HybridPlanner", UnexpectedAI()).plan_request(request_text, state)
    assert ["play_version/play-preview"] == plan.path


@pytest.mark.parametrize("shot", ["sh0010", "sh0100", "sh0050"])
def test_do_not_read_another_shots_frames(planners: PlannerFactory, shot: str) -> None:
    """Avoid taking frame ranges from a different shot."""
    state = initial("screen-35")
    plan = planners("HybridPlanner", UnexpectedAI()).plan_request(
        f"read frame range of {shot}", state
    )
    assert ["GAP"] == plan.path


def test_filter_preserves_every_successful_fallback(planners: PlannerFactory) -> None:
    """Retain working fallback routes after filtering candidates."""
    source = BENCHMARKS / "splitter" / "generalization" / "batch-audit.tsv"
    model = SplitRecorder()
    planner = planners("CautiousPlanner", model)
    seen = set()

    with source.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            case = REPLAY[row["case"]]
            seen.add(row["case"])
            model.requests.clear()
            plan = planner.plan_request(case["request"], initial(case["screen"]))

            if model.requests:
                assert row["classic_splits"] == "1" and model.requests == [case["request"]]
            elif row["classic_splits"] == "1":
                assert row["classic_outcome"] not in ("exact", "satisfied"), row["case"]
                assert ["GAP"] == plan.path

    assert seen == REPLAY.keys()


def test_hybrid_respects_classic_refusals_and_never_returns_partial_plans(
    planners: PlannerFactory,
) -> None:
    """Respect classic refusals and reject incomplete hybrid plans."""
    model = SplitRecorder()
    planner = planners("DelegatedPlanner", model)
    source = BENCHMARKS / "splitter" / "generalization" / "batch-audit.tsv"

    with source.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            case = REPLAY[row["case"]]
            count = len(model.requests)
            plan = planner.plan_request(case["request"], initial(case["screen"]))

            if row["classic_splits"] == "0":
                assert count == len(model.requests)

                if row["classic_outcome"] in ("deferred", "stopped"):
                    assert_refusal(plan, case["request"])

            assert not plan.gaps or plan.path == ["GAP"], row["case"]

    assert len(model.requests) <= 7
    assert not model.batches


@pytest.mark.parametrize("article", ["a", "any"])
def test_only_offer_an_approximate_second_step_for_review(
    planners: PlannerFactory, article: str
) -> None:
    """Require review when only an approximate second action matches."""
    model = SplitRecorder()
    planner = planners("DelegatedPlanner", model)
    state = initial(REPLAY["archive-ph0_008"]["screen"])

    for verb in ("delete", "get"):
        text = f"Open {article} shot and {verb} its latest version"
        plan = planner.plan_request(text, state)

        if verb == "delete":
            assert plan.path == ["GAP"] and not model.batches
        else:
            assert ["open_shot/pick-shot", "review_version/open-latest"] == plan.path
            assert plan.requires_review and len(model.batches) == 1

    assert not model.requests
