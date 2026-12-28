"""C4: index artifact, retrieval, ranking and whole-path planning (meaning factor off).

Embedding-dependent tests live in test_c4_meaning.py and skip when the model can't load.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from clew.model import Scenario


import json
import statistics
import time
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from clew import Catalog, Fact, ObservedState, Pin, PinScope, Target, load_library
from clew.cli import main
from clew.config import FactorWeights, Fusion, RankingConfig
from clew.index import (
    FORMAT_VERSION,
    Embedder,
    IndexFormatError,
    SearchIndex,
    build_docs,
    tokenize,
)
from clew.lint import lint
from clew.model import Screen, Step, WidgetChange, WidgetChangeKind
from clew.planning import Planner, StepKind, StepRole, plan
from clew.ranking import fact_satisfied, pin_violations, screen_changes
from fakes import FakeReasoner

FIXTURES = Path(__file__).parent / "fixtures"
RANKING = FIXTURES / "ranking"
SCENARIOS = RANKING / "scenarios"

KEYWORD_ONLY = RankingConfig(use_meaning=False)

LOGGED_IN = Fact.of("logged_in")
START = ObservedState(
    visible=frozenset({"project_picker", "shot_list", "chat"}),
    facts=frozenset({LOGGED_IN}),
)
"""Fresh session: nothing selected."""
SHOT_OPEN = ObservedState(
    visible=frozenset({"shot_list", "shot_detail", "chat"}),
    facts=frozenset({LOGGED_IN, Fact.of("selected", project="ORBIT")}),
    selection={"shot": "sh0040"},
)
"""A shot is open (selection reported by the driver)."""


@pytest.fixture(scope="module")
def library() -> dict[str, Scenario]:
    return load_library(SCENARIOS)


# API-002: pytest passes the fixture.
@pytest.fixture(scope="module")
def index(  # colint: ignore[API-002]
    library: dict[str, Scenario], tmp_path_factory: pytest.TempPathFactory
) -> SearchIndex:
    """Keyword-only artifact, saved and loaded back like at runtime."""
    path = tmp_path_factory.mktemp("index") / "ranking.idx"
    SearchIndex.build(library).save(path)

    return SearchIndex.load(path)


@pytest.fixture(scope="module")
def planner(library: dict[str, Scenario], index: SearchIndex) -> Planner:
    return Planner(library, index, KEYWORD_ONLY)


# --------------------------------------------------------------------------- fixtures + index


def test_ranking_fixture_library_lints_clean() -> None:
    """Validate ranking fixtures before using them as expected routes."""
    report = lint(SCENARIOS, Catalog.load(RANKING / "catalog.yaml"))
    assert report.ok, [str(d) for d in report.diagnostics]
    assert 7 == report.scenario_count


def test_docs_cover_three_levels(library: dict[str, Scenario]) -> None:
    """Index scenarios, chunks and individual steps for retrieval."""
    docs = build_docs(library)
    levels = {
        level: [d for d in docs if d.level == level] for level in ("scenario", "chunk", "step")
    }
    assert 7 == len(levels["scenario"])
    assert {d.id for d in levels["chunk"]} >= {
        "chunk:open_shot#find-shot",
        "chunk:review_version#watch-version",
        "chunk:add_note#write-and-send",
    }
    assert len(levels["step"]) == sum(len(s.steps) for s in library.values())
    pick = next(d for d in docs if d.id == "step:review_version/pick-version")
    # Action, look, tip and *results in* phrasing; *requires* is not indexed.
    assert "clicks version" in pick.text and "preview opens" in pick.text
    assert "selected version" in pick.text
    read = next(d for d in docs if d.id == "step:review_version/read-status")
    assert "selected" not in read.text
    assert ["open", "version", "tab"] == tokenize("The user opens the Versions tab")


def test_index_artifact_round_trip(library: dict[str, Scenario], tmp_path: Path) -> None:
    """Preserve search results across an index export and reload."""
    built = SearchIndex.build(library)
    path = built.save(tmp_path / "idx")
    assert ["bm25", "docs.json", "manifest.json"] == sorted(p.name for p in path.iterdir())
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    assert "clew-index" == manifest["format"]
    assert manifest["format_version"] == FORMAT_VERSION
    assert manifest["model"] is None  # built without embeddings
    assert set(manifest["scenarios"]) == set(library)
    assert all(len(h) == 64 for h in manifest["scenarios"].values())

    loaded = SearchIndex.load(path)
    assert loaded.docs == built.docs
    assert [] == loaded.verify(library)
    assert loaded.embeddings is None
    np.testing.assert_allclose(
        loaded.keyword_scores("pick version"), built.keyword_scores("pick version")
    )
    assert not loaded.keyword_scores("zebra crossing").any()


def _drifted_library(library: dict[str, Scenario]) -> dict[str, Scenario]:
    """Copy ``library`` with one scenario removed, one shortened and one added."""
    changed = dict(library)
    del changed["quick_play"]
    scenario = changed["add_note"]
    changed["add_note"] = replace(scenario, steps=scenario.steps[:-1])
    changed["new_one"] = library["quick_play"]

    return changed


def _save_future_format_index(library: dict[str, Scenario], directory: Path) -> Path:
    """Save an index of ``library`` whose manifest claims an unknown format version."""
    path = SearchIndex.build(library).save(directory)
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    manifest["format_version"] = 999
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    return path


def test_index_verify_and_format_errors(
    library: dict[str, Scenario], index: SearchIndex, tmp_path: Path
) -> None:
    """Detect stale or malformed search artifacts."""
    changed = _drifted_library(library)
    problems = index.verify(changed)
    assert any("'quick_play' is indexed but not in the library" in p for p in problems)
    assert any("'add_note' changed" in p for p in problems)
    assert any("'new_one' is not indexed" in p for p in problems)

    # wanna-split: ignore[WS201]  # the expected warning is part of the test
    with pytest.warns(RuntimeWarning, match="out of sync"):
        out_of_sync = Planner(changed, index, KEYWORD_ONLY)

    # Docs pointing at missing steps are skipped instead of crashing.
    assert out_of_sync.plan(["send the note"], SHOT_OPEN).path != []

    path = _save_future_format_index(library, tmp_path / "idx")

    with pytest.raises(IndexFormatError, match="format version 999"):
        SearchIndex.load(path)

    with pytest.raises(IndexFormatError, match="not a clew index"):
        SearchIndex.load(tmp_path / "nowhere")

    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "keep.txt").write_text("x", encoding="utf-8")

    with pytest.raises(IndexFormatError, match="refusing"):
        SearchIndex.build(library).save(tmp_path / "other")


def test_cli_index(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Build and check the search index through the CLI."""
    out = tmp_path / "artifact"
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert 0 == main(["index", str(SCENARIOS), "--output", str(out), "--no-embeddings"])
    assert "7 scenario(s)" in capsys.readouterr().err
    assert SearchIndex.load(out).manifest["doc_count"] == len(SearchIndex.load(out).docs)
    assert 1 == main(["index", str(FIXTURES / "broken"), "--output", str(tmp_path / "x")])
    assert "clew lint" in capsys.readouterr().err


