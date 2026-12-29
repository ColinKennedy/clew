"""Offline host diagnostics for actions excluded before rank fusion."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from checks import present, record, records
from clew import (
    Fact,
    Pin,
    Planner,
    PlanTools,
    PlanTracker,
    RankingConfig,
    Scenario,
    SearchIndex,
    Step,
    Target,
)
from clew._route_issues import route_issues
from clew.loader import load_library
from clew.planning import Rejection
from clew.session import Session
from fakes import FakeDriver
from test_phrases import PICK, PLAY, SCREEN, planner, resolve
from test_plan_review import INTENTS, SCENARIOS, START, make_planner

OPEN = INTENTS[0]


def _ranked(library: dict[str, Scenario]) -> Planner:
    return make_planner(
        library,
        SearchIndex.build(library),
        itemizer=SimpleNamespace(itemize=lambda text: [text]),
    )


@pytest.mark.parametrize("trace", [True, False])
def test_pins_do_not_turn_an_open_request_into_a_render(trace: bool) -> None:
    """Prevent locks from redirecting an open request to a render."""
    search = _ranked(load_library(SCENARIOS))
    assert "open_shot/open-shot" == search.plan_request(OPEN, START).path[-1]

    for widgets, blocked in [
        (["shot_list"], "shot_list"),
        (["project_picker", "shot_list", "shot_detail"], "project_picker"),
    ]:
        state = replace(START, pins=frozenset(Pin(Target(widget)) for widget in widgets))
        plan = search.plan_request(OPEN, state, trace=trace)
        assert ["GAP"] == plan.path
        (issue,) = route_issues(plan)
        assert "blocked_by_pin" == issue["code"]
        assert "ask_user" == issue["next"]
        assert {"target": blocked, "scope": "all"} == issue["pin"]

        if blocked == "shot_list":
            assert {"widget": "shot_list", "element": "filter"} == issue["target"]
            assert "open_shot/filter-shots" == issue["ref"]

        if trace and blocked == "shot_list":
            assert any(
                row["unit"] == "scenario:render_shot" and row["status"] == "goal_mismatch"
                for row in present(plan.trace)["expansions"][0]["candidates"]
            )

    pinned = replace(
        START, pins=frozenset({Pin(Target("shot_list"))}), selection={"shot": "sh0040"}
    )
    render = search.plan_request("render the shot on the farm", pinned)
    assert "render_shot/submit-render" in render.path
    assert not route_issues(render)


def test_a_different_surface_can_still_provide_the_same_result() -> None:
    """Accept an alternative control that produces the requested result."""
    library = load_library(SCENARIOS)
    alternate = replace(
        library["open_shot"].step("open-shot"),
        action="the user chooses the shot",
        action_target=Target("browser", "row[<shot>]"),
        changes=(),
    )
    library["alt"] = Scenario("Alternate shot route", (alternate,))
    state = replace(
        START,
        pins=frozenset(
            {
                Pin(Target("shot_list", "filter")),
                Pin(Target("shot_list", "row")),
            }
        ),
    )
    plan = _ranked(library).plan_request(OPEN, state)
    assert ["alt/open-shot"] == plan.path
    assert not route_issues(plan)


def _pick_only_planner() -> Planner:
    """Plan over a single step that opens one shot."""
    fixed = Step(
        "pick",
        action="Open shot sh0040",
        action_target=Target("shot_list", "row[sh0040]"),
        results_in=frozenset({Fact.of("selected", shot="sh0040")}),
    )
    library = {"only": Scenario("Open shot", (fixed,))}
    search = Planner(
        library,
        SearchIndex.build(library),
        RankingConfig(min_keyword=0, min_coverage=0, use_meaning=False),
    )

    return search


def test_false_pin_reasons_are_not_reported_as_actual_locks() -> None:
    """Avoid attributing a refusal to a lock that does not apply."""
    search = _pick_only_planner()
    state = replace(START, pins=frozenset({Pin(Target("shot_list"))}))
    matching = ["open shot sh0040"]
    assert "blocked_by_pin" == route_issues(search.plan(matching, state))[0]["code"]

    for plan in (
        search.plan(["open shot sh0050"], state),
        search.plan(matching, state, ran=["only/pick"]),
        search.plan(matching, state, rejections=[Rejection("only/pick")]),
    ):
        # wanna-split: ignore[WS204]  # these assertions are the test
        assert ["GAP"] == plan.path
        assert "pin" not in (plan.handoff or {})
        assert route_issues(plan)[0]["code"] != "blocked_by_pin"


@pytest.mark.parametrize("source", ["host.widgets.Player", "qml:src/Player.qml#music"])
def test_phrase_handoff_identifies_only_the_conflicting_control(source: str) -> None:
    """Identify the exact conflicting control in a phrase handoff."""
    play = replace(PLAY, action_target=Target("music", "play", source))
    search = planner(PICK, play, check=resolve)
    state = replace(SCREEN, pins=frozenset({Pin(Target("music", "play")), Pin(Target("other"))}))
    plan = search.plan_request("open song Ab3 then play the preview", state)
    assert ["GAP"] == plan.path
    (issue,) = route_issues(plan)
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert {"target": "music/play", "scope": "all"} == issue["pin"]
    assert {"widget": "music", "element": "play", "source": source} == issue["target"]
    assert "music/play" == issue["ref"]
    assert 2 == len(record(plan.handoff)["pins"])


def test_unrelated_pin_is_not_the_reason_for_a_miss_or_unverified_route() -> None:
    """Exclude unrelated locks from explanations of failed searches."""
    state = replace(START, pins=frozenset({Pin(Target("unrelated"))}))
    search = _ranked(load_library(SCENARIOS))
    assert "open_shot/open-shot" == search.plan_request(OPEN, state).path[-1]
    miss = search.plan_request("reticulate the splines", state)
    uncertain = planner(replace(PLAY, requires=frozenset({Fact.of("signed_in")}))).plan_request(
        "play the selected song", state
    )

    for plan, code, action in (
        (miss, "no_match", "host_fallback"),
        (uncertain, "unverified_route", "observe"),
    ):
        (issue,) = route_issues(plan)
        assert issue["code"] == code and issue["next"] == action
        assert "pin" not in issue and "target" not in issue


def test_host_sees_why_the_route_stopped_without_parsing_a_trace() -> None:
    """Expose the reason for stopping directly in the host response."""
    driver = FakeDriver(replace(START, pins=frozenset({Pin(Target("shot_list"))})))
    search = _ranked(load_library(SCENARIOS))
    tools = PlanTools(Session(search, PlanTracker(driver), SimpleNamespace()))
    result = tools.propose_plan(OPEN)
    assert result["issues"] == tools.show_plan()["issues"] == tools.plan_status()["issues"]
    assert "blocked_by_pin" == records(result["issues"])[0]["code"]
    guidance = records(result["issues"])[0]["guidance"]
    assert "unpin" in guidance and "your own tools" not in guidance
    assert not driver.executed
