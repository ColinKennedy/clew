"""Tests for limiting which consumers can discover a scenario."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from numpy import float32
    from numpy.typing import NDArray

    from clew.model import Step

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

import numpy as np
import pytest

from checks import record
from clew import ObservedState, Planner, SearchIndex
from clew.cli import main
from clew.comparison import changes
from clew.config import RankingConfig
from clew.evaluation import Case, evaluate
from clew.index import Embedder
from clew.libraries import load_libraries
from clew.lint import lint
from clew.loader import ScenarioError, load_library, parse_scenario
from clew.model import Fact, Scenario
from clew.plan_tools import planning_guide
from clew.playback import Player
from clew.pytest_plugin import discover_agent_tests
from clew.testing import discover_scenario_tests, unittest_suite
from clew.tracking import PlanStatus, PlanTracker
from clew.visibility import Feature, Visibility, visible_to
from clew.writer import render_feature, render_layout
from fakes_playback import FakeHost

LAYOUT = "steps:\n  open: {action: panel}\n"
OUTLINE = """Feature: Items
  Scenario Outline: Items
    # step: open
    When open item <item>

    @hide:test
    Examples: Agent only
      | item |
      | one  |

    @hide:agent
    Examples: Unit tests only
      | item |
      | two  |

    Examples: Shared
      | item  |
      | three |
"""


def _feature(name: str, tag: str = "") -> str:
    return f"""{tag}
Feature: {name}
  Scenario: {name}
    # step: open
    # example: inspect the {name} panel
    When open {name}