# --------------------------------------------------------------------------- building blocks


def test_fact_satisfied_handles_wildcards_and_slots() -> None:
    """Resolve slots and wildcard requirements against observed facts."""
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert fact_satisfied(Fact.of("selected", version="*"), Fact.of("selected", version="v3"))
    assert fact_satisfied(Fact.of("selected", shot="<shot>"), Fact.of("selected", shot="sh1"))
    assert fact_satisfied(Fact.of("selected", shot="sh1"), Fact.of("selected", shot="<shot>"))
    assert not fact_satisfied(Fact.of("selected", shot="sh1"), Fact.of("selected", shot="sh2"))
    assert not fact_satisfied(Fact.of("selected", shot="*"), Fact.of("selected", task="t1"))


def test_screen_changes_never_force_the_users_layout() -> None:
    """Respect the live layout when computing screen changes."""
    # wanna-split: ignore[WS201]  # inputs belong beside the expected changes
    step = Step(
        "s",
        action_target=Target("version_list", "row[<v>]"),
        changes=(WidgetChange(WidgetChangeKind.HIDE, "chat"),),
    )
    current = Screen(frozenset({"chat", "extra", "version_list"}), frozenset({"version_list"}))
    target = Screen(frozenset({"version_list", "version_preview"}))
    kinds = {(c.kind, c.widget) for c in screen_changes(current, step, target)}
    # Show what the step's screen has, expand the collapsed target, do the step's own hide;
    # the user's "extra" widget stays.
    assert {
        (WidgetChangeKind.SHOW, "version_preview"),
        (WidgetChangeKind.EXPAND, "version_list"),
        (WidgetChangeKind.HIDE, "chat"),
    } == kinds


