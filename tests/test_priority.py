"""A user's folder beats shipped copies by a fixed amount that only the host can outrank."""

from __future__ import annotations

import pickle
import shutil
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from clew import (
    USER_PRIORITY,
    Fact,
    ObservedState,
    PhraseResolution,
    Pin,
    Planner,
    PlanTools,
    PlanTracker,
    RankingConfig,
    SearchIndex,
    Target,
    load_libraries,
    load_library,
)
from clew.authoring import ToolFailure
from clew.model import PinScope
from clew.planning import Plan, StepRole
from clew.plugins import GapFillResult
from clew.session import Session
from fakes import FakeDriver
from request_suite import FIXTURES as REQUESTS
from request_suite import REFUSALS, SUCCESSES, check_refusal, initial
from test_request_regressions import check_answer, resolve

SHIPPED = Path(__file__).parent / "fixtures" / "ranking" / "scenarios"
START = ObservedState(
    visible=frozenset({"project_picker", "shot_list", "chat"}),
    facts=frozenset({Fact.of("logged_in")}),
)
ACTION = ["the user double-clicks shot in the shot list"]
PHRASE = "bring up shot sh0040"
OPEN = "open_shot/open-shot"


def _rearranged(layout: str) -> str:
    """The user also wants the notes open, and the project picker left alone."""
    return layout.replace(
        "shot_detail: {next_to: shot_list}", "shot_detail: {next_to: chat}\n      notes_panel:"
    ).replace("    collapse: [project_picker]\n", "")


def _with_phrase(feature: str) -> str:
    return feature.replace(
        "    # step: open-shot\n", "    # step: open-shot\n    # example: bring up shot <shot>\n"
    )


def _save(
    folder: Path,
    *,
    layout: Callable[[str], str] = _rearranged,
    feature: Callable[[str], str] = str,
) -> Path:
    folder.mkdir(parents=True)

    # wanna-split: ignore[WS208]  # this loop is the whole helper
    for name, change in (("open_shot.feature", feature), ("open_shot.layout.yaml", layout)):
        text = (SHIPPED / name).read_text(encoding="utf-8")
        (folder / name).write_text(change(text), encoding="utf-8")

    return folder


def _planner(shipped: Path, user_folder: Path | None, **options: object) -> Planner:
    return Planner.from_paths(
        shipped, user_folder=user_folder, config=RankingConfig(use_meaning=False),
        resolve_phrase=lambda match, _state: PhraseResolution(match.values),
        **options,  # type: ignore[arg-type]
    )


def _shown(planner: Planner, state: ObservedState = START) -> set[str]:
    """Widgets that the planned open-shot step changes."""
    steps = [s.step for s in planner.plan(ACTION, state).steps if s.step]
    (step,) = [step for step in steps if step.id == "open-shot"]

    return {change.widget for change in step.changes}


@pytest.mark.parametrize("name", ["aaa", "zzz"])
def test_the_users_layout_wins_whatever_the_folder_is_called(tmp_path: Path, name: str) -> None:
    """Prefer the user's layout independently of directory naming."""
    assert {"shot_detail", "project_picker"} == _shown(_planner(SHIPPED, None))
    planner = _planner(SHIPPED, _save(tmp_path / name))
    assert {"shot_detail", "notes_panel"} == _shown(planner)


@pytest.mark.parametrize("ref", ["open_shot", OPEN])
def test_the_host_can_put_a_shipped_scenario_or_step_first(tmp_path: Path, ref: str) -> None:
    """Allow an explicit host preference for a shipped scenario or step."""
    mine = _save(tmp_path / "aaa")
    raised = _planner(SHIPPED, mine, priorities={ref: USER_PRIORITY + 1})
    assert {"shot_detail", "project_picker"} == _shown(raised)
    other = _planner(SHIPPED, mine, priorities={"open_shot/pick-project": USER_PRIORITY + 1})
    assert {"shot_detail", "notes_panel"} == _shown(other)


def test_a_copied_phrase_still_matches_and_the_host_sees_the_shipped_name(tmp_path: Path) -> None:
    """Preserve the shipped identity when matching a copied phrase."""
    shipped = tmp_path / "shipped"
    shutil.copytree(SHIPPED, shipped)
    feature = shipped / "open_shot.feature"
    feature.write_text(_with_phrase(feature.read_text(encoding="utf-8")), encoding="utf-8")
    planner = _planner(shipped, _save(tmp_path / "mine", feature=_with_phrase))
    plan = planner.plan_request(PHRASE, START)
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert plan.path == [OPEN] and plan.bindings == {"shot": "sh0040"}
    assert plan.steps[0].step is not None
    assert "notes_panel" in {change.widget for change in plan.steps[0].step.changes}


def test_a_phrase_added_by_the_user_reaches_the_shipped_step(tmp_path: Path) -> None:
    """Route a user-authored phrase to the corresponding shipped action."""
    planner = _planner(SHIPPED, _save(tmp_path / "mine", feature=_with_phrase))
    assert [OPEN] == planner.plan_request(PHRASE, START).path


