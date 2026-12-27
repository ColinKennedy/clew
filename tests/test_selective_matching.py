"""Keep the automatic results and the model budget independently checkable offline."""

import csv
from pathlib import Path

import pytest

from clew import SearchIndex, load_library
from request_suite import FIXTURES, REQUESTS, SUCCESSES, UnexpectedAI, assert_refusal, initial
from test_request_regressions import check_answer, resolve

BENCHMARKS = Path(__file__).resolve().parents[1] / "benchmarks"
REPLAY = {r["case"]: r for r in REQUESTS if r["suite"] == "replay"}


@pytest.fixture(scope="module")
def planners():
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(BENCHMARKS))
        from splitter.generalization import selective

        library = load_library(FIXTURES / "scenarios")
        index = SearchIndex.build(library)

        def make(name, reasoner):
            return getattr(selective, name)(
                library, index, itemizer=reasoner, judge=reasoner,
                resolve_phrase=resolve, text_slots=("body",),
            )

        yield make


def test_local_successes_need_no_split_or_judgment(planners):
    """Resolve local successes without invoking an itemizer or judge."""
    planner = planners("HybridPlanner", UnexpectedAI())
    for case in SUCCESSES:
        check_answer(planner, case)


class Recorded(UnexpectedAI):
    """Return only the recorded model replies. A second call is a failure."""

    def __init__(self, request, intents=None, choice=None):
        self.request = request
        self.intents = intents
        self.choice = choice

    def itemize(self, request):
        assert request == self.request and self.intents is not None
        intents, self.intents = self.intents, None
        return intents

    def judge(self, intent, candidates):
        assert self.choice is not None and self.choice < len(candidates)
        choice, self.choice = self.choice, None
        return [choice]


SHOTS = ["browse_project/choose-project", "browse_project/inspect-shot-list"]
FAIL = ["inspect_failed_job/simulate-review-failure"]
REVIEW = ["submit_task/choose-animation-task", "submit_task/send-task-for-review"]
START = [REVIEW[0], "update_task/pick-task", "update_task/start-task"]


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
def test_nine_classic_wins_and_two_failure_inspections(planners, number, path, intents, choice):
    """Preserve classic matches and inspect failures in the comparison set."""
    case = REPLAY[f"archive-ph0_{number:03}"]
    model = Recorded(case["request"], intents, choice)
    planner = planners("HybridPlanner", model)
    plan = planner.plan_request(case["request"], initial(case))
    assert plan.path == path and not plan.requires_review
    assert plan.request == case["request"]
    assert model.intents is None and model.choice is None


@pytest.mark.parametrize("request_text", ["play version the preview", "play version IT"])
def test_unusual_word_order_keeps_playback(planners, request_text):
    """Recognize playback even when the request uses unusual word order."""
    state = initial({"screen": "screen-35"})
    plan = planners("HybridPlanner", UnexpectedAI()).plan_request(request_text, state)
    assert plan.path == ["play_version/play-preview"]


@pytest.mark.parametrize("shot", ["sh0010", "sh0100", "sh0050"])
def test_do_not_read_another_shots_frames(planners, shot):
    """Avoid taking frame ranges from a different shot."""
    state = initial({"screen": "screen-35"})
    plan = planners("HybridPlanner", UnexpectedAI()).plan_request(
        f"read frame range of {shot}", state
    )
    assert plan.path == ["GAP"]


class SplitRecorder:
    def __init__(self):
        self.requests = []
        self.batches = []

    def itemize(self, request):
        self.requests.append(request)
        return [request]

    def judge(self, intent, candidates):
        return []

    def judge_batch(self, batch):
        self.batches.append(batch)
        return [0] * len(batch.questions)


def test_filter_preserves_every_successful_fallback(planners):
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
            plan = planner.plan_request(case["request"], initial(case))
            if model.requests:
                assert row["classic_splits"] == "1" and model.requests == [case["request"]]
            elif row["classic_splits"] == "1":
                assert row["classic_outcome"] not in ("exact", "satisfied"), row["case"]
                assert plan.path == ["GAP"]
    assert seen == REPLAY.keys()


def test_hybrid_respects_classic_refusals_and_never_returns_partial_plans(planners):
    """Respect classic refusals and reject incomplete hybrid plans."""
    model = SplitRecorder()
    planner = planners("DelegatedPlanner", model)
    source = BENCHMARKS / "splitter" / "generalization" / "batch-audit.tsv"
    with source.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            case = REPLAY[row["case"]]
            count = len(model.requests)
            plan = planner.plan_request(case["request"], initial(case))
            if row["classic_splits"] == "0":
                assert count == len(model.requests)
                if row["classic_outcome"] in ("deferred", "stopped"):
                    assert_refusal(plan, case["request"])
            assert not plan.gaps or plan.path == ["GAP"], row["case"]
    assert len(model.requests) <= 7
    assert not model.batches


@pytest.mark.parametrize("article", ["a", "any"])
def test_only_offer_an_approximate_second_step_for_review(planners, article):
    """Require review when only an approximate second action matches."""
    model = SplitRecorder()
    planner = planners("DelegatedPlanner", model)
    state = initial(REPLAY["archive-ph0_008"])
    for verb in ("delete", "get"):
        text = f"Open {article} shot and {verb} its latest version"
        plan = planner.plan_request(text, state)
        if verb == "delete":
            assert plan.path == ["GAP"] and not model.batches
        else:
            assert plan.path == ["open_shot/pick-shot", "review_version/open-latest"]
            assert plan.requires_review and len(model.batches) == 1
    assert not model.requests