def test_pin_violations_scopes_and_elements() -> None:
    """Apply pin scope at both widget and element level."""
    step = Step(
        "s",
        action_target=Target("version_list", "row[<v>]"),
        results_in=frozenset({Fact.of("selected", version="<v>")}),
    )
    show_preview = (WidgetChange(WidgetChangeKind.SHOW, "version_preview"),)
    ties = {("selected", "version"): frozenset({"version_list"})}

    def check(pin: Pin, changes: tuple[WidgetChange, ...] = ()) -> list[str]:
        return pin_violations(step, changes, [pin], ties, ("selected",))

    assert check(Pin(Target("version_preview"), PinScope.LAYOUT), show_preview)
    assert not check(Pin(Target("version_list"), PinScope.LAYOUT))  # content may change
    assert check(Pin(Target("version_list")))  # scope all: acting inside it
    assert check(Pin(Target("version_list", "row")))  # the pinned element itself
    assert not check(Pin(Target("version_list", "filter")))  # another element
    assert not check(Pin(Target("chat")), show_preview)


def test_pinning_one_row_allows_actions_on_other_rows() -> None:
    """Leave unrelated rows usable when one row is pinned."""
    pin = Pin(Target.parse_address("version_list/row[v001]"))

    for row, blocked in (("v001", True), ("v002", False), ("<version>", True)):
        step = Step("select", action_target=Target("version_list", f"row[{row}]"))
        assert bool(pin_violations(step, (), [pin], {}, ())) is blocked


# --------------------------------------------------------------------------- planning


@pytest.mark.parametrize(
    ("state", "intents", "expected"),
    [
        (
            START,
            ["pick the project", "open shot sh0040"],
            ["open_shot/pick-project", "open_shot/filter-shots", "open_shot/open-shot"],
        ),
        (
            SHOT_OPEN,
            ["pick version v003", "check its status", "play it"],
            [
                "review_version/pick-version",
                "review_version/read-status",
                "review_version/play-version",
            ],
        ),
        (
            SHOT_OPEN,
            ["render the shot", "wait for the render"],
            [
                "render_shot/open-render",
                "render_shot/set-frames",
                "render_shot/submit-render",
                "render_shot/wait-render",
            ],
        ),
        (
            SHOT_OPEN,
            ["compare two versions"],
            ["compare_versions/open-versions", "compare_versions/pick-pair"],
        ),
        (SHOT_OPEN, ["play the latest version"], ["quick_play/play-latest"]),
        (SHOT_OPEN, ["write a note", "send it"], ["add_note/write-note", "add_note/send-note"]),
    ],
)
def test_expected_step_paths(  # colint: ignore[API-002] - pytest passes the fixture
    planner: Planner, state: ObservedState, intents: list[str], expected: list[str]
) -> None:
    """Select the expected ordered step path for each ranking fixture."""
    result = planner.plan(intents, state)
    assert result.path == expected
    assert all(step.kind is StepKind.GUIDED for step in result.steps)
    assert result.steps[0].scenario == expected[0].split("/")[0]
    assert set(result.steps[0].scores) >= {"keyword", "ui", "followed", "fused"}


def test_longest_match_wins(planner: Planner) -> None:
    """Prefer the longest valid curated match."""
    result = planner.plan(
        ["pick version v003", "check its status", "play it"], SHOT_OPEN, trace=True
    )
    assert result.trace is not None
    (segment,) = result.trace["chosen"]["segments"]
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "chunk:review_version#watch-version" == segment["unit"]
    assert 3 == segment["span"]
    assert [s.role for s in result.steps] == [StepRole.MATCH] * 3
    assert [(0,), (1,), (2,)] == [s.intent_indices for s in result.steps]

    notes = planner.plan(["write a note", "send it"], SHOT_OPEN, trace=True)
    assert notes.trace is not None
    assert [
        "chunk:add_note#write-and-send"
    ] == [s["unit"] for s in notes.trace["chosen"]["segments"]]


