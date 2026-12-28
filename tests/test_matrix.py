from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from clew.matrix import Condition

import json

from clew.cli import main
from clew.config import RankingConfig
from clew.evaluation import AgentRun, Case, Guidance
from clew.index import SearchIndex
from clew.matrix import conditions, run_matrix
from clew.model import ObservedState, Scenario, Step
from clew.planning import Planner
from clew.plotting import plot
from clew.run_scoring import record_state
from clew.run_tags import ordered_tags


def test_run_tags_sort_dates_versions_and_natural_text() -> None:
    """Order experiment tags naturally across dates, versions and names."""
    ordered = [
        "2026-02-03",
        "2026-12-22",
        "v0.1.0-beta.1",
        "v0.1.0-beta.2",
        "v0.1.0-beta.10",
        "v0.1.0",
        "v0.2.0",
        "v0.2.1",
        "v0.10.0",
        "batch 2",
        "batch 10",
        None,
    ]
    assert ordered_tags([*reversed(ordered), "v0.2.0"]) == ordered
    assert ordered_tags(["1.0.0-a", "1.0.0-9", "1.0.0-1", "1.0.0"]) == [
        "1.0.0-1",
        "1.0.0-9",
        "1.0.0-a",
        "1.0.0",
    ]


def test_matrix_crosses_selected_axes_and_holds_others_fixed() -> None:
    """Vary only the selected dimensions of an evaluation matrix."""
    base = RankingConfig()
    weights = {"base": {}, "keyword": {"keyword": 0.9}}
    prompts = {"base": "", "concise": "Be concise"}
    thresholds = {"base": {}, "strict": {"min_coverage": 0.75}}
    models = [("fake", "a"), ("fake", "b")]
    assert len(conditions({"prompts": prompts}, base, models[:1])) == 2
    cells = conditions(
        dict(prompts=prompts, weights=weights, thresholds=thresholds),
        base,
        models,
        [Guidance.INTENT, Guidance.BOTH],
    )
    assert len(cells) == 32
    [variant] = [
        cell
        for cell in cells
        if cell.label
        == dict(
            agent="fake",
            model="b",
            prompt="concise",
            weights="keyword",
            thresholds="strict",
        )
        and cell.guidance is Guidance.BOTH
    ]
    assert variant.prompt == "Be concise"
    assert variant.config.weights.keyword == 0.9
    assert variant.config.weights.ui == base.weights.ui
    assert variant.config.min_coverage == 0.75


def test_matrix_preview_and_reports_use_same_cases(tmp_path: Path) -> None:
    """Keep the preview and final report aligned on the same cases."""
    library = {"sample": Scenario("Example", (Step("show", action="Show the example"),))}
    planner = Planner(library, SearchIndex.build(library))
    cells = conditions(
        {"prompts": {"base": "", "variant": "</script>"}}, planner.config, [("fake", "a")]
    )
    cases = [
        Case("one", "Do something", ("do",), ("GAP",)),
        Case("two", "Do another thing", ("do",), ("GAP",), holdout=True),
    ]
    attempts = []

    def adapter(cell: Condition) -> Callable[[Case, Sequence[object]], AgentRun]:
        def act(case: Case, hints: Sequence[object]) -> AgentRun:
            assert not hints
            attempts.append((cell.label["prompt"], case.name))

            if cell.prompt and case.holdout:
                raise RuntimeError("session failed")

            return AgentRun(case.expected)

        return act

    tag = "v0.1.0-beta.1"
    assert run_matrix(cases, planner, cells, adapter, tmp_path, preview=True, tag=tag) == []
    assert not attempts
    plan = json.loads((tmp_path / "matrix-preview.json").read_text(encoding="utf-8"))
    assert plan["attempts"] == 4
    assert {cell["label"]["tag"] for cell in plan["conditions"]} == {tag}
    rows = run_matrix(cases, planner, cells, adapter, tmp_path, tag=tag)
    assert len(rows) == len(attempts) == 4
    assert all("duration_seconds" in row for row in rows)
    assert all(row["grade"]["passed"] for row in rows[:3])
    assert rows[-1]["error"] == "session failed"
    assert {row["label"]["tag"] for row in rows} == {tag}
    assert json.loads((tmp_path / "matrix.json").read_text(encoding="utf-8")) == rows
    html = (tmp_path / "matrix.html").read_text(encoding="utf-8")
    data = html.split('id="data">')[1].split("</script>")[0]
    assert json.loads(data)["plan"]["conditions"][1]["prompt"] == "</script>"
    assert json.loads(data)["tags"] == [tag]
    dashboard = (tmp_path / "views.html").read_text(encoding="utf-8")
    embedded = dashboard.split('id="payload" type="application/json">')[1].split("</script>")[0]
    payload = json.loads(embedded)
    assert len(payload["rows"]) == len(payload["summary"]) == 4
    assert sum(group["attempts"] for group in payload["summary"]) == 4
    assert sum(group["errors"] for group in payload["summary"]) == 1
    assert {group["label"]["prompt"] for group in payload["summary"]} == {
        row["label"]["prompt"] for row in rows
    }
    assert "Scores across repeats" in dashboard
    assert "Route score vs. review fulfillment" in dashboard
    raw = tmp_path / "matrix.json"
    report = tmp_path / "comparison.html"
    assert (
        main(
            [
                "plot",
                str(raw),
                "--tagged",
                "v0.2.1",
                str(raw),
                "--tagged",
                "2026-12-22",
                str(raw),
                "--output",
                str(report),
            ]
        )
        == 0
    )
    embedded = report.read_text(encoding="utf-8").split('id="data">')[1].split("</script>")[0]
    payload = json.loads(embedded)
    assert payload["tags"] == ["2026-12-22", tag, "v0.2.1"]
    assert len(payload["rows"]) == 12
    assert json.loads(raw.read_text(encoding="utf-8")) == rows


def test_permutation_plots_keep_failed_and_unreviewed_attempts(tmp_path: Path) -> None:
    """Retain failed and unreviewed attempts in comparison charts."""
    library = {"sample": Scenario("Example", (Step("show", action="Show the example"),))}
    planner = Planner(library, SearchIndex.build(library))
    cells = conditions(
        {"prompts": {"default": "", "short": "Be brief"}, "weights": {"base": {}, "ui": {"ui": 1}}},
        planner.config,
        [("fake", "a")],
        [Guidance.INTENT, Guidance.ACTION],
    )
    case = Case("example", "Show the example", ("show",), ("sample/show",))
    state = record_state(ObservedState())

    def make_agent(cell: Condition) -> Callable[[Case, Sequence[object]], AgentRun]:
        def act(case: Case, _hints: Sequence[object]) -> AgentRun:
            if cell.prompt and cell.guidance == Guidance.ACTION:
                raise RuntimeError("interrupted")

            return AgentRun(case.expected, record={"start": state, "end": state, "events": []})

        return act

    rows = run_matrix([case], planner, cells, make_agent, tmp_path, repeats=2)
    assert len(rows) == 16
    assert sum("error" in row for row in rows) == 4
    assert sum("assessment" in row for row in rows) == 12
    assert (tmp_path / "matrix.png").is_file()
    plot(tmp_path / "matrix.json", tmp_path / "selected.png", case=case.name)
    assert (tmp_path / "selected.png").is_file()