def test_a_planner_with_a_user_folder_can_be_sent_to_another_process(tmp_path: Path) -> None:
    """Transfer a planner with user scenarios to another process."""
    planner = Planner.from_paths(
        SHIPPED, user_folder=_save(tmp_path / "mine"), config=RankingConfig(use_meaning=False)
    )
    copy = pickle.loads(pickle.dumps(planner))
    pinned = replace(START, pins=frozenset({Pin(Target("notes_panel"))}))

    for state in (START, pinned):
        assert copy.plan(ACTION, state) == planner.plan(ACTION, state)


def test_a_shipped_copy_hidden_from_search_does_not_take_the_users_phrase(tmp_path: Path) -> None:
    """Prevent hidden shipped copies from taking precedence over user wording."""
    shipped = tmp_path / "shipped"
    shutil.copytree(SHIPPED, shipped)
    feature = shipped / "open_shot.feature"
    text = feature.read_text(encoding="utf-8")
    feature.write_text(text.replace("Feature:", "@hide:search\nFeature:", 1), encoding="utf-8")
    planner = _planner(shipped, _save(tmp_path / "mine", feature=_with_phrase))
    assert planner.plan_request(PHRASE, START).path[-1].endswith("mine/" + OPEN)


def test_the_higher_priority_keeps_a_phrase_shared_by_different_steps(tmp_path: Path) -> None:
    """Resolve shared wording in favor of the higher-priority step."""
    shipped = tmp_path / "shipped"
    shutil.copytree(SHIPPED, shipped)
    feature = shipped / "open_shot.feature"
    feature.write_text(_with_phrase(feature.read_text(encoding="utf-8")), encoding="utf-8")

    def reworded(text: str) -> str:
        return _with_phrase(text).replace("the user double-clicks shot", "the user reveals shot")

    mine = _save(tmp_path / "mine", feature=reworded)
    assert ["mine/open_shot/open-shot"] == _planner(shipped, mine).plan_request(PHRASE, START).path
    raised = _planner(shipped, mine, priorities={"open_shot": USER_PRIORITY + 1})
    assert [OPEN] == raised.plan_request(PHRASE, START).path


def test_a_pin_brings_back_the_shipped_layout(tmp_path: Path) -> None:
    """Fall back to a compatible shipped layout when a pin blocks the preferred one."""
    planner = _planner(SHIPPED, _save(tmp_path / "mine"))
    notes = Pin(Target("notes_panel"), PinScope.LAYOUT)
    pinned = ObservedState(START.visible, pins=frozenset({notes}), facts=START.facts)
    assert {"shot_detail", "project_picker"} == _shown(planner, pinned)
    assert {"shot_detail", "notes_panel"} == _shown(planner)


def _replan_without_open(folder: Path) -> Plan:
    """Reject the open step while a copy of it is saved in the user ``folder``."""
    planner = _planner(SHIPPED, _save(folder))
    # wanna-split: ignore[WS201]  # plan, reject and replan read as one step
    plan = planner.plan(ACTION, START)
    (rejected,) = [i for i, ref in enumerate(plan.path) if ref.endswith(OPEN)]
    revised = planner.replan(plan, [rejected], START)

    return revised


@pytest.mark.parametrize("name", ["aaa", "zzz"])
def test_rejecting_a_step_also_rejects_its_copies(tmp_path: Path, name: str) -> None:
    """Extend a rejection to equivalent copies of the step."""
    revised = _replan_without_open(tmp_path / name)
    assert not {OPEN, f"{name}/{OPEN}"} & set(revised.path)
    assert {OPEN, f"{name}/{OPEN}"} == {r.ref for r in revised.rejections}


def test_the_user_cannot_change_their_priority(tmp_path: Path) -> None:
    """Keep scenario priority under host control."""
    mine = _save(tmp_path / "mine")

    for ref in ("mine/open_shot", "mine/open_shot/open-shot"):
        with pytest.raises(ValueError, match="in the user's folder"):
            _planner(SHIPPED, mine, priorities={ref: 1000})

    assert not [name for name in RankingConfig.numeric_settings() if "priority" in name]

    for settings in ({"user_priority": 1000}, {"weights": {"priority": 1000}}):
        with pytest.raises(ValueError, match="unknown"):
            RankingConfig.from_mapping(settings)

    def tagged(text: str) -> str:
        return "@priority:1000\n" + text

    locked = {"open_shot": USER_PRIORITY + 1}
    planner = _planner(SHIPPED, _save(tmp_path / "tagged", feature=tagged), priorities=locked)
    assert {"shot_detail", "project_picker"} == _shown(planner)