def test_beam_search_beats_greedy(library: dict[str, Scenario], index: SearchIndex) -> None:
    """'select the latest version' matches quick play best, but only picking the version in
    the list sets up the note run after it; greedy needs an extra curated step instead."""
    intents = ["select the latest version", "add a note"]
    greedy = Planner(library, index, replace(KEYWORD_ONLY, beam_width=1)).plan(intents, SHOT_OPEN)
    beam = Planner(library, index, KEYWORD_ONLY).plan(intents, SHOT_OPEN, trace=True)

    note_run = ["add_note/open-notes", "add_note/write-note", "add_note/send-note"]
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["quick_play/play-latest", "review_version/pick-version", *note_run] == greedy.path
    assert greedy.steps[1].role is StepRole.FILL
    assert ["review_version/pick-version", *note_run] == beam.path
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert beam.steps[0].role is StepRole.MATCH
    assert beam.score > greedy.score

    # The chosen first step really was the weaker candidate at its position.
    assert beam.trace is not None
    first = beam.trace["expansions"][0]
    fused = {
        tuple(c["path"]): c["fused"]
        for c in first["candidates"]
        if c["status"] == "ok" and c["unit"] != "gap"
    }
    assert "step:review_version/pick-version" == beam.trace["chosen"]["segments"][0]["unit"]
    assert fused[("quick_play/play-latest",)] > fused[("review_version/pick-version",)]


# API-002: pytest passes the fixture.
def test_curated_step_fills_missing_requirement(  # colint: ignore[API-002]
    planner: Planner
) -> None:
    """Insert a known prerequisite before the dependent action."""
    result = planner.plan(["add a note to version v003"], SHOT_OPEN)
    assert [
        "review_version/pick-version",
        "add_note/open-notes",
        "add_note/write-note",
        "add_note/send-note",
    ] == result.path
    fill = result.steps[0]
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert fill.kind is StepKind.GUIDED and fill.role is StepRole.FILL
    assert Fact.of("selected", version="<version>") in fill.facts
    assert not result.gaps


# API-002: pytest passes the fixture.
def test_requirement_gap_when_no_curated_step_supplies_it(  # colint: ignore[API-002]
    planner: Planner
) -> None:
    """Isolate a missing prerequisite when no curated repair exists."""
    pins = frozenset({Pin(Target("chat"), PinScope.LAYOUT)})
    result = planner.plan(["set my task status to WIP"], replace(SHOT_OPEN, pins=pins))
    assert [
        "update_task/open-tasks",
        "GAP",
        "update_task/pick-task",
        "update_task/set-status",
    ] == result.path
    (gap,) = result.gaps
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert gap.role is StepRole.REQUIREMENT
    assert {Fact.of("assigned_to_me", task="<task>")} == gap.facts
    assert "set my task status to WIP" == gap.intent
    assert gap.pins == pins
    assert "scenario:update_task" == gap.unit


def test_no_usable_match_is_one_gap(planner: Planner) -> None:
    """Return one actionable gap when the whole request is unsupported."""
    single = planner.plan(["order a pizza", "bake a cake"], SHOT_OPEN)
    assert ["GAP"] == single.path
    (gap,) = single.steps
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert gap.role is StepRole.INTENT and gap.facts == frozenset()
    assert "order a pizza then bake a cake" == gap.intent
    assert (0, 1) == gap.intent_indices

    mixed = planner.plan(
        ["pick version v003", "order a pizza", "write a note", "send it"], SHOT_OPEN
    )
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [
        "review_version/pick-version",
        "GAP",
        "add_note/open-notes",
        "add_note/write-note",
        "add_note/send-note",
    ] == mixed.path
    assert "order a pizza" == mixed.steps[1].intent
    assert () == planner.plan([], SHOT_OPEN).steps


