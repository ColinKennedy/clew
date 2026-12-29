"""``clew bench`` on the ranking fixtures, with fake AI plugins."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from clew.model import Scenario
    from clew.plugins import Itemizer, Judge


import json
from pathlib import Path

import pytest

from clew.bench import bench, markdown
from clew.cli import main
from clew.config import RankingConfig
from clew.evaluation import load_cases
from clew.index import SearchIndex
from clew.loader import load_library
from clew.planning import Planner
from fakes import FakeReasoner

SCENARIOS = Path(__file__).parent / "fixtures" / "ranking" / "scenarios"
KEYWORD_ONLY = RankingConfig(use_meaning=False)
CASES = """Feature: Bench
  Scenario: Versions tab
    Given visible shot_list shot_detail
    And fact selected(shot=sh0040)
    When request go
    And intents open the versions tab
    Then path review_version/open-versions review_version/pick-latest review_version/read-status
"""
REASONER = FakeReasoner(itemized={"go": ["open the versions tab"]})


@pytest.fixture(scope="module")
def library() -> dict[str, Scenario]:
    """Load the benchmark scenarios."""
    return load_library(SCENARIOS)


@pytest.fixture(scope="module")
def index(library: dict[str, Scenario], tmp_path_factory: pytest.TempPathFactory) -> SearchIndex:
    """Save the search index to disk and load it back."""
    path = tmp_path_factory.mktemp("bench-index") / "idx"
    SearchIndex.build(library).save(path)

    return SearchIndex.load(path)


@pytest.fixture
def cases_file(tmp_path: Path) -> Path:
    """Write the benchmark cases to a feature file."""
    path = tmp_path / "bench.feature"
    path.write_text(CASES, encoding="utf-8")

    return path


def test_bench_measures_both_plugins(
    library: dict[str, Scenario], index: SearchIndex, cases_file: Path
) -> None:
    """Measure both itemization and judging in one benchmark."""

    def make(cfg: RankingConfig, itemizer: Itemizer | None, judge: Judge | None) -> Planner:
        return Planner(library, index, cfg, itemizer=itemizer, judge=judge)

    cases = load_cases(cases_file)
    fake = FakeReasoner(itemized={"go": ["open the versions tab"]})
    report = bench(cases, make, itemizer=fake, judge=fake, repeats=2, config=KEYWORD_ONLY)
    assert 2 == len(report["rows"])
    assert 1 == report["reference"]["cases"]
    item = report["itemizer"]
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert 2 == item["latency_ms"]["n"]
    assert item["count_ok_rate"] == 1.0 and item["ids_kept_rate"] == 1.0
    assert (
        item["plan_ok_rate"] == report["reference"]["gold_intents_plan_ok_rate"]
    )  # same intents as the gold ones
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert 0.0 == report["reference"]["whole_request_plan_ok_rate"]  # "go" alone matches nothing
    assert 2 == [call[0] for call in fake.calls].count("itemize")
    assert report["judge"]["plan_ok_rate"] is not None
    table = markdown(report)
    assert "whole-request" in table and "itemizer" in table and "judge" in table


def test_bench_with_one_plugin_only(
    library: dict[str, Scenario], index: SearchIndex, cases_file: Path
) -> None:
    """Allow benchmarking either plugin independently."""

    def make(cfg: RankingConfig, itemizer: Itemizer | None, judge: Judge | None) -> Planner:
        return Planner(library, index, cfg, itemizer=itemizer, judge=judge)

    report = bench(load_cases(cases_file), make, itemizer=REASONER, config=KEYWORD_ONLY)
    assert report["judge"] == {} and report["itemizer"]
    assert "judge |" not in markdown(report)


def test_cli_bench(
    tmp_path: Path,
    library: dict[str, Scenario],
    index: SearchIndex,
    cases_file: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Exercise benchmark reporting through the command line."""
    saved = index.save(tmp_path / "index")
    config = tmp_path / "config.json"
    config.write_text(json.dumps(KEYWORD_ONLY.to_dict()), encoding="utf-8")
    out = tmp_path / "out.json"
    args = [
        "bench",
        str(cases_file),
        str(SCENARIOS),
        "--index",
        str(saved),
        "--config",
        str(config),
        "--repeats",
        "1",
        "--itemizer",
        "test_bench:REASONER",
        "--judge",
        "test_bench:REASONER",
        "--output",
        str(out),
    ]
    assert 0 == main(args)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["itemizer"]["count_ok_rate"] == 1.0 and len(data["rows"]) == 1
    assert "whole-request" in capsys.readouterr().out
    assert (
        2 == main(
            ["bench", str(cases_file), str(SCENARIOS), "--index", str(saved), "--output", str(out)]
        )
    )
