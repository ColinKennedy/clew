"""Tests of report construction and rendering without invoking a planner or agent."""

from __future__ import annotations

from typing import TYPE_CHECKING

from checks import present, record

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from numpy import float32
    from numpy.typing import NDArray


from unittest.mock import patch

import pytest

from clew.config import RankingConfig
from clew.evaluation import (
    Case,
    Guidance,
    RankerWeightPoint,
    Result,
    factor_effects,
    ranker_weight_effects,
    write_json,
)
from clew.index import Embedder, SearchIndex
from clew.model import Fact, ObservedState, Scenario, Step, Target
from clew.plotting import _ranker_lines, plot
from clew.replay import ReplayReport, StepOutcome, StepStatus
from clew.testing import ScenarioTest
from clew.tracking import TrackingConfig


def _replayed() -> tuple[ScenarioTest, ReplayReport]:
    before = ObservedState()
    selected = Fact.of("selected", item="A")
    after = ObservedState(facts=frozenset({selected}))
    pick = Step("pick", action="Pick A", action_target=Target("items"), results_in=after.facts)
    read = Step("read", look="Read A", explanation_target=Target("detail"))
    scenario = Scenario("Inspect <item>", (pick, read))
    test = ScenarioTest("items", scenario, 1)
    report = ReplayReport(
        scenario,
        {"item": "A"},
        (
            StepOutcome(pick, StepStatus.OK, before=before, after=after),
            StepOutcome(read, StepStatus.OK, before=after, after=after),
        ),
    )

    return test, report


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_bound_replay_keeps_observations_and_hides_cues() -> None:
    """Retain observations while hiding guidance in a bound replay."""
    test, report = _replayed()
    scenario = report.scenario
    before, after = report.outcomes[0].before, report.outcomes[0].after
    case = Case.from_replay(test, report, holdout=True)
    assert case.name == "items-example-1" and case.holdout
    assert (before, after) == case.observations
    assert case.request == "Inspect A" and case.intents == ("Pick A", "Read A")
    assert ("items/pick", "items/read") == case.expected
    assert present(case.end).facts == present(after).facts
    assert [] == case.guidance(Guidance.INTENT)
    assert (
        "detail" == record(case.guidance(Guidance.EXPLANATION)[1])["steps"][1]["explanation_target"]
    )
    assert "action_target" not in record(case.guidance(Guidance.EXPLANATION)[1])["steps"][0]

    with pytest.raises(ValueError, match="incomplete"):
        Case.from_replay(test, ReplayReport(scenario, {}, (), ("pick", "read")))


@pytest.mark.parametrize("mode", list(Guidance), ids=str)
def test_replay_guidance_contains_only_what_its_mode_allows(mode: Guidance) -> None:
    """Limit each replay to the hints allowed by its guidance level."""
    test, report = _replayed()
    case = Case.from_replay(test, report)
    assert case.end is not None
    hints = case.guidance(mode)

    if mode is Guidance.INTENT:
        assert [] == hints

        return

    assert {"outcome": case.end.descriptions()} == hints[0]

    if mode is Guidance.OUTCOME:
        assert 1 == len(hints)

        return

    steps = record(hints[1])["steps"]
    assert [step["action"] for step in steps] == [step.action for step in case.steps]
    assert all(("action_target" in s) == (mode in (Guidance.ACTION, Guidance.BOTH)) for s in steps)
    assert all(
        ("explanation_target" in s) == (mode in (Guidance.EXPLANATION, Guidance.BOTH))
        for s in steps
    )


def test_factor_report_uses_baseline_and_marks_missing_signals() -> None:
    """Compare factors with the baseline and identify missing signals."""
    trace: list[Result] = [
        dict(
            case="example",
            holdout=False,
            repeat=0,
            level=0,
            actual=[],
            expected=[],
            distance=0,
            cache=[dict(expected="", candidates=[dict(norm={"ui": 1.0})])],
            gap_scores=[],
        )
    ]
    fake = [{"tune": 0.5, "holdout": 0.75}]

    with patch("clew.evaluation._sweep_group", return_value=fake) as scores:
        points = factor_effects(trace, RankingConfig(), ["ui", "meaning"], 0.5)

    assert 5 == scores.call_count  # baseline and four UI points including the base weight
    assert all(p["tune_delta"] == p["holdout_delta"] == 0 for p in points[:-1])
    assert not points[-1]["available"] and points[-1]["tune_delta"] is None


def test_plot_from_invented_values(tmp_path: Path) -> None:
    """Exercise plotting with synthetic data independent of live evaluations."""
    pytest.importorskip("matplotlib")
    rows = [
        dict(
            model="example",
            factor=factor,
            weight=x,
            baseline=0.5,
            available=True,
            tune_delta=(x - 0.5) * slope,
            holdout_delta=None,
        )
        for factor, slope in (("ui", 20), ("keyword", -10))
        for x in (0, 0.5, 1)
    ]
    write_json(tmp_path / "points.json", rows)
    plot(tmp_path / "points.json", tmp_path / "lines.png")
    assert (tmp_path / "lines.png").read_bytes().startswith(b"\x89PNG")


def _sweep_with_uncovered_case() -> list[RankerWeightPoint]:
    """Sweep ranker weights over one covered request and one no scenario covers."""
    action = "Open the shot list"
    library = {"shot": Scenario("Open shot browser", (Step(id="open", action=action),))}
    cases = [
        Case("covered", action, (action,), ("shot/open",)),
        Case("uncovered", "", ("Calibrate a karaoke microphone",), ("GAP",)),
    ]
    base = RankingConfig(min_keyword=0)

    return ranker_weight_effects(cases, library, SearchIndex.build(library), base, step=0.5)


