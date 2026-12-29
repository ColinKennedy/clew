"""C9: host-tunable weights, opt-in plots and the model axis."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from clew.evaluation import Case
    from clew.run_scoring import RunState


import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from clew.cli import main
from clew.config import RankingConfig, weight_grid
from clew.evaluation import AgentRun, Guidance, Result, evaluate, label_name, load_cases, sweep
from clew.index import SearchIndex
from clew.loader import load_library
from clew.model import Fact, ObservedState, Target
from clew.planning import Planner
from clew.plotting import PlottingUnavailable, plot, try_plot
from clew.run_scoring import ExpectedEnd, RunRecord, grade_run, record_state

SCENARIOS = Path(__file__).parent / "fixtures" / "ranking" / "scenarios"
CASES = """Feature: Test ranking
  Scenario: Play the latest version
    Given visible shot_list shot_detail
    And fact selected(shot=sh0040)
    When request Play the latest version
    Then path quick_play/play-latest GAP
"""


@pytest.fixture
def planner() -> Planner:
    """Build a planner over the test scenarios."""
    library = load_library(SCENARIOS)

    return Planner(library, SearchIndex.build(library))


@pytest.fixture
def cases_file(tmp_path: Path) -> Path:
    """Write the request cases to a feature file."""
    path = tmp_path / "requests.feature"
    path.write_text(CASES, encoding="utf-8")

    return path


def _labelled_results(planner: Planner, cases_file: Path) -> list[Result]:
    cases = load_cases(cases_file)

    return [
        *evaluate(cases, planner, label={"agent": "fake", "model": "small"}),
        *evaluate(cases, planner, label={"agent": "fake", "model": "large"}),
    ]


def test_weight_grid_covers_the_simplex_and_keeps_the_total() -> None:
    """Cover the weight combinations without changing the overall total."""
    base = RankingConfig()
    grid = weight_grid(base, ["keyword", "meaning", "ui"], step=0.25)
    assert 15 == len(grid)  # compositions of 4 units over 3 factors
    assert 15 == len({tuple(sorted(c.weights.__dict__.items())) for c in grid})
    total = base.weights.keyword + base.weights.meaning + base.weights.ui

    for config in grid:
        w = config.weights
        assert w.keyword + w.meaning + w.ui == pytest.approx(total)
        assert (w.followed, w.judge) == (base.weights.followed, base.weights.judge)

    assert any(c.weights.keyword == pytest.approx(total) and c.weights.ui == 0 for c in grid)
    assert 35 == len(weight_grid(base, step=0.25))  # default: four fused factors
    assert 1 == len(weight_grid(base, ["ui"]))
    assert 3 == len(weight_grid(base, ["keyword", "ui"], step=0.5))


@pytest.mark.parametrize(
    ("factors", "step"), [(["bogus"], 0.25), ([], 0.25), (["ui", "ui"], 0.25), (["ui"], 0.3)]
)
def test_weight_grid_rejects_bad_input(factors: list[str], step: float) -> None:
    """Reject invalid grid settings before starting a sweep."""
    with pytest.raises(ValueError, match=r"factor|step|distinct"):
        weight_grid(RankingConfig(), factors, step)


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_labels_are_recorded_on_results_and_cached_traces(
    planner: Planner, cases_file: Path
) -> None:
    """Keep run labels attached to evaluation results and cached traces."""
    label = {"agent": "fake", "model": "small"}
    [row] = evaluate(load_cases(cases_file), planner, label=label)
    assert row["label"] == label and row["cache"]
    [tagged] = evaluate(load_cases(cases_file), planner, label=label, tag="2026-12-22")
    assert {**label, "tag": "2026-12-22"} == tagged["label"]
    assert "tag" not in label
    assert "label" not in evaluate(load_cases(cases_file), planner)[0]
    assert "fake:small" == label_name(label)
    assert "m:eu" == label_name({"model": "m", "region": "eu"})
    assert "unlabeled" == label_name(None)


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
@pytest.mark.parametrize("mode", list(Guidance), ids=str)
def test_guidance_permutations_keep_grading_the_same(
    mode: Guidance,
    planner: Planner,
    cases_file: Path,
) -> None:
    """Vary the guidance shown to agents without changing the grading rules."""
    cases_file.write_text(CASES + "    And end-open version_preview\n", encoding="utf-8")
    [case] = load_cases(cases_file)
    original = planner.lib.steps[("quick_play", "play-latest")]
    planner.lib.steps[("quick_play", "play-latest")] = replace(
        original,
        action="open latest",
        look="look at preview",
        action_target=Target("version_list", "row[latest]"),
        explanation_target=Target("version_preview"),
        action_tip="action instruction",
        explanation_tip="explanation instruction",
    )
    received: list[object] = []

    def agent(_case: Case, context: Sequence[object]) -> AgentRun:
        received.extend(context)

        return AgentRun(
            case.expected,
            record={
                "start": record_state(case.state),
                "events": [],
                "end": record_state(ObservedState(visible=frozenset({"version_preview"}))),
            },
        )

    [row] = evaluate([case], planner, guidance=[mode], min_route_score=1, agent=agent)
    assert row["guidance"] == mode
    assert row["grade"]["passed"]
    encoded = json.dumps(received)
    assert ("version_preview is open" in encoded) == (mode is not Guidance.INTENT)
    assert ("open latest" in encoded) == (mode not in (Guidance.INTENT, Guidance.OUTCOME))
    assert ("action instruction" in encoded) == (mode in (Guidance.ACTION, Guidance.BOTH))
    assert ("explanation instruction" in encoded) == (mode in (Guidance.EXPLANATION, Guidance.BOTH))


def _off_route_record(start: RunState) -> RunRecord:
    """Record a run that opens an unrelated widget before reaching its end state."""
    extra = record_state(ObservedState(visible=frozenset({"job_monitor"})))
    end = record_state(
        ObservedState(
            visible=frozenset({"notes"}),
            facts=frozenset({Fact.of("selected", version="v003")}),
        )
    )

    return {
        "start": start,
        "end": end,
        "events": [{"action": "show", "target": "job_monitor", "ok": True, "after": extra}],
    }


def test_outcome_is_optional_and_route_is_checked_independently() -> None:
    """Grade the route independently when no end state is specified."""
    route = ("open/notes",)
    start = record_state(ObservedState())
    record = _off_route_record(start)
    expected_end = ExpectedEnd(
        open=frozenset({"notes"}),
        facts=frozenset({Fact.of("selected", version="*")}),
    )
    grade = grade_run(
        route,
        route,
        record,
        threshold=0.75,
        expected_end=expected_end,
        allowed_widgets={"notes"},
    )
    assert grade["end_state_ok"] and grade["route_score"] == 0.5
    assert grade["off_route_events"] == [0] and not grade["passed"]
    no_end = grade_run(route, route, record, threshold=0.5, allowed_widgets={"notes"})
    assert no_end["end_state_ok"] is None and no_end["passed"]
    wrong_end = grade_run(
        route,
        route,
        {**record, "end": start},
        threshold=0,
        expected_end=expected_end,
    )
    assert wrong_end["end_state_ok"] is False and not wrong_end["passed"]
    assert not grade_run(route, route, None, threshold=0, expected_end=expected_end)["passed"]


def test_cli_grades_a_saved_record(planner: Planner, cases_file: Path, tmp_path: Path) -> None:
    """Regrade a saved run from the CLI without starting an agent."""
    cases_file.write_text(CASES + "    And end-open version_preview\n", encoding="utf-8")
    [case] = load_cases(cases_file)
    source = tmp_path / "run.json"
    target = tmp_path / "graded.json"
    rows = evaluate(
        [case],
        planner,
        agent=lambda *_: AgentRun(
            case.expected,
            record={
                "start": record_state(case.state),
                "events": [],
                "end": record_state(ObservedState(visible=frozenset({"version_preview"}))),
            },
        ),
    )
    source.write_text(json.dumps(rows), encoding="utf-8")
    args = [
        "grade",
        str(cases_file),
        str(source),
        "--min-route-score",
        "1",
        "--output",
        str(target),
    ]
    assert 0 == main(args)
    [row] = json.loads(target.read_text(encoding="utf-8"))
    assert row["grade"]["passed"]


def test_sweep_groups_by_model(planner: Planner, cases_file: Path) -> None:
    """Separate model results when sweeping ranking weights."""
    results = _labelled_results(planner, cases_file)
    configs = weight_grid(RankingConfig(), ["keyword", "ui"], step=0.5)
    rows = sweep(results, configs)
    assert len(rows) == 2 * len(configs)
    assert [row["model"] for row in rows] == ["fake:small"] * 3 + ["fake:large"] * 3
    assert all(
        row["label"] in ({"agent": "fake", "model": m} for m in ("small", "large")) for row in rows
    )
    plain = sweep(evaluate(load_cases(cases_file), planner), configs)
    assert len(plain) == 3 and "model" not in plain[0]


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_cli_evaluate_label_and_grid_sweep(
    tmp_path: Path, cases_file: Path, planner: Planner, capsys: pytest.CaptureFixture[str]
) -> None:
    """Carry CLI evaluation labels into the weight sweep."""
    index = planner.index.save(tmp_path / "index")
    results = tmp_path / "results.json"
    code = main(
        [
            "evaluate",
            str(cases_file),
            str(SCENARIOS),
            "--index",
            str(index),
            "--output",
            str(results),
            "--label",
            "agent=fake",
            "--model",
            "small",
            "--tag",
            "v0.2.1",
        ]
    )
    assert 0 == code
    data = json.loads(results.read_text(encoding="utf-8"))
    assert {"agent": "fake", "model": "small", "tag": "v0.2.1"} == data[0]["label"]
    # A second model's results join the same file, as a host would merge them.
    other = [{**row, "label": {"agent": "fake", "model": "large"}} for row in data]
    results.write_text(json.dumps(data + other), encoding="utf-8")

    report = tmp_path / "sweep.json"
    chart = tmp_path / "sweep.png"
    code = main(
        [
            "sweep",
            str(results),
            "--grid",
            "0.5",
            "--factors",
            "keyword",
            "ui",
            "--output",
            str(report),
            "--chart",
            str(chart),
        ]
    )
    assert 0 == code
    rows = json.loads(report.read_text(encoding="utf-8"))
    assert {"fake:small:v0.2.1", "fake:large"} == {row["model"] for row in rows}
    per_model = len(rows) // 2
    assert 3 <= per_model <= 4  # the 3 grid points plus the base config unless it is one of them
    assert chart.is_file()  # matplotlib is in the dev group: the model x weights heatmap
    assert 2 == main(["sweep", str(results), "--output", str(report)])
    assert "give ranking config files" in capsys.readouterr().err
    assert 2 == main(["sweep", str(results), "--grid", "0.3", "--output", str(report)])


@pytest.fixture
def no_matplotlib(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``matplotlib`` unimportable, as if it were not installed."""
    for name in [m for m in sys.modules if m == "matplotlib" or m.startswith("matplotlib.")]:
        monkeypatch.setitem(sys.modules, name, None)

    monkeypatch.setitem(sys.modules, "matplotlib", None)


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
@pytest.mark.usefixtures("no_matplotlib")
def test_without_matplotlib_json_is_written_and_a_hint_is_printed(
    tmp_path: Path, cases_file: Path, planner: Planner, capsys: pytest.CaptureFixture[str]
) -> None:
    """Write JSON and explain the optional chart dependency when it is missing."""
    index = planner.index.save(tmp_path / "index")
    results, report, chart = tmp_path / "r.json", tmp_path / "s.json", tmp_path / "c.png"
    assert (
        0 == main(
            [
                "evaluate",
                str(cases_file),
                str(SCENARIOS),
                "--index",
                str(index),
                "--output",
                str(results),
                "--chart",
                str(chart),
            ]
        )
    )
    assert (
        0 == main(
            ["sweep", str(results), "--grid", "0.5", "--output", str(report), "--chart", str(chart)]
        )
    )
    assert results.is_file() and report.is_file() and not chart.exists()
    err = capsys.readouterr().err
    assert err.count("clewkit[ci]") == 2 and "uv run --extra ci" in err

    with pytest.raises(PlottingUnavailable):
        plot(report, chart)

    assert try_plot(report, chart) is False
    assert 2 == main(["plot", str(report), "--output", str(chart)])
    assert "clewkit[ci]" in capsys.readouterr().err


def test_model_by_weights_chart_and_per_model_lines(
    tmp_path: Path, planner: Planner, cases_file: Path
) -> None:
    """Plot the model comparison and each model's weight response."""
    results = _labelled_results(planner, cases_file)
    report = tmp_path / "sweep.json"
    report.write_text(json.dumps(sweep(results, weight_grid(RankingConfig(), step=0.5))))
    assert try_plot(report, tmp_path / "model-weights.png")
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps(results))
    assert try_plot(raw, tmp_path / "levels.png")
    assert (tmp_path / "model-weights.png").is_file() and (tmp_path / "levels.png").is_file()