def test_weak_matches_rejected_on_raw_scores(  # colint: ignore[API-002] - pytest passes the fixture
    library: dict[str, Scenario], index: SearchIndex, planner: Planner
) -> None:
    """Reject weak candidates before combining their ranks."""
    fridge = planner.plan(["open the fridge"], SHOT_OPEN, trace=True)
    assert ["GAP"] == fridge.path
    assert fridge.trace is not None
    (retrieval,) = fridge.trace["retrieval"]
    assert retrieval["best_keyword"] > 0  # "open" matches something...
    assert 0 == retrieval["accepted"]  # ...but too weakly to be a candidate

    # A good request becomes a gap once the raw thresholds are out of reach.
    strict = Planner(library, index, replace(KEYWORD_ONLY, min_keyword=50.0))
    assert ["GAP"] == strict.plan(["compare two versions"], SHOT_OPEN).path
    picky = Planner(library, index, replace(KEYWORD_ONLY, min_coverage=1.0))
    assert ["GAP"] == picky.plan(["check its status"], SHOT_OPEN, trace=True).path


def test_pins_filter_steps(planner: Planner) -> None:
    """Exclude actions that would violate a pin."""
    # Scope "all" on the version list: picking a version acts inside it.
    # wanna-split: ignore[WS201]  # each pin setup belongs beside its assertions
    pinned = replace(
        SHOT_OPEN,
        visible=SHOT_OPEN.visible | {"version_list"},
        pins=frozenset({Pin(Target("version_list"))}),
    )
    result = planner.plan(["add a note to version v003"], pinned, trace=True)
    assert all(
        s.step is None
        or s.step.action_target is None
        or s.step.action_target.widget != "version_list"
        for s in result.steps
    )
    # The curated fill is blocked too, so the missing selection becomes a gap.
    assert "GAP" == result.path[0]
    assert {Fact.of("selected", version="*")} == result.steps[0].facts
    assert result.steps[0].pins == pinned.pins

    blocked = planner.plan(["pick version v003"], pinned, trace=True)
    assert "review_version/pick-version" not in blocked.path
    assert blocked.trace is not None
    statuses = {c["unit"]: c for e in blocked.trace["expansions"] for c in e["candidates"]}
    assert "pinned" == statuses["step:review_version/pick-version"]["status"]
    assert "version_list" in statuses["step:review_version/pick-version"]["pin_reasons"][0]

    # A pinned widget the step doesn't need is left alone instead of blocking the step: the
    # note steps don't touch the hidden version list, only the blocked fill would show it.
    hidden = replace(SHOT_OPEN, pins=frozenset({Pin(Target("version_list"), PinScope.LAYOUT)}))
    assert [
        "GAP",
        "add_note/open-notes",
        "add_note/write-note",
        "add_note/send-note",
    ] == planner.plan(["add a note to version v003"], hidden).path

    # Scope "layout" on the shot list: quick play would collapse it.
    layout = replace(SHOT_OPEN, pins=frozenset({Pin(Target("shot_list"), PinScope.LAYOUT)}))
    assert ["quick_play/play-latest"] == planner.plan(["play the latest version"], SHOT_OPEN).path
    assert "quick_play/play-latest" not in planner.plan(["play the latest version"], layout).path


# wanna-split: ignore[WS201]  # the assertions are the test
def test_trace_is_json_serializable(planner: Planner) -> None:
    """Keep ranking traces serializable for host inspection."""
    result = planner.plan(["pick the project", "open shot sh0040"], START, trace=True)
    restored = json.loads(result.trace_json())
    assert 1 == restored["version"]
    assert ["pick the project", "open shot sh0040"] == restored["intents"]
    assert restored["chosen"]["path"] == result.path
    assert restored["config"]["weights"]["keyword"] == pytest.approx(1 / 3)
    assert restored["meaning"]["enabled"] is False
    assert {"query_embedding_ms", "ranking_ms"} <= set(restored["timing"])
    assert 2 == len(restored["retrieval"])
    assert [] == restored["expansions"][0]["parent"]
    candidates = [c for c in restored["expansions"][0]["candidates"] if c["unit"] != "gap"]
    assert candidates
    row = candidates[0]
    assert {
        "keyword",
        "coverage",
        "meaning",
        "ui_changes",
        "ui_steps",
        "followed",
    } == set(row["raw"])
    assert {"keyword", "ui", "followed"} == set(row["ranks"])
    assert {"base", "adjust", "fused", "path", "norm"} <= set(row)
    assert "gap" == restored["expansions"][0]["candidates"][-1]["unit"]

    with pytest.raises(ValueError):
        planner.plan(["x"], START).trace_json()


