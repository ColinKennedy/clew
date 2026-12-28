"""Opt-in ranking signals must leave the default plan alone."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from checks import present, record
from clew.config import DEFAULT_CATEGORIES, EXPERIMENTAL_CATEGORIES, RankingConfig, weight_grid
from clew.evaluation import Case, evaluate, ranker_weight_effects, sweep
from clew.index import SearchIndex
from clew.model import Chunk, Fact, ObservedState, Scenario, Step, WidgetChange, WidgetChangeKind
from clew.plan_tools import PlanTools
from clew.planning import Planner
from clew.session import Session
from clew.tracking import PlanTracker
from fakes import FakeDriver


@pytest.mark.parametrize("bad", [None, [], "ui", [1], ["keyword", "keyword"], ["nonsense"]])
def test_invalid_categories_fail_at_load(bad: str | list[int] | list[str] | None) -> None:
    """Reject unknown ranking categories while loading configuration."""
    with pytest.raises(ValueError, match="categories"):
        RankingConfig.from_mapping({"categories": bad})


@pytest.mark.parametrize("bad", [-1, True, "0.5", float("inf"), float("nan")])
def test_invalid_category_weights(bad: int | bool | str | float) -> None:
    """Reject invalid weights before using a ranking category."""
    with pytest.raises(ValueError, match="finite"):
        RankingConfig.from_mapping({"weights": {"selection_continuity": bad}})


def test_each_opt_in_is_measured_against_the_screen_before_its_step() -> None:
    """Measure each optional category against its step's starting screen."""
    selected = Fact.of("selected", shot="A")
    step = Step(
        "next",
        action="Select another shot",
        requires=frozenset({selected, Fact.of("login"), Fact.of("finished")}),
        results_in=frozenset({Fact.of("selected", shot="B")}),
        changes=(WidgetChange(WidgetChangeKind.HIDE, "notes"),),
    )
    library = {
        "review": Scenario(
            "Review shots",
            (Step("first", action="Open browser"), step),
            chunks=(Chunk("pair", ("first", "next")),),
            start=frozenset({"notes"}),
        )
    }
    index = SearchIndex.build(library)
    state = ObservedState(visible=frozenset({"notes"}), facts=frozenset({selected}))
    config = RankingConfig.from_mapping(
        {
            "categories": list(EXPERIMENTAL_CATEGORIES),
            "min_keyword": 0,
            "ui_hide_cost": 6,
            "weights": {"chunk_continuity": 1.5},
        }
    )
    assert RankingConfig.from_mapping(config.to_dict()) == config
    result = Planner(library, index, config).plan(
        [present(step.action)], state, previous=("review", "first"), trace=True
    )
    row = next(
        r
        for r in present(result.trace)["expansions"][0]["candidates"]
        if r.get("step_ids") == ["next"]
    )
    assert set(row["ranks"]) == set(EXPERIMENTAL_CATEGORIES)
    assert 0.25 == row["norm"]["ui_disruption"]
    assert 0.5 == row["norm"]["selection_continuity"]
    assert 0.5 == row["norm"]["prerequisite_readiness"]
    assert 1.0 == row["norm"]["chunk_continuity"]


def test_opt_in_changes_the_winner_and_cache_matches_live() -> None:
    """Reproduce the changed winner in both cached and live ranking."""
    action = "Inspect shot"
    library = {
        key: Scenario(
            action,
            (Step("look", action=action, results_in=frozenset({Fact.of("selected", shot=shot)})),),
        )
        for key, shot in (("a", "B"), ("z", "A"))
    }
    case = Case("inspect", action, (action,), ("z/look",), ObservedState(selection={"shot": "A"}))
    index = SearchIndex.build(library)
    base = RankingConfig(min_keyword=0, use_meaning=False)
    opt = replace(base, categories=(*DEFAULT_CATEGORIES, "selection_continuity"))
    old = evaluate([case], Planner(library, index, base))
    new = evaluate([case], Planner(library, index, opt))
    assert ["a/look"] == old[0]["actual"]
    assert ["z/look"] == new[0]["actual"]

    with pytest.raises(ValueError, match="Rebuild"):
        sweep(old, [opt])

    assert [1, 0] == [row["tune"] for row in sweep(new, [base, opt])]
    only = replace(base, categories=("selection_continuity",))
    assert 1 == len(weight_grid(only))
    (point,) = ranker_weight_effects([case], library, index, only)
    assert point["share"] == point["mean_route_score"] == 1
    assert "selection_continuity" == point["factor"]


