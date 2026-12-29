"""Tests for agent evaluation runs and ranking weight sweeps."""

from collections.abc import Sequence
from pathlib import Path

from clew.config import RankingConfig
from clew.evaluation import AgentRun, Case, evaluate, load_cases, sweep
from clew.index import SearchIndex
from clew.loader import load_library
from clew.planning import Planner
from clew.run_scoring import path_distance

SCENARIOS = Path(__file__).parent / "fixtures" / "ranking" / "scenarios"


def _ranking_request(tmp_path: Path) -> tuple[list[Case], Planner]:
    """Write one held-out case and plan it against the ranking scenarios."""
    cases_file = tmp_path / "requests.feature"
    cases_file.write_text(
        """Feature: Test ranking
  @holdout
  Scenario: Play the latest version
    Given visible shot_list shot_detail
    And fact selected(shot=sh0040)
    When request Play the latest version
    Then path quick_play/play-latest GAP
""",
        encoding="utf-8",
    )
    cases = load_cases(cases_file)
    library = load_library(SCENARIOS)
    planner = Planner(library, SearchIndex.build(library))

    return cases, planner


def test_evaluation_repeats_information_levels_and_judges_only_gaps(tmp_path: Path) -> None:
    """Repeat each guidance level and reserve model grading for generated gaps."""
    cases, planner = _ranking_request(tmp_path)
    received: list[tuple[object, ...]] = []
    judged: list[str] = []

    def agent(case: Case, guidance: Sequence[object]) -> AgentRun:
        received.append(tuple(guidance))

        return AgentRun(case.expected, ("Rendered an extra summary",))

    def judge(_case: Case, text: str) -> float:
        judged.append(text)

        return 1

    results = evaluate(cases, planner, repeats=2, levels=(1, 5), agent=agent, gap_judge=judge)
    assert 4 == len(results)
    assert all(row["distance"] == 0 and row["gap_scores"] == [1] for row in results)
    assert received[0] == received[1] == ()
    assert received[2] == received[3] and received[2]
    assert judged == ["Rendered an extra summary"] * 4
    scores = sweep(results, [RankingConfig(), RankingConfig().with_weights(ui=1.5)])
    assert len(scores) == 2 and all(row["tune"] is None for row in scores)
    assert 4 == len(judged)
    assert 2 == path_distance(["a", "c"], ["b", "c", "d"])