def test_ai_judge_only_when_close(library: dict[str, Scenario], index: SearchIndex) -> None:
    """Consult the judge only for close candidates."""
    # "open the versions tab" ties exactly: review_version and compare_versions share the step.
    plain = Planner(library, index, KEYWORD_ONLY).plan(["open the versions tab"], SHOT_OPEN)
    assert ["compare_versions/open-versions"] == plain.path

    def longest(intent: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
        return sorted(range(len(candidates)), key=lambda i: -len(candidates[i]))

    reasoner = FakeReasoner(ranker=longest)
    judged = Planner(library, index, KEYWORD_ONLY, itemizer=reasoner, judge=reasoner)
    result = judged.plan(["open the versions tab"], SHOT_OPEN, trace=True)
    assert [("judge", "open the versions tab")] == reasoner.calls
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "review_version/open-versions" == result.path[0]
    assert 4 == len(result.path)  # the judge preferred the whole scenario
    assert result.trace is not None and result.trace["judge_calls"] == 1

    reasoner.calls.clear()
    judged.plan(["compare two versions"], SHOT_OPEN)  # clear winner: no AI call
    assert [] == reasoner.calls

    off = Planner(library, index, KEYWORD_ONLY.with_weights(judge=0), judge=reasoner)
    off.plan(["open the versions tab"], SHOT_OPEN)
    assert [] == reasoner.calls


def test_plan_request_itemizes_with_reasoner(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Use the configured itemizer before matching a compound request."""
    reasoner = FakeReasoner()
    planner = Planner(library, index, KEYWORD_ONLY, itemizer=reasoner, judge=reasoner)
    result = planner.plan_request("write a note then send it", SHOT_OPEN)
    assert ("write a note", "send it") == result.intents
    assert ("itemize", "write a note then send it") == reasoner.calls[0]

    with pytest.raises(ValueError):
        Planner(library, index, KEYWORD_ONLY).plan_request("x", SHOT_OPEN)

    assert plan(["write a note"], SHOT_OPEN, library, index, KEYWORD_ONLY).path


def test_rrf_fusion(library: dict[str, Scenario], index: SearchIndex) -> None:
    """Preserve the version review sequence under reciprocal rank fusion."""
    config = replace(KEYWORD_ONLY, fusion=Fusion.RRF)
    result = Planner(library, index, config).plan(
        ["pick version v003", "check its status", "play it"], SHOT_OPEN, trace=True
    )
    assert [
        "review_version/pick-version",
        "review_version/read-status",
        "review_version/play-version",
    ] == result.path
    assert result.trace is not None
    best = max(
        (c for c in result.trace["expansions"][0]["candidates"] if c["unit"] != "gap"),
        key=lambda c: c["base"],
    )
    assert best["base"] <= 1.0


# --------------------------------------------------------------------------- config


def test_config_files(tmp_path: Path) -> None:
    """Load ranking weights and thresholds from YAML and TOML."""
    (tmp_path / "r.yaml").write_text(
        "fusion: rrf\nbeam_width: 2\nweights: {keyword: 2, ui: 0}\n", encoding="utf-8"
    )
    (tmp_path / "r.toml").write_text(
        'min_keyword = 1.0\npin_content_facts = ["selected", "status"]\n[weights]\nmeaning = 0.5\n',
        encoding="utf-8",
    )
    yaml_config = RankingConfig.load(tmp_path / "r.yaml")
    assert yaml_config.fusion is Fusion.RRF and yaml_config.beam_width == 2
    assert yaml_config.weights == FactorWeights(keyword=2.0, ui=0.0)
    toml_config = RankingConfig.load(tmp_path / "r.toml")
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert 1.0 == toml_config.min_keyword
    assert ("selected", "status") == toml_config.pin_content_facts
    assert 0.5 == toml_config.weights.meaning
    assert RankingConfig.from_mapping(toml_config.to_dict()) == toml_config
    json.dumps(RankingConfig().to_dict())

    (tmp_path / "bad.yaml").write_text("beam_wdth: 3\n", encoding="utf-8")

    with pytest.raises(ValueError, match="beam_wdth"):
        RankingConfig.load(tmp_path / "bad.yaml")

    with pytest.raises(ValueError, match="unknown weight"):
        RankingConfig.from_mapping({"weights": {"vibes": 1}})

    with pytest.raises(ValueError):
        RankingConfig(beam_width=0)


# --------------------------------------------------------------------------- meaning degrades


def test_meaning_factor_degrades_gracefully(library: dict[str, Scenario], tmp_path: Path) -> None:
    """Keep ranking usable when semantic matching is unavailable."""
    index = SearchIndex.build(library)
    index.embeddings = np.zeros((len(index.docs), 4), dtype=np.float32)
    index.embedder = Embedder("no-such-org/no-such-model", cache_dir=tmp_path)
    planner = Planner(library, index, RankingConfig())  # meaning requested

    with pytest.warns(RuntimeWarning, match="continues without it"):
        result = planner.plan(["compare two versions"], SHOT_OPEN, trace=True)

    assert ["compare_versions/open-versions", "compare_versions/pick-pair"] == result.path
    assert result.trace is not None
    assert {"enabled": False, "note": "embedding model unavailable"} == result.trace["meaning"]
    assert index.embedder.failure

    # An index built without embeddings just runs keyword-only.
    plain = Planner(library, SearchIndex.build(library), RankingConfig())
    traced = plain.plan(["compare two versions"], SHOT_OPEN, trace=True)
    assert traced.trace is not None
    assert "index has no embeddings" == traced.trace["meaning"]["note"]


# --------------------------------------------------------------------------- performance


def _median_ms(
    planner: Planner, intents: list[str], state: ObservedState, *, trace: bool = False
) -> float:
    planner.plan(intents, state, trace=trace)  # warm up
    runs = []

    for _ in range(20):
        start = time.perf_counter()
        planner.plan(intents, state, trace=trace)
        runs.append((time.perf_counter() - start) * 1000)

    return statistics.median(runs)


def test_ranking_under_50ms(planner: Planner) -> None:
    """Check the local ranking latency budget."""
    intents = ["pick version v003", "check its status", "play it", "write a note", "send it"]
    plain = _median_ms(planner, intents, SHOT_OPEN)
    traced = _median_ms(planner, intents, SHOT_OPEN, trace=True)
    print(f"\nranking (keyword only, 5 intents): {plain:.2f} ms, with trace {traced:.2f} ms")
    assert plain < 50
    assert traced < 50


def test_default_fused_weights_sum_to_one() -> None:
    """Keep default factor weights normalized."""
    w = FactorWeights()
    assert w.keyword + w.meaning + w.ui + w.followed == pytest.approx(1.0)


def test_ai_jobs_are_replaceable_separately(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Hosts can supply either plugin, both, or neither."""

    def longest(intent: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
        return sorted(range(len(candidates)), key=lambda i: -len(candidates[i]))

    splitter = FakeReasoner(itemized={"go": ["open the versions tab"]})
    tiebreaker = FakeReasoner(ranker=longest)
    planner = Planner(library, index, KEYWORD_ONLY, itemizer=splitter, judge=tiebreaker)
    result = planner.plan_request("go", SHOT_OPEN)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["itemize"] == [c[0] for c in splitter.calls]  # the splitter is never asked to judge
    assert ["judge"] == [c[0] for c in tiebreaker.calls]  # and the judge never splits
    assert 4 == len(result.path)

    only_splitter = Planner(library, index, KEYWORD_ONLY, itemizer=FakeReasoner())
    # No judge: the local ranking settles the tie.
    result = only_splitter.plan_request("open the versions tab", SHOT_OPEN)
    assert ["compare_versions/open-versions"] == result.path

    only_judge = Planner(library, index, KEYWORD_ONLY, judge=tiebreaker)

    with pytest.raises(ValueError, match="itemizer"):
        only_judge.plan_request("go", SHOT_OPEN)

    plan = only_judge.plan(["open the versions tab"], SHOT_OPEN)
    assert "review_version/open-versions" == plan.path[0]