def test_changing_the_ranking_over_mcp_keeps_priorities(tmp_path: Path) -> None:
    """Retain source priorities when changing ranking settings over MCP."""
    class NoFill:
        def fill(self, *_: object) -> GapFillResult:
            return GapFillResult(False, "no")

    for priorities, expected in (
        ({}, {"shot_detail", "notes_panel"}),
        ({OPEN: USER_PRIORITY + 1}, {"shot_detail", "project_picker"}),
    ):
        folder = _save(tmp_path / f"mine{len(priorities)}")
        planner = _planner(SHIPPED, folder, priorities=priorities)
        session = Session(planner, PlanTracker(FakeDriver(START), library=planner.lib), NoFill())
        tools = PlanTools(session)
        tools.configure_ranking(["keyword"], {"keyword": 1.0})
        assert session.planner is not planner
        assert _shown(session.planner) == expected

        with pytest.raises(ToolFailure):
            tools.configure_ranking(["keyword"], {"keyword": 1.0, "priority": 1000.0})


def test_bad_priorities_are_reported(tmp_path: Path) -> None:
    """Explain invalid source priorities at configuration time."""
    with pytest.raises(ValueError, match="no such scenario or step"):
        _planner(SHIPPED, None, priorities={"open_shto": 1})

    with pytest.raises(ValueError, match="whole number"):
        _planner(SHIPPED, None, priorities={"open_shot": True})

    mine = _save(tmp_path / "mine")

    with pytest.raises(ValueError, match="only as user_folder"):
        load_libraries(SHIPPED, mine, user_folder=mine)


def test_the_user_folder_may_be_missing_and_keeps_a_prebuilt_index(tmp_path: Path) -> None:
    """Keep the prebuilt index usable without a user scenario directory."""
    index = SearchIndex.build(load_library(SHIPPED)).save(tmp_path / "db")
    assert not load_libraries(SHIPPED, index, user_folder=tmp_path / "none").user_scenarios
    libraries = load_libraries(SHIPPED, index, user_folder=_save(tmp_path / "mine"))
    assert {"mine/open_shot"} == libraries.user_scenarios
    assert "open_shot" in libraries.scenarios


@pytest.mark.parametrize("raised", [False, True], ids=["user", "shipped"])
def test_known_requests_are_unaffected_by_a_full_copy(tmp_path: Path, raised: bool) -> None:
    """Every frozen success and refusal, with each shipped scenario repeated by the user."""
    shipped = REQUESTS / "scenarios"
    shutil.copytree(shipped, tmp_path / "aaa")
    names = load_library(shipped) if raised else ()
    planner = Planner.from_paths(
        shipped, user_folder=tmp_path / "aaa", config=RankingConfig(use_meaning=False),
        resolve_phrase=resolve, text_slots=("body",),
        priorities=dict.fromkeys(names, USER_PRIORITY + 1),
    )

    for case in SUCCESSES:
        check_answer(planner, case)

    for case in REFUSALS:
        check_refusal(planner, case["request"], initial(case["screen"]))


@pytest.mark.parametrize("name", ["aaa", "zzz"])
def test_priority_settles_a_tie_between_different_steps(tmp_path: Path, name: str) -> None:
    """The user's step reads the same but opens the shot from another widget, so it is no copy."""

    # API-002: the helper hides this lookup from callers.
    def moved(layout: str) -> str:  # colint: ignore[API-002]
        return layout.replace("action: shot_list/row[<shot>]", "action: chat/row[<shot>]")

    mine = _save(tmp_path / name, layout=moved)

    for priorities, widget in (({}, "chat"), ({"open_shot": USER_PRIORITY + 1}, "shot_list")):
        plan = _planner(SHIPPED, mine, priorities=priorities).plan(ACTION, START)
        (step,) = [s.step for s in plan.steps if s.step and s.step.id == "open-shot"]
        assert step.action_target is not None and step.action_target.widget == widget


@pytest.mark.parametrize("pinned", [False, True])
def test_a_step_inserted_after_a_detour_uses_the_same_layout(tmp_path: Path, pinned: bool) -> None:
    """Apply the selected layout to repair steps inserted after a detour."""
    planner = _planner(SHIPPED, _save(tmp_path / "mine"))
    shot = Fact.of("selected", shot="sh0040")
    state = replace(START, facts=START.facts | {Fact.of("selected", project="ORBIT"), shot})
    plan = planner.plan(["open the versions tab of the shot"], state)
    driver = FakeDriver(state)
    tracker = PlanTracker(driver, library=planner.lib)
    progress = tracker.start(plan, {"shot": "sh0040", "project": "ORBIT"})
    # The detour: the shot is no longer selected, and the user may have pinned the notes.
    notes = Pin(Target("notes_panel"), PinScope.LAYOUT)
    driver.user(remove=[shot], pins=[notes] if pinned else None)
    tracker.tick(progress)
    inserted = next(s.planned.step for s in progress.steps if s.planned.role is StepRole.FILL)
    assert inserted is not None and inserted.id == "open-shot"
    wanted = {"shot_detail", "project_picker"} if pinned else {"shot_detail", "notes_panel"}
    assert {change.widget for change in inserted.changes} == wanted