def _invalid_ranking_arguments() -> list[dict[str, object]]:
    """List `configure_ranking` arguments that the server must reject."""
    invalid: list[dict[str, object]] = [
        {},
        {"categories": []},
        {"categories": ["ui", "ui"]},
        {"categories": ["fake"]},
        {"categories": ["keyword"], "weights": {"ui": 1}},
        {"categories": ["keyword"], "weights": {"ui_preference": -1}},
        {"categories": ["meaning"]},
        {"categories": ["ui"], "ui_costs": {"hide": 2}},
        {"categories": ["ui_disruption"], "ui_costs": {"move": 1}},
    ]

    for value in (-1, 0, True, "1"):
        invalid.append({"categories": ["ui"], "weights": {"ui": value}})

    return invalid


def test_mcp_ranking_schema_validation_and_session_isolation() -> None:
    """Validate MCP ranking settings and keep them local to one session."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.types import CallToolResult

    from clew.mcp_server import register_planning

    action = "Inspect shot"
    library = {"a": Scenario(action, (Step("inspect", action=action),))}
    itemizer = SimpleNamespace(itemize=lambda request: [request])
    config = RankingConfig(min_keyword=0)
    initial = Planner(library, SearchIndex.build(library), config, itemizer=itemizer)
    session = Session(initial, PlanTracker(FakeDriver(ObservedState())), SimpleNamespace())
    tools = PlanTools(session)
    server = MCPServer(name="ranking")
    register_planning(server, tools)

    async def run() -> None:
        schema = next(
            t.input_schema for t in await server.list_tools() if t.name == "configure_ranking"
        )
        names = schema["properties"]["categories"]
        assert names["minItems"] == 1 and names["uniqueItems"]
        assert [*DEFAULT_CATEGORIES, *EXPERIMENTAL_CATEGORIES] == names["items"]["enum"]
        invalid = _invalid_ranking_arguments()

        for args in invalid:
            with pytest.raises(ToolError):
                await server.call_tool("configure_ranking", args)

            assert session.planner is initial and session.proposal is None

        categories = ["keyword", "ui_disruption", "prerequisite_readiness"]
        args = {
            "categories": categories,
            "weights": {"keyword": 2, "ui_preference": 0.8},
            "ui_costs": {"hide": 4},
        }
        result = await server.call_tool("configure_ranking", args)
        assert isinstance(result, CallToolResult)
        assert not result.is_error
        assert present(result.structured_content)["categories"] == categories
        assert 0.8 == record(present(result.structured_content)["weights"])["ui_preference"]
        assert 4 == session.planner.config.ui_hide_cost
        assert 2 == session.planner.config.weights.keyword
        assert 0.8 == session.planner.config.weights.ui_preference
        assert session.planner.itemizer is initial.itemizer
        assert session.planner.index is initial.index
        assert initial.config == config
        assert 0 == session.planner.config.min_keyword
        proposal = await server.call_tool("propose_plan", {"request": action})
        assert isinstance(proposal, CallToolResult)
        assert not proposal.is_error
        assert {*categories, "fused"} == set(present(session.proposal).plan.steps[0].scores)

        with pytest.raises(ToolError, match="before proposing"):
            await server.call_tool("configure_ranking", {"categories": ["keyword"]})

        assert session.planner.config.categories == tuple(categories)

    asyncio.run(run())