def _assert_plots_each_case(points: list[RankerWeightPoint], directory: Path) -> None:
    """Check that saved points plot every case and reject an unknown one."""
    source = directory / "ranker.json"
    write_json(source, points)

    for case in (None, "covered"):
        output = directory / f"{case}.png"
        plot(source, output, case=case)
        assert output.read_bytes().startswith(b"\x89PNG")

    with pytest.raises(ValueError, match="unknown ranker case"):
        plot(source, directory / "missing.png", case="missing")


# wanna-split: ignore[WS201]  # keep the sweep and plot checks in view.
def test_ranker_weight_sweep_replans_and_counts_unfilled_gaps(tmp_path: Path) -> None:
    """Replan for each weight combination and count unresolved gaps."""
    points = _sweep_with_uncovered_case()
    assert {"keyword", "ui", "followed"} == {point["factor"] for point in points}
    assert all(point["weights"]["judge"] == 0 for point in points)
    assert all(point["cases"][1]["remaining_gaps"] == 1 for point in points)
    assert all(point["cases"][1]["guidance_gaps"] == 1 for point in points)
    assert all(point["cases"][1]["route_score"] == 1 for point in points)

    for baseline in (point for point in points if point["baseline"]):
        assert ["shot/open"] == baseline["cases"][0]["actual"]
        assert 1 == baseline["remaining_gaps"]

    pytest.importorskip("matplotlib")
    # NOTE: needs the optional `ci` extra, so only the code that uses it imports it.
    from matplotlib.figure import Figure

    figure = Figure()
    _ranker_lines(figure, points, "covered")
    (axis,) = figure.axes
    ideal_x, ideal_y = axis.transData.transform((0, 1))
    worse_x, worse_y = axis.transData.transform((1, 0))
    assert ideal_x > worse_x and ideal_y > worse_y
    assert "Better ↗ · 100% route match, 0 gaps" == axis.get_title(loc="right")

    _assert_plots_each_case(points, tmp_path)


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_ranker_counts_wait_stops_and_required_input_without_changing_grades() -> None:
    """Count waits and required input independently of route grades."""
    action = "Review completed jobs"
    needs = frozenset({Fact.of("finished", job="a"), Fact.of("ready", job="b")})
    step = Step("review", requires=needs, action=action, user_input=True)
    library = {"jobs": Scenario(action, (step,))}
    index = SearchIndex.build(library)
    case = Case("jobs", action, (action,), ("jobs/review",))
    base = RankingConfig(min_keyword=0, requirement_gap_penalty=0)

    def baseline(tracking: TrackingConfig | None) -> RankerWeightPoint:
        rows = ranker_weight_effects([case], library, index, base, step=1, tracking=tracking)

        return next(row for row in rows if row["baseline"])

    mixed = baseline(None)
    only_wait = baseline(TrackingConfig(async_facts=("finished", "ready")))
    assert mixed["guidance_gaps"] == 1 and only_wait["guidance_gaps"] == 0
    assert mixed["async_waits"] == only_wait["async_waits"] == 1
    assert mixed["remaining_gaps"] == only_wait["remaining_gaps"] == 1
    assert mixed["user_inputs"] == only_wait["user_inputs"] == 1
    assert mixed["mean_route_score"] == only_wait["mean_route_score"]


def _make_local_model(calls: list[tuple[str, ...]]) -> Embedder:
    """Build an in-memory embedder that appends each batch of queries to `calls`."""
    # NOTE: `numpy` is slow to load; only this code path needs it.
    import numpy as np

    class LocalModel(Embedder):
        def __init__(self) -> None:
            super().__init__(model_name="local")

        @property
        def available(self) -> bool:
            return True

        def embed_documents(self, docs: Sequence[str]) -> NDArray[float32]:
            return np.ones((len(docs), 1), dtype=np.float32)

        def embed_queries(self, queries: Sequence[str]) -> NDArray[float32]:
            calls.append(tuple(queries))

            return self.embed_documents(queries)

    return LocalModel()


@pytest.mark.parametrize("meaning", [False, True])
def test_parallel_ranker_preserves_order_and_keeps_model_in_parent(meaning: bool) -> None:
    """Keep parallel results ordered and model calls in the parent process."""
    action = "Inspect the shot"
    step = Step("inspect", action=action, requires=frozenset({Fact.of("ready")}))
    library = {"shot": Scenario("Inspect shot", (step,))}
    calls: list[tuple[str, ...]] = []
    model = _make_local_model(calls) if meaning else None
    index = SearchIndex.build(library, embedder=model)
    cases = [Case(name, action, (action,), ("shot/inspect",)) for name in ("b", "a")]
    config = RankingConfig(min_keyword=0, requirement_gap_penalty=0)
    tracking = TrackingConfig(async_facts=("ready",))
    serial = ranker_weight_effects(cases, library, index, config, step=1, tracking=tracking)
    parallel = ranker_weight_effects(
        cases, library, index, config, step=1, jobs=2, tracking=tracking
    )
    assert parallel == serial
    assert any(row["async_waits"] == 2 for row in parallel)
    assert index.embedder is model

    if model:
        assert [(action,), (action,)] == calls

    with pytest.raises(ValueError, match="jobs"):
        ranker_weight_effects(cases, library, index, jobs=0)
