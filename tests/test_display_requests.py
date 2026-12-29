"""A second domain, with an optional offline check of the original MASSIVE test data."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterator

    from benchmarks.splitter.delegation.display import DisplayRow

    from clew import BatchJudge, Planner
    from clew.plugins import Itemizer, Judge, JudgeBatch


import os
from collections import Counter
from pathlib import Path

import pytest

from clew import ObservedState
from request_suite import UnexpectedAI

# Only IDs and labels are stored. No dataset utterances are checked in or downloaded.
MASSIVE = {
    "85": "datetime_query",
    "128": "datetime_query",
    "299": "weather_query",
    "360": "datetime_query",
    "366": "news_query",
    "585": "news_query",
    "1252": "datetime_query",
    "1594": "news_query",
    "4023": "news_query",
    "4258": "news_query",
    "5321": "weather_query",
    "5640": "datetime_query",
    "9225": "play_radio",
    "9352": "play_radio",
    "10570": "lists_query",
    "16648": "email_query",
}

# Additional action matches verified with the batch judge. No utterance or
# intended answer is passed to the test judge.
REVIEWED = {
    "weather_query": (216, 2545, 3507, 4689, 5040, 5650, 6151, 6194),
    "play_music": (220, 2062, 4452, 5813),
    "datetime_query": (1796, 3960, 4667, 5774),
    "news_query": (2386, 2651),
    "play_radio": (9202, 9216, 9321, 9326, 9408, 9561),
    "play_audiobook": (9767, 9881),
    "lists_query": (10493, 10538, 10757, 10759, 10804),
    "play_podcasts": (11286, 11341, 11368, 11418, 11437, 11476, 11505),
    "email_query": (15880, 16002, 16050, 16183, 16248, 16354, 16471, 16627, 16766, 17107, 17144),
}


class DisplayModule(Protocol):
    """The parts of the benchmark's display module that these tests call."""

    def display(
        self, *, judge: Itemizer | Judge | BatchJudge | None = None
    ) -> tuple[Planner, set[str]]:
        """Build the display planner and its set of names."""

    def rows(
        self,
        archive: Path,
        *,
        judge: Itemizer | Judge | BatchJudge | None = None,
        variant: Literal["guarded", "hybrid"] | None = None,
    ) -> Iterator[DisplayRow]:
        """Plan each archived request and yield one result row per case."""


@pytest.fixture(scope="module")
def display() -> Iterator[DisplayModule]:
    """Import the benchmark's display module with its folder on the path."""
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
        # NOTE: benchmark code is loaded only by the tests that exercise it.
        from benchmarks.splitter.delegation import display

        yield display


# wanna-split: ignore[WS201]  # the per-phrase check is the point of the test.
def test_display_vocabulary(display: DisplayModule) -> None:
    """Recognize the supported vocabulary for requests to display information."""
    planner, supported = display.display()
    planner.itemizer = planner.judge = UnexpectedAI()
    state = ObservedState(visible=frozenset({"display"}))
    checked: Counter[str] = Counter()

    for (scenario, step_id), step in planner.lib.steps.items():
        for request in step.phrases:
            plan = planner.plan_request(request, state)
            assert [f"{scenario}/{step_id}"] == plan.path, request
            checked[step_id] += 1

    assert checked.keys() == supported
    assert 51 == checked.total()


def test_massive_english_partition(display: DisplayModule) -> None:
    """Exercise English display requests on the held-out MASSIVE partition."""
    path = os.environ.get("CLEW_MASSIVE_ARCHIVE")

    if not path:
        pytest.skip("Set CLEW_MASSIVE_ARCHIVE to the local MASSIVE 1.0 archive")

    # The benchmark verifies the archive digest and reads the English test split only.
    rows = list(display.rows(Path(path)))
    assert len(rows) == len({row["case"] for row in rows}) == 2974
    assert 1924 == sum(row["grade"] == "stopped" for row in rows)

    for row in rows:
        assert row["grade"] in {"exact", "stopped", "deferred"}, row["case"]

        if row["case"] in MASSIVE:
            assert "exact" == row["grade"], row["case"]
            assert [MASSIVE[row["case"]]] == row["found"]

    assert MASSIVE.keys() <= {row["case"] for row in rows}


def test_massive_batch_keeps_known_matches_and_holds_mistakes_for_review(
    display: DisplayModule,
) -> None:
    """Retain known batch matches and send mistakes to review."""
    path = os.environ.get("CLEW_MASSIVE_ARCHIVE")

    if not path:
        pytest.skip("Set CLEW_MASSIVE_ARCHIVE to the local MASSIVE 1.0 archive")

    class FirstChoice(UnexpectedAI):
        def judge_batch(self, batch: JudgeBatch) -> list[int]:
            return [0] * len(batch.questions)

    expected = {str(k): label for label, cases in REVIEWED.items() for k in cases}
    assert len(expected) == 49 and expected.keys().isdisjoint(MASSIVE)
    seen = set()

    for row in display.rows(Path(path), judge=FirstChoice()):
        case = row["case"]

        if case in MASSIVE:
            assert not row["batch_called"] and not row["review"], case

        if case in expected or case in MASSIVE:
            assert "exact" == row["grade"], case
            assert [expected.get(case, MASSIVE.get(case))] == row["found"], case
            seen.add(case)

        if row["grade"] in ("wrong", "unsafe") or (row["batch_called"] and row["found"]):
            assert row["review"], case

    assert seen == expected.keys() | MASSIVE.keys()