"""


def _write_fixture(folder: Path, key: str, text: str) -> None:
    (folder / f"{key}.feature").write_text(text, encoding="utf-8")
    (folder / f"{key}.layout.yaml").write_text(LAYOUT, encoding="utf-8")


@pytest.fixture
def visibility_fixtures(tmp_path: Path) -> Path:
    """Write one scenario for each visibility tag."""
    for consumer in (*Feature, "x-docs"):
        _write_fixture(tmp_path, consumer, _feature(consumer, f"@only:{consumer}"))

    _write_fixture(tmp_path, "shared", _feature("shared", "@ordinary-tag"))
    _write_fixture(tmp_path, "draft", _feature("draft", "@hide:all"))
    _write_fixture(tmp_path, "outline", OUTLINE)

    return tmp_path


def test_filter_projects_each_feature_and_keeps_explicit_lookup(visibility_fixtures: Path) -> None:
    """Filter discovery per feature while retaining explicit lookup."""
    library = load_library(visibility_fixtures)
    assert {*Feature, "x-docs", "shared", "draft", "outline"} == set(library)

    for consumer in (*Feature, "x-docs"):
        assert {consumer, "shared", "outline"} == set(visible_to(library, consumer))

    host = FakeHost(scenarios=list(library.values()))
    player = Player(host)
    assert ["Items", "picker", "shared"] == player.state()["scenarios"]
    player.load("draft")
    assert "draft" == player.state()["scenario"]
    host.library["draft"] = replace(library["draft"], visibility=Visibility())
    assert "draft" in player.command({"op": "list"})["scenarios"]


@pytest.mark.parametrize(
    ("tag", "visible"),
    [
        ("@only:picker,test", {"picker", "test"}),
        ("@hide:search,agent", {"picker", "test", "x-docs"}),
    ],
)
def test_visibility_lists_can_name_multiple_features(tag: str, visible: set[str]) -> None:
    """Allow visibility declarations to cover several features."""
    scenario = parse_scenario(_feature("tour", tag), LAYOUT)
    consumers = {"picker", "test", "search", "agent", "x-docs"}
    assert {name for name in consumers if scenario.visibility.allows(name)} == visible


def test_agent_and_unit_collectors_keep_original_row_ids(visibility_fixtures: Path) -> None:
    """Keep original example IDs in both agent and unit test discovery."""
    unit = discover_scenario_tests(visibility_fixtures)
    assert {
        "outline-example-1",
        "outline-example-2",
        "shared",
        "test",
    } == {case.id for case in unit}
    suite = unittest_suite(unit, lambda _: pytest.fail("discovery must not replay scenarios"))
    tests = list(suite)
    assert all(isinstance(test, TestCase) for test in tests)
    assert [test.id() for test in tests if isinstance(test, TestCase)] == [case.id for case in unit]
    agent = discover_agent_tests(visibility_fixtures, guidance=["intent"])
    assert {
        "agent",
        "outline-example-0",
        "outline-example-2",
        "shared",
    } == {attempt.scenario.id for attempt in agent}
    all_rows = discover_scenario_tests(visibility_fixtures, pattern="outline", visible_to="search")
    assert [0, 1, 2] == [case.example for case in all_rows]
    assert 12 == len(discover_scenario_tests(visibility_fixtures, visible_to=None))


def _assert_only_search_scenarios_embedded(library: dict[str, Scenario]) -> None:
    """Build an embedded index and require that it holds only searchable text."""
    embedded = []

    def embed_documents(texts: list[str]) -> NDArray[float32]:
        embedded.extend(texts)

        return np.ones((len(texts), 1), dtype=np.float32)

    embedder = Mock(
        spec=Embedder,
        available=True,
        model_name="fixture",
        embed_documents=embed_documents,
    )
    index = SearchIndex.build(library, embedder=embedder)
    assert {"outline", "search", "shared"} == set(index.manifest["scenarios"])
    assert embedded and any("open search" in text for text in embedded)
    assert all("open picker" not in text for text in embedded)
    assert [] == index.verify(library)


def _assert_planning_skips_hidden_scenarios(library: dict[str, Scenario]) -> None:
    """Require planning, its guide and evaluation to respect search visibility."""
    planner = Planner(library, SearchIndex.build(library))
    assert ["search/open"] == planner.plan_request("inspect the search panel", ObservedState()).path
    assert (
        "picker/open"
        not in planner.plan_request(
            "inspect the picker panel",
            ObservedState(),
        ).path
    )
    guide = planning_guide(planner)
    assert "- guide" in guide
    assert "- picker" not in guide and "- search" not in guide
    case = Case("hidden route", "", (), ("picker/open",))

    with pytest.raises(ValueError, match=r"picker/open.*hidden from search and fill"):
        evaluate([case], planner)


def test_embeddings_and_phrases_use_search_visibility(visibility_fixtures: Path) -> None:
    """Apply search visibility to phrase and embedding matches."""
    library = load_library(visibility_fixtures)
    _assert_only_search_scenarios_embedded(library)
    _assert_planning_skips_hidden_scenarios(library)


def test_stale_artifact_cannot_reintroduce_hidden_scenario(tmp_path: Path) -> None:
    """Prevent an outdated index from exposing hidden scenarios."""
    folder = tmp_path / "scenarios"
    folder.mkdir()

    for name in ("picker", "shared"):
        _write_fixture(folder, name, _feature(name))

    old = SearchIndex.build(load_library(folder))
    artifact = old.save(tmp_path / "old-index")
    _write_fixture(folder, "picker", _feature("picker", "@only:picker"))

    with pytest.warns(RuntimeWarning, match="out of sync"):
        planner = Planner(load_library(folder), old)

    assert (
        "picker/open"
        not in planner.plan_request(
            "inspect the picker panel",
            ObservedState(),
        ).path
    )
    libraries = load_libraries(folder, artifact)
    assert libraries.index is not None
    assert {"shared"} == set(libraries.index.manifest["scenarios"])
    assert any("search visibility changed" in note for note in libraries.notes)
    assert 0 == main(["index", str(folder), "--no-embeddings", "--output", str(tmp_path / "db")])
    assert {"shared"} == set(SearchIndex.load(tmp_path / "db").manifest["scenarios"])


def test_picker_only_folder_needs_no_search_artifact(tmp_path: Path) -> None:
    """Allow picker-only libraries without a search index."""
    _write_fixture(tmp_path, "picker", _feature("Picker", "@only:picker"))
    libraries = load_libraries(tmp_path)
    assert libraries.index is None
    assert ["picker"] == list(libraries.scenarios)
    assert any("visible to search" in note for note in libraries.notes)

    with pytest.raises(ValueError, match="no scenarios are visible to search"):
        Planner.from_paths(tmp_path)


def _repair_library(ready: Fact, *, repair_visible: bool) -> dict[str, Scenario]:
    """Pair work needing a fact with its repair, hidden from filling on request."""
    work = parse_scenario(_feature("work"), LAYOUT)
    # wanna-split: ignore[WS201]  # already one named step
    work = replace(work, steps=(replace(work.steps[0], requires=frozenset({ready})),))
    tag = "@only:fill" if repair_visible else "@only:picker"
    repair = parse_scenario(_feature("repair", tag), LAYOUT)
    repair = replace(repair, steps=(replace(repair.steps[0], results_in=frozenset({ready})),))
    library = {"work": work, "repair": repair}

    return library


@pytest.mark.parametrize("repair_visible", [True, False])
def test_repair_visibility_during_planning_and_after_a_detour(repair_visible: bool) -> None:
    """Respect repair visibility during planning and detour recovery."""
    ready = Fact.of("ready")
    library = _repair_library(ready, repair_visible=repair_visible)
    planner = Planner(library, SearchIndex.build(library), RankingConfig(min_keyword=0))
    request = "inspect the work panel"
    planned = planner.plan(["open work"], ObservedState())
    assert ("repair/open" in planned.path) == repair_visible

    facts = {ready}
    actions = []

    def execute(step: Step) -> None:
        actions.append(step.action)
        facts.update(step.results_in)

    driver = SimpleNamespace(
        execute=execute,
        observe=lambda: ObservedState(facts=frozenset(facts)),
    )
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(planner.plan_request(request, driver.observe()))
    tracker.pause(state, "detour")
    facts.clear()
    tracker.resume(state)

    if repair_visible:
        assert "open repair" == actions[0]
    else:
        assert [] == actions
        assert state.status is PlanStatus.NEEDS_GAP


@pytest.mark.parametrize(
    ("text", "line", "message"),
    [
        (_feature("sample", "@only:typo"), 1, "unknown visibility feature"),
        (_feature("sample", "@only:"), 1, "non-empty list"),
        (_feature("sample", "@only:picker @hide:test"), 1, "one visibility tag"),
        (
            _feature("sample", "@only:picker").replace("  Scenario:", "  @hide:test\n  Scenario:"),
            3,
            "one visibility tag",
        ),
        (OUTLINE.replace("@hide:test", "@hide:search"), 6, "Examples visibility"),
    ],
)
def test_invalid_tags_report_the_source_line(text: str, line: int, message: str) -> None:
    """Point invalid visibility tags to the offending source line."""
    with pytest.raises(ScenarioError, match=message) as caught:
        parse_scenario(text, LAYOUT, name="invalid")

    assert any(
        item.line == line and item.path.name == "invalid.feature"
        for item in caught.value.diagnostics
    )


def test_round_trip_compare_and_lint_see_visibility(visibility_fixtures: Path) -> None:
    """Preserve visibility during rewriting, comparison and linting."""
    library = load_library(visibility_fixtures)
    outline = replace(library["outline"], visibility=Visibility(frozenset({"search"}), only=True))
    saved = parse_scenario(
        render_feature(outline),
        render_layout(outline, "outline.feature"),
        name="outline",
    )
    assert saved == outline
    report = changes({"outline": Scenario(outline.name, outline.steps)}, {"outline": saved})
    assert "example_visibility" in record(report["outline"])
    assert "visibility" in record(report["outline"])
    assert any(
        "visible to guide but hidden from search" in str(w)
        for w in lint(visibility_fixtures).warnings
    )
