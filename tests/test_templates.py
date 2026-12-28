"""Duplicate detection for authored steps and chunks."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from itertools import permutations
from pathlib import Path

import pytest

from clew.binding import bind_step
from clew.config import Fusion, RankingConfig
from clew.index import SearchIndex
from clew.loader import load_scenario
from clew.model import (
    Chunk,
    Fact,
    ObservedState,
    Placement,
    Scenario,
    Step,
    Target,
    WidgetChange,
    WidgetChangeKind,
)
from clew.planning import Planner
from clew.ranking import Library, fuse
from fakes import FakeReasoner

SHOW = WidgetChange(WidgetChangeKind.SHOW, "progress/<task-1>", "tasks/<task-1>")
GO = Step(
    id="go",
    requires=frozenset({Fact.of("selected", task="<task-1>")}),
    results_in=frozenset({Fact.of("started", task="<task-1>")}),
    action="Click Go for <task-1>",
    look="Look at progress for <task-1>",
    action_target=Target("tasks", "go/<task-1>"),
    explanation_target=Target("progress", "<task-1>"),
    action_tip="Start <task-1>",
    explanation_tip="Check progress for <task-1>",
    changes=(SHOW,),
)


def test_slot_names_can_differ_in_both_gherkin_and_layout_fields() -> None:
    """Match renamed slots consistently across scenario text and layout."""
    renamed = replace(bind_step(GO, {"task-1": "<task-2>"}), id="other")
    library = Library({"tasks": Scenario("Start tasks", (GO, renamed))})
    assert library.template("tasks", ("go",)) is library.template("tasks", ("other",))


def _write_renamed_copy(source: Path, directory: Path) -> None:
    """Write ``source`` to ``directory`` as ``copy`` with a renamed slot and step."""
    for suffix in (".feature", ".layout.yaml"):
        text = source.with_suffix(suffix).read_text(encoding="utf-8")
        text = text.replace("compare_versions.feature", "copy.feature")
        text = text.replace("<shot>", "<task-2>").replace("| shot ", "| task-2 ")
        text = text.replace("open-versions", "another-id")
        (directory / f"copy{suffix}").write_text(text, encoding="utf-8")


def test_loaded_steps_share_a_template_before_binding(tmp_path: Path) -> None:
    """Identify shared templates before binding example values."""
    source = Path(__file__).parent / "fixtures/ranking/scenarios/compare_versions"
    first = load_scenario(source.with_suffix(".feature"))

    _write_renamed_copy(source, tmp_path)
    second = load_scenario(tmp_path / "copy.feature")
    library = Library({"original": first, "copy": second})
    assert library.template("original", ("open-versions",)) is library.template(
        "copy", ("another-id",)
    )
    assert second.steps[0].requires == frozenset({Fact.of("selected", shot="<task-2>")})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("requires", frozenset({Fact.of("focused", task="<task-1>")})),
        ("requires", frozenset({Fact.of("selected", item="<task-1>")})),
        ("requires", frozenset({Fact.of("selected", task="A")})),
        ("results_in", frozenset({Fact.of("queued", task="<task-1>")})),
        ("results_in", frozenset({Fact.of("started", item="<task-1>")})),
        ("results_in", frozenset({Fact.of("started", task="A")})),
        ("action", "Click Queue for <task-1>"),
        ("look", "Look at elapsed time for <task-1>"),
        ("action_target", Target("toolbar", "go/<task-1>")),
        ("action_target", Target("tasks", "queue/<task-1>")),
        ("explanation_target", Target("summary", "<task-1>")),
        ("explanation_target", Target("progress", "elapsed/<task-1>")),
        ("changes", (replace(SHOW, kind=WidgetChangeKind.HIDE),)),
        ("changes", (replace(SHOW, widget="history/<task-1>"),)),
        ("changes", (replace(SHOW, next_to="summary"),)),
        ("placements", (Placement("progress", "summary"),)),
        ("user_input", True),
        ("allow_moves", True),
        ("slots", frozenset({"extra"})),
    ],
    ids=[
        "requirement-name",
        "requirement-argument",
        "requirement-value",
        "result-name",
        "result-argument",
        "result-value",
        "action",
        "look",
        "action-widget",
        "action-element",
        "explanation-widget",
        "explanation-element",
        "change-kind",
        "change-widget",
        "placement-hint",
        "runtime-placement",
        "user-input",
        "allow-moves",
        "additional-slot",
    ],
)
def test_each_step_field_can_make_a_template_unique(field: str, value: object) -> None:
    """Distinguish templates when a significant step field changes."""
    if field in {"requires", "results_in"}:
        assert isinstance(value, frozenset) and all(isinstance(item, Fact) for item in value)
        variant = replace(
            GO,
            id="variant",
            requires=value if field == "requires" else GO.requires,
            results_in=value if field == "results_in" else GO.results_in,
        )
    elif field == "slots":
        assert isinstance(value, frozenset) and all(isinstance(item, str) for item in value)
        variant = replace(GO, id="variant", slots=value)
    elif field in {"action", "look"}:
        assert isinstance(value, str)
        variant = replace(
            GO,
            id="variant",
            action=value if field == "action" else GO.action,
            look=value if field == "look" else GO.look,
        )
    elif field in {"action_target", "explanation_target"}:
        assert isinstance(value, Target)
        variant = replace(
            GO,
            id="variant",
            action_target=value if field == "action_target" else GO.action_target,
            explanation_target=value if field == "explanation_target" else GO.explanation_target,
        )
    elif field == "changes":
        assert isinstance(value, tuple) and all(isinstance(item, WidgetChange) for item in value)
        variant = replace(GO, id="variant", changes=value)
    elif field == "placements":
        assert isinstance(value, tuple) and all(isinstance(item, Placement) for item in value)
        variant = replace(GO, id="variant", placements=value)
    else:
        assert field in {"user_input", "allow_moves"} and isinstance(value, bool)
        variant = replace(
            GO,
            id="variant",
            user_input=value if field == "user_input" else GO.user_input,
            allow_moves=value if field == "allow_moves" else GO.allow_moves,
        )

    scenario = Scenario("Start tasks", (GO, variant))
    library = Library({"tasks": scenario})
    assert library.template("tasks", ("go",)) is not library.template("tasks", ("variant",))


@pytest.mark.parametrize("field", ["action_tip", "explanation_tip"])
def test_tips_and_tip_only_slots_do_not_change_template(field: str) -> None:
    """Ignore tips and their private slots when comparing templates."""
    variant = replace(
        GO,
        id="variant",
        slots=frozenset({"hint"}),
        action_tip="Hint <hint>" if field == "action_tip" else GO.action_tip,
        explanation_tip="Hint <hint>" if field == "explanation_tip" else GO.explanation_tip,
    )
    library = Library({"tasks": Scenario("Start tasks", (GO, variant))})
    assert library.template("tasks", ("go",)) is library.template("tasks", ("variant",))
    assert "Hint <hint>" == getattr(library.steps["tasks", "variant"], field)


def test_repeated_slot_and_distinct_slots_are_different_steps() -> None:
    """Distinguish a reused slot from two independent slots."""
    other = replace(GO, id="other", results_in=frozenset({Fact.of("started", task="<task-2>")}))
    library = Library({"tasks": Scenario("Start tasks", (GO, other))})
    assert library.template("tasks", ("go",)) is not library.template("tasks", ("other",))


@pytest.mark.parametrize("slots", list(permutations(("<a>", "<b>", "<c>"))))
def test_step_template_matches_every_consistent_slot_renaming(slots: tuple[str, ...]) -> None:
    """Treat consistent slot renamings as the same step template."""
    transfer = Step(
        id="transfer",
        requires=frozenset({Fact.of("selected", task="<a>"), Fact.of("ready", task="<b>")}),
        action="Copy <a> to <b>",
        action_target=Target("tasks", "<c>"),
        results_in=frozenset({Fact.of("copied", source="<a>", destination="<b>", owner="<c>")}),
    )
    renamed = replace(bind_step(transfer, dict(zip("abc", slots, strict=True))), id="other")
    library = Library({"tasks": Scenario("Copy tasks", (transfer, renamed))})
    assert library.template("tasks", ("transfer",)) is library.template("tasks", ("other",))


def test_widget_change_order_is_preserved() -> None:
    """Preserve the order of widget changes in template comparisons."""
    hide = WidgetChange(WidgetChangeKind.HIDE, SHOW.widget)
    first = replace(GO, changes=(SHOW, hide))
    second = replace(GO, id="other", changes=(hide, SHOW))
    library = Library({"tasks": Scenario("Start tasks", (first, second))})
    assert library.template("tasks", ("go",)) is not library.template("tasks", ("other",))


def _linked_steps(slot: str, suffix: str) -> tuple[Step, ...]:
    """Build a select-then-go pair, altered in the way that ``suffix`` names."""
    select = Step(id="select", results_in=frozenset({Fact.of("selected", task=slot)}))
    go = Step(id="go", requires=frozenset({Fact.of("selected", task=slot)}), action="Click Go")
    steps: tuple[Step, ...] = (select, go)

    if suffix == "different-slot":
        steps = (select, replace(go, requires=frozenset({Fact.of("selected", task="<third>")})))
    elif suffix == "reordered":
        steps = (go, select)
    elif suffix == "longer":
        steps = (*steps, Step(id="wait", action="Wait"))
    elif suffix == "different-step":
        steps = (select, replace(go, action="Click Queue"))

    return steps


@pytest.mark.parametrize(
    ("variant", "duplicates"),
    [
        ("renamed", True),
        ("different-slot", False),
        ("reordered", False),
        ("longer", False),
        ("different-step", False),
    ],
)
def test_chunk_templates_preserve_order_and_slot_links(variant: str, duplicates: bool) -> None:
    """Keep step order and cross-step slot relationships in chunks."""

    def scenario(slot: str, suffix: str) -> Scenario:
        steps = _linked_steps(slot, suffix)

        return Scenario(suffix, steps, (Chunk(suffix, tuple(step.id for step in steps)),))

    first = scenario("<task-1>", "original")
    second = scenario("<task-2>", variant)
    library = Library({"first": first, "second": second})
    same = library.template("first", first.chunks[0].step_ids) is library.template(
        "second", second.chunks[0].step_ids
    )
    assert same is duplicates


@pytest.mark.parametrize("slots", list(permutations(("<a>", "<b>", "<c>"))))
@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_chunk_template_matches_only_the_original_step_order(
    order: tuple[int, ...], slots: tuple[str, ...]
) -> None:
    """Reject reordered steps when matching a chunk template."""
    steps = (
        Step(id="select", results_in=frozenset({Fact.of("selected", task="<a>")})),
        Step(
            id="copy",
            action="Copy <a> to <b>",
            requires=frozenset({Fact.of("selected", task="<a>")}),
            results_in=frozenset({Fact.of("copied", task="<b>")}),
        ),
        Step(
            id="assign",
            action="Assign <b> to <c>",
            requires=frozenset({Fact.of("copied", task="<b>")}),
        ),
    )
    bindings = dict(zip("abc", slots, strict=True))
    reordered = tuple(bind_step(steps[i], bindings) for i in order)
    first = Scenario("Original", steps, (Chunk("original", tuple(s.id for s in steps)),))
    second = Scenario("Variant", reordered, (Chunk("variant", tuple(s.id for s in reordered)),))
    library = Library({"first": first, "second": second})
    same = library.template("first", first.chunks[0].step_ids) is library.template(
        "second", second.chunks[0].step_ids
    )
    assert same == (order == (0, 1, 2))


def test_unordered_facts_preserve_slot_relationships() -> None:
    """Preserve slot links while comparing unordered facts."""

    def step(step_id: str, links: tuple[tuple[str, str], ...]) -> Step:
        return Step(
            id=step_id,
            requires=frozenset(
                Fact.of("link", source=f"<{source}>", target=f"<{target}>")
                for source, target in links
            ),
        )

    cycle = step("cycle", (("a", "b"), ("b", "c"), ("c", "d"), ("d", "a")))
    renamed = step("renamed", (("z", "w"), ("y", "x"), ("w", "y"), ("x", "z")))
    pairs = step("pairs", (("a", "b"), ("b", "a"), ("c", "d"), ("d", "c")))
    library = Library({"graph": Scenario("Links", (cycle, renamed, pairs))})
    template = library.template("graph", ("cycle",))
    assert library.template("graph", ("renamed",)) is template
    assert library.template("graph", ("pairs",)) is not template


@pytest.mark.parametrize("distinct_choice", [False, True])
def test_judge_sees_each_template_once(distinct_choice: bool) -> None:
    """Send one representative of each template to the judge."""
    library = {
        f"scenario-{i}": Scenario("Click Go", (Step(id=f"go-{i}", action="Click Go"),))
        for i in range(5)
    }
    library["other"] = Scenario("Open report", (Step(id="report", action="Open report"),))

    if distinct_choice:
        variant = Step(id="go", action="Click Go", results_in=frozenset({Fact.of("queued")}))
        library["variant"] = Scenario("Click Go", (variant,))

    def ranker(intent: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
        assert 2 == len(candidates)
        assert {frozenset(), variant.results_in} == {run[0].results_in for run in candidates}

        return list(range(len(candidates)))

    reasoner = FakeReasoner(ranker=ranker)
    config = RankingConfig(use_meaning=False, min_keyword=0.01, judge_margin=10)
    result = Planner(library, SearchIndex.build(library), config, judge=reasoner).plan(
        ["click go"], ObservedState()
    )
    assert result.path != ["GAP"]
    assert reasoner.calls == ([("judge", "click go")] if distinct_choice else [])


def test_duplicate_templates_share_retrieval_slots() -> None:
    """Share retrieval capacity between identical templates."""
    scenarios = {
        f"copy-{i}": Scenario("Click Go", (Step(id="go", action="Click Go"),)) for i in range(5)
    }
    other = Step(id="launch", action="Click Go", action_target=Target("other"))
    scenarios["variant"] = Scenario("Variant", (other,))
    config = RankingConfig(use_meaning=False, min_keyword=0.01, retrieve_top_k=2)
    result = Planner(scenarios, SearchIndex.build(scenarios), config).plan(
        ["click go"], ObservedState(), trace=True
    )

    assert result.trace is not None
    rows = result.trace["expansions"][0]["candidates"]
    assert {row["scenario"] for row in rows if "scenario" in row} == set(scenarios)
    copies = {row["template_group"] for row in rows if row.get("scenario", "").startswith("copy-")}
    assert 1 == len(copies)
    variant = next(row["template_group"] for row in rows if row.get("scenario") == "variant")
    assert variant not in copies


def test_duplicates_do_not_displace_competing_factor_ranks() -> None:
    """Prevent duplicates from crowding competing candidates out of rankings."""
    values = [{"keyword": score} for score in (0.9, 0.9, 0.9, 0.8, 0.7)]
    config = RankingConfig(fusion=Fusion.RRF)
    scores, ranks = fuse(values, ["keyword"], config, templates=["A", "A", "A", "B", "A"])
    assert ranks == [{"keyword": rank} for rank in (1, 1, 1, 2, 3)]

    distinct_scores, _ = fuse([values[0], values[3]], ["keyword"], config)
    assert scores[:3] == [distinct_scores[0]] * 3
    assert scores[3] == distinct_scores[1]


def test_retrieval_keeps_the_occurrence_that_continues_the_current_route() -> None:
    """Prefer the matching occurrence that continues the current route."""
    # wanna-split: ignore[WS201]  # the duplicates and retrieval limit set up the assertion
    prep = Step(id="prepare", action="Prepare task")
    go = Step(id="go", action="Click Go")
    scenarios = {f"copy-{i}": Scenario("Launch", (prep, go)) for i in reversed(range(5))}
    config = RankingConfig(use_meaning=False, min_keyword=0.01, retrieve_top_k=1)
    planner = Planner(scenarios, SearchIndex.build(scenarios), config)

    assert ["copy-0/go"] == planner.plan(["click go"], ObservedState()).path
    continued = planner.plan(["click go"], ObservedState(), previous=("copy-4", "prepare"))
    assert ["copy-4/go"] == continued.path
