"""Prefer layout: save the screen a user arranged during a plan, and use it the next time."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path

import pytest

from checks import record, records
from clew import (
    USER_PRIORITY,
    Fact,
    NoRoom,
    ObservedState,
    Pin,
    PinScope,
    Placement,
    Plan,
    PlannedStep,
    Planner,
    PlanStatus,
    PlanTools,
    PlanTracker,
    RankingConfig,
    Scenario,
    SearchIndex,
    Step,
    Target,
    WidgetChange,
    WidgetChangeKind,
)
from clew.authoring import AuthoringTools, ToolFailure
from clew.planning import StepKind, StepRole
from clew.plugins import DriverError, GapFillResult
from clew.session import Session, Turn
from clew.step_layouts import StepLayoutFile
from clew.tracking import TrackerState, TrackingConfig
from fakes import FakeDriver

SHOW, HIDE, COLLAPSE = WidgetChangeKind.SHOW, WidgetChangeKind.HIDE, WidgetChangeKind.COLLAPSE
VERBS = ["choose project", "open shot", "browse versions", "watch playback", "publish review"]
PANELS = ["projects", "shot", "versions", "player", "publisher"]
START = ObservedState(visible=frozenset({"projects", "chat"}))


class Driver(FakeDriver):
    """Also moves panels, and can run out of room."""

    def __init__(self, state: ObservedState = START) -> None:
        """Start from ``state`` with room for every panel and no fault."""
        super().__init__(state)
        self.full_for: set[str] = set()
        self.user_panels: tuple[str, ...] = ()
        self.broken = False

    def execute(self, step: Step) -> None:
        """Apply the step's layout changes, placing panels as the user's screen allows."""
        if self.broken:
            raise DriverError("the app did not respond")

        shown = {c.widget for c in step.changes if c.kind is SHOW}

        if shown & self.full_for and not step.allow_moves:
            raise NoRoom("no room", self.user_panels)

        super().execute(step)

    def move(self, widget: str, beside: str) -> None:
        """Move ``widget`` next to ``beside``, as a user would."""
        self.state = replace(self.state, placed={**self.state.placed, widget: beside})


class Filler:
    """Gap filler that runs a test's action while filling."""

    def __init__(self) -> None:
        """Do nothing while filling until ``act`` is replaced."""
        self.act: Callable[[], None] = lambda: None

    def fill(self, *_: object) -> GapFillResult:
        """Run ``act`` and report success."""
        self.act()

        return GapFillResult(True)


class Run:
    """A review plan running step by step with a saved layout file."""

    def __init__(
        self,
        folder: Path,
        library: Mapping[str, Scenario] | None = None,
        *,
        state: ObservedState = START,
        only: range = range(len(VERBS)),
        priorities: Mapping[str, int] | None = None,
        **options: object,
    ) -> None:
        """Start a plan over the ``only`` steps, saving layouts in ``folder``."""
        library = library or _library()
        config = RankingConfig(use_meaning=False, min_keyword=0.0)
        self.planner = Planner(library, SearchIndex.build(library), config, priorities=priorities)
        self.driver, self.filler = Driver(state), Filler()
        self.session = Session(
            self.planner,
            PlanTracker(
                self.driver, TrackingConfig(ask_threshold=3), self.planner.lib, stepwise=True
            ),
            self.filler,
            layouts=StepLayoutFile(folder),
            **options,  # type: ignore[arg-type]
        )
        self.tools = PlanTools(self.session, response_version=1)
        steps = [library["review"].steps[i] for i in only]
        self.session.start_plan(
            Plan(
                tuple(VERBS[i] for i in only),
                tuple(
                    PlannedStep(
                        StepKind.GUIDED, StepRole.MATCH, step.action or "", (i,), "review", step
                    )
                    for i, step in enumerate(steps)
                ),
                1.0,
            )
        )

    def advance(self, times: int = 1) -> Run:
        """Advance the session ``times`` steps."""
        for _ in range(times):
            self.session.advance()

        return self

    @property
    def state(self) -> TrackerState:
        """Return the tracker state of the running plan."""
        assert self.session.state is not None

        return self.session.state

    @property
    def open(self) -> frozenset[str]:
        """List the widgets that are visible and expanded."""
        return self.driver.state.visible - self.driver.state.collapsed

    def review(self) -> dict[int, tuple[WidgetChange, ...]]:
        """Return the layout changes offered for review, by step."""
        return dict(self.session.layouts.open_review().changes)

    def save(self) -> Run:
        """Prefer every reviewed layout change."""
        found = self.review()
        self.session.layouts.prefer({c.widget: i for i, group in found.items() for c in group})

        return self


def _step(i: int, *changes: WidgetChange, requires: frozenset[Fact] = frozenset()) -> Step:
    return Step(
        f"s{i + 1}",
        action=VERBS[i],
        action_target=Target(PANELS[i]),
        requires=requires,
        results_in=frozenset({Fact.of("selected", stage=str(i + 1))}),
        changes=(WidgetChange(SHOW, PANELS[i]), *changes) if i else changes,
    )


def _library(**extra: tuple[WidgetChange, ...]) -> dict[str, Scenario]:
    steps = tuple(_step(i, *extra.get(f"s{i + 1}", ())) for i in range(len(VERBS)))

    return {"review": Scenario("Review a shot", steps, start=frozenset({"projects", "chat"}))}


def _save_notes_from_step_3(folder: Path, **options: object) -> None:
    run = Run(folder, **options).advance(3)  # type: ignore[arg-type]
    run.driver.user(show=["notes"])
    run.driver.move("notes", "versions")
    run.advance(2).save()


def test_the_panel_starts_at_the_step_where_it_appeared_not_where_it_was_saved(
    tmp_path: Path,
) -> None:
    """Apply a saved layout from the panel's first appearance."""
    run = Run(tmp_path).advance(3)
    run.driver.user(show=["notes"])
    run.advance()
    run.driver.move("notes", "player")  # moved later, but it still belongs to step 3
    run.advance()
    assert {2: (WidgetChange(SHOW, "notes", "player"),)} == run.review()
    run.save()

    again = Run(tmp_path).advance(2)
    assert "notes" not in again.open
    again.advance()
    assert "notes" in again.open
    assert Placement("notes", "player") in again.driver.executed[-1].placements
    again.advance(2)
    assert "notes" in again.open and again.state.status is PlanStatus.DONE
    assert {} == again.review()  # the plan put it there, so there is nothing new to save


def test_a_moved_panel_the_plan_opened_starts_at_its_own_step(tmp_path: Path) -> None:
    """Anchor a moved panel to the step that opened it."""
    run = Run(tmp_path).advance(4)
    run.driver.move("versions", "chat")
    assert {2: (WidgetChange(SHOW, "versions", "chat"),)} == run.review()


def test_the_range_ends_when_a_later_step_changes_the_panel(tmp_path: Path) -> None:
    """Stop applying saved placement when a later step changes the panel."""
    library = _library(s5=(WidgetChange(HIDE, "notes"),))
    run = Run(tmp_path, library).advance(3)
    run.driver.user(show=["notes"])
    run.save()
    again = Run(tmp_path, library).advance(3)
    covered = [s["preferred_panels"] for s in records(again.tools.show_plan()["steps"])]
    assert [[], [], ["notes"], ["notes"], []] == covered
    again.advance(1)
    assert "notes" in again.open
    again.advance(1)
    assert "notes" not in again.open


def test_continuing_inside_the_range_after_a_screen_change_uses_the_layout(tmp_path: Path) -> None:
    """Recover saved placement when resuming inside its applicable range."""
    _save_notes_from_step_3(tmp_path)
    run = Run(tmp_path).advance()
    run.driver.user(hide=["projects"], show=["reports", "calendar"])  # an unrelated screen
    run.session.jump_to(3)
    assert {"notes", "player", "reports"} <= run.open
    assert Placement("notes", "versions") in run.driver.executed[-1].placements
    before = Run(tmp_path).advance()
    before.driver.user(show=["reports"])
    before.session.jump_to(1)
    assert "notes" not in before.open  # step 2 is before the range


def test_a_plan_without_the_starting_step_does_not_use_the_layout(tmp_path: Path) -> None:
    """Ignore a saved range whose starting step is absent."""
    _save_notes_from_step_3(tmp_path)
    run = Run(tmp_path, only=range(3, 5)).advance(2)
    assert run.state.status is PlanStatus.DONE and "notes" not in run.open


def test_a_panel_the_user_closed_stays_closed_for_the_rest_of_the_run(tmp_path: Path) -> None:
    """Respect a user closure through the remainder of the run."""
    _save_notes_from_step_3(tmp_path)
    run = Run(tmp_path).advance(3)
    run.driver.user(hide=["notes"])
    run.session.jump_to(2)
    run.advance(2)
    assert "notes" not in run.open


def test_a_revised_plan_remembers_what_the_user_changed(tmp_path: Path) -> None:
    """Retain user layout changes through plan revision."""
    _save_notes_from_step_3(tmp_path)
    run = Run(tmp_path)
    plan = run.planner.plan(VERBS, START)
    run.session.start_plan(plan)
    run.advance(3)
    run.driver.user(hide=["notes"], show=["reports"])
    run.session.revise([len(plan.steps) - 1])
    run.session.approve()
    run.advance()
    assert "notes" not in run.open
    found = {c for group in run.review().values() for c in group}
    assert {WidgetChange(HIDE, "notes"), WidgetChange(SHOW, "reports")} == found


def test_saved_changes_need_no_question_and_survive_a_screen_change(tmp_path: Path) -> None:
    """After a screen change, steps drop hide and collapse and ask about many changes."""
    run = Run(tmp_path).advance(2)
    run.driver.user(show=["a", "b", "c", "d"], hide=["projects"], collapse=["chat"])
    assert 6 == len(run.review()[1])
    run.save()
    again = Run(tmp_path).advance()
    again.driver.user(show=["reports"])
    again.advance()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert again.state.question is None
    assert {"a", "b", "c", "d", "shot", "reports"} == again.open
    assert "chat" in again.driver.state.collapsed and "projects" not in again.driver.state.visible


def test_a_saved_hide_survives_a_screen_change_that_drops_the_authored_one(tmp_path: Path) -> None:
    """Preserve a saved hide when a screen change removes the original instruction."""
    library = _library(s2=(WidgetChange(HIDE, "sidebar"),))
    run = Run(tmp_path, library).advance(2)
    run.driver.user(collapse=["chat"])
    run.save()
    state = replace(START, visible=START.visible | {"sidebar"})
    again = Run(tmp_path, library, state=state).advance()
    again.driver.user(show=["reports"])
    again.advance()
    assert "sidebar" in again.open and "chat" not in again.open


def test_going_back_to_a_step_uses_its_layout_again(tmp_path: Path) -> None:
    """Restore step-specific placement when navigating backward."""
    library = _library(s5=(WidgetChange(HIDE, "notes"),))
    _save_notes_from_step_3(tmp_path)
    run = Run(tmp_path, library).advance(5)
    assert "notes" not in run.open  # the last step closed it, not the user
    run.session.jump_to(2)
    assert "notes" in run.open


def test_a_saved_collapse_ends_where_a_step_needs_the_panel(tmp_path: Path) -> None:
    """Expand a saved collapsed panel when a step needs it."""
    library = _library()
    steps = list(library["review"].steps)
    steps[3] = replace(steps[3], action_target=Target("projects"))
    library = {"review": replace(library["review"], steps=tuple(steps))}
    run = Run(tmp_path, library).advance(2)
    run.driver.user(collapse=["projects"])
    run.save()
    assert "projects" not in Run(tmp_path, library).advance(3).open
    jumped = Run(tmp_path, library).advance()
    jumped.session.jump_to(3)
    assert "projects" in jumped.open


def test_saving_a_panel_again_replaces_its_earlier_place(tmp_path: Path) -> None:
    """Replace the previous placement when saving a panel again."""
    _save_notes_from_step_3(tmp_path)
    run = Run(tmp_path).advance(5)
    run.driver.move("notes", "player")
    assert {2: (WidgetChange(SHOW, "notes", "player"),)} == run.review()
    run.session.layouts.prefer({"notes": 3})
    saved = {ref: layout.changes for ref, layout in StepLayoutFile(tmp_path).load().items()}
    assert {"review/s4": (WidgetChange(SHOW, "notes", "player"),)} == saved


def test_pins_win_and_are_not_saved(tmp_path: Path) -> None:
    """Honor active locks without persisting them as layout preferences."""
    run = Run(tmp_path).advance(3)
    run.driver.user(show=["notes"], hide=["projects"], pins=[Pin(Target("notes"))])
    review = run.session.layouts.open_review()
    assert ("The pin on notes is not saved.",) == review.notes
    run.save()
    assert "pin" not in (tmp_path / "step-layouts.yaml").read_text(encoding="utf-8")

    pinned = replace(START, pins=frozenset({Pin(Target("projects"), PinScope.LAYOUT)}))
    again = Run(tmp_path, state=pinned).advance(3)
    assert again.state.question is None
    assert {"projects", "notes"} <= again.open  # the pin holds, and the rest still applies


def test_a_layout_cannot_close_the_panel_its_step_uses(tmp_path: Path) -> None:
    """Keep the current step's required panel visible."""
    run = Run(tmp_path).advance(3)
    run.driver.user(hide=["versions"])
    review = run.session.layouts.open_review()
    assert {} == review.changes
    assert ("versions stays open because step 3 uses it.",) == review.notes

    hidden = Run(tmp_path).advance(1)
    hidden.driver.user(show=["player"])
    hidden.advance(1)
    hidden.driver.user(hide=["player"], show=["player"])
    hidden.driver.user(collapse=["player"])
    hidden.save()
    assert "player" in Run(tmp_path).advance(4).open  # step 4 needs it


def test_a_saved_panel_gives_way_when_a_later_step_needs_the_room(tmp_path: Path) -> None:
    """Make room for later required panels before optional saved panels."""
    _save_notes_from_step_3(tmp_path)
    run = Run(tmp_path).advance(3)
    run.driver.full_for = {"player"}
    run.advance()
    assert run.state.question is None and run.driver.executed[-1].allow_moves
    assert "player" in run.open

    plain = Run(tmp_path / "none").advance(3)
    plain.driver.full_for = {"player"}
    plain.advance()
    assert plain.state.question is not None  # with no saved panel the user is asked, as before


def test_a_saved_panel_never_displaces_one_the_user_placed(tmp_path: Path) -> None:
    """Protect user-placed panels from displacement by saved layouts."""
    _save_notes_from_step_3(tmp_path)
    run = Run(tmp_path).advance(2)
    run.driver.full_for, run.driver.user_panels = {"notes"}, ("shot",)
    run.advance()
    assert run.state.question is None and not run.driver.executed[-1].allow_moves
    assert "versions" in run.open and "notes" not in run.open


def test_only_the_users_own_changes_are_offered(tmp_path: Path) -> None:
    """Offer only user changes for saving as preferences."""

    class Views:
        def capture_view(self) -> str:
            return "view"

        def release_view(self, handle: str) -> None: ...

        def restore_view(self, handle: str) -> None:
            run.driver.user(show=["restored"])

    def preview(_step: Step) -> None:
        run.driver.user(show=["previewed"])

    run = Run(tmp_path, views=Views(), preview=preview).advance(2)
    run.driver.user(show=["notes"])
    run.session.views.show(1)
    run.session.views.restore(1)
    assert {1: (WidgetChange(SHOW, "notes"),)} == run.review()


def test_panels_a_gap_filler_opened_are_not_offered(tmp_path: Path) -> None:
    """Exclude panels opened by a gap filler from layout suggestions."""
    library = _library()
    steps = list(library["review"].steps)
    steps[2] = replace(steps[2], requires=frozenset({Fact.of("approved", by="lead")}))
    run = Run(tmp_path, {"review": replace(library["review"], steps=tuple(steps))})
    run.filler.act = lambda: run.driver.user(
        show=["generated"], add=[Fact.of("approved", by="lead")]
    )
    run.advance(2)
    run.driver.user(show=["notes"])

    while run.state.current is not None:
        run.advance()

    assert "generated" in run.open
    assert {"notes"} == {c.widget for group in run.review().values() for c in group}


def test_a_panel_opened_while_a_question_is_open_is_offered(tmp_path: Path) -> None:
    """Include user changes made while a question is pending."""
    run = Run(tmp_path).advance(3)
    run.driver.full_for = {"player"}
    run.advance()
    assert run.state.question is not None
    run.driver.user(show=["notes"])
    run.session.answer(True)
    assert "player" in run.open
    assert {2: (WidgetChange(SHOW, "notes"),)} == run.review()


def test_a_panel_opened_after_a_failed_step_is_offered(tmp_path: Path) -> None:
    """Include user changes made after a failed action."""
    run = Run(tmp_path).advance(3)
    run.driver.broken = True
    run.advance()
    assert run.state.status is PlanStatus.ERROR
    run.driver.broken = False
    run.driver.user(show=["notes"])
    assert {2: (WidgetChange(SHOW, "notes"),)} == run.review()


def test_a_panel_opened_after_a_gap_was_filled_is_offered(tmp_path: Path) -> None:
    """Include user changes made after a gap is resolved."""
    run = Run(tmp_path)
    fact = Fact.of("approved", by="lead")
    gap = PlannedStep(
        StepKind.GAP, StepRole.REQUIREMENT, "get approval", (0,), facts=frozenset({fact})
    )
    first, second = (
        PlannedStep(StepKind.GUIDED, StepRole.MATCH, VERBS[i], (0,), "review", step)
        for i, step in enumerate(_library()["review"].steps[:2])
    )
    run.filler.act = lambda: run.driver.user(show=["generated"], add=[fact])
    run.session.start_plan(Plan((VERBS[0],), (first, gap, second), 1.0))
    run.advance(2)
    assert "generated" in run.open and run.state.current == 2
    run.driver.user(show=["notes"])
    run.advance()
    assert {0: (WidgetChange(SHOW, "notes"),)} == run.review()


def test_panels_opened_while_paused_are_not_offered(tmp_path: Path) -> None:
    """Exclude panels opened during unrelated work from user preferences."""
    run = Run(tmp_path).advance(3)
    run.driver.user(show=["notes"])
    run.session.turn(Turn.PAUSE)
    run.driver.user(show=["calendar"])
    assert {"notes"} == {c.widget for group in run.review().values() for c in group}
    run.driver.user(show=["mail"])
    run.session.turn(Turn.RESUME)
    run.driver.user(show=["reports"])
    assert {"notes", "reports"} == {c.widget for group in run.review().values() for c in group}


def test_changed_ranking_settings_keep_the_saved_layouts(tmp_path: Path) -> None:
    """Retain saved layouts when ranking settings change."""
    _save_notes_from_step_3(tmp_path)
    run = Run(tmp_path)
    run.session.turn(Turn.ABANDON)
    run.tools.configure_ranking(["keyword"])
    assert run.session.planner is not run.planner
    assert {("review", "s3")} == run.session.planner.lib.step_layouts.keys()


def test_undoing_a_change_leaves_nothing_to_save(tmp_path: Path) -> None:
    """Clear proposed preferences when the user undoes the change."""
    run = Run(tmp_path).advance(2)
    run.driver.user(show=["notes"], collapse=["shot"])
    run.advance()
    run.driver.user(hide=["notes"], expand=["shot"])
    assert {} == run.review()


def test_saving_changes_neither_the_plan_nor_the_scenario(tmp_path: Path) -> None:
    """Keep layout preferences separate from plan and scenario data."""
    library = _library()
    before = Run(tmp_path, library).planner.plan(VERBS, START)
    _save_notes_from_step_3(tmp_path)
    after = Run(tmp_path, library).planner
    assert after.lib.step_layouts and after.plan(VERBS, START) == before
    assert after.lib.scenarios == library
    assert ["step-layouts.yaml"] == [p.name for p in tmp_path.iterdir()]


@pytest.mark.parametrize("ref", ["review", "review/s3"])
def test_a_step_the_host_ranked_first_keeps_its_own_layout(tmp_path: Path, ref: str) -> None:
    """Apply the layout belonging to the host's top-ranked step."""
    _save_notes_from_step_3(tmp_path)
    raised = {ref: USER_PRIORITY + 1}
    run = Run(tmp_path, priorities=raised).advance(3)
    assert "notes" not in run.open
    run.driver.user(show=["reports"])
    review = run.session.layouts.open_review()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert review.changes == {} and 2 not in review.steps
    assert ("reports is not saved: the app sets the layout of step 3.",) == review.notes
    assert "notes" in Run(tmp_path, priorities={"review/s1": USER_PRIORITY + 1}).advance(3).open


def test_a_changed_step_ignores_its_old_layout_and_says_so(tmp_path: Path) -> None:
    """Explain when a changed step invalidates its saved placement."""
    _save_notes_from_step_3(tmp_path)
    updated = _library(s3=(WidgetChange(SHOW, "history"),))
    run = Run(tmp_path, updated).advance(3)
    assert "notes" not in run.open
    steps = records(run.tools.show_plan()["steps"])
    assert [False, False, True, False, False] == [s["layout_outdated"] for s in steps]
    run.tools.use_original_layout(3)
    assert {} == StepLayoutFile(tmp_path).load()


def _planner_with_user_copy() -> Planner:
    """Plan over the shipped ``review`` scenario and a user copy of it."""
    library = _library()
    both = {"mine/review": library["review"], "review": library["review"]}

    return Planner(both, SearchIndex.build(both), user_scenarios=["mine/review"])


def test_a_user_copy_and_the_shipped_step_share_a_layout(tmp_path: Path) -> None:
    """Share placement between a shipped step and its user copy."""
    _save_notes_from_step_3(tmp_path)
    planner = _planner_with_user_copy()
    planner.use_layouts(StepLayoutFile(tmp_path).load().items())
    assert {("review", "s3"), ("mine/review", "s3")} == planner.lib.step_layouts.keys()


def test_a_damaged_file_is_ignored_and_never_overwritten(tmp_path: Path) -> None:
    """Leave damaged preference files untouched when loading fails."""
    file = tmp_path / "step-layouts.yaml"
    file.write_text("steps: [oops", encoding="utf-8")
    run = Run(tmp_path).advance(3)
    run.driver.user(show=["notes"])
    run.review()

    with pytest.raises(ToolFailure, match=r"step-layouts\.yaml"):
        run.tools.prefer_layout()

    assert "steps: [oops" == file.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "text",
    [
        "priority: 1000",
        '__version__: "1.0.0"\npriority: 1000\nsteps: {}',
        '__version__: "1.0.0"\nsteps: {review/s1: {saved_for: x, priority: 1000}}',
        '__version__: "1.0.0"\nsteps: {review/s1: {saved_for: x, show: {notes: {width: 5}}}}',
        '__version__: "1.0.0"\nsteps: {review/s1: {saved_for: x, show: [a], hide: [a]}}',
        '__version__: "2.0.0"\nsteps: {}',
    ],
)
def test_the_file_accepts_only_layout_changes(tmp_path: Path, text: str) -> None:
    """Reject non-layout changes in preference files."""
    (tmp_path / "step-layouts.yaml").write_text(text, encoding="utf-8")

    with pytest.raises(ValueError, match=r"step-layouts\.yaml"):
        StepLayoutFile(tmp_path).load()


def test_tools_review_save_and_undo(tmp_path: Path) -> None:
    """Review, persist and undo layout changes through host tools."""
    # wanna-split: ignore[WS201]  # the review being asserted is under test
    run = Run(tmp_path).advance(3)
    run.driver.user(show=["notes"], collapse=["shot"])
    assert run.tools.show_plan()["layout_review"] is None
    review = run.tools.call("review_layout")
    assert review == run.tools.show_plan()["layout_review"]
    assert [
        {"widget": "notes", "change": "show", "next_to": None, "step": 3},
        {"widget": "shot", "change": "collapse", "next_to": None, "step": 3},
    ] == review["changes"]
    assert [1, 2, 3] == review["steps"]

    with pytest.raises(ToolFailure, match="cannot start at step 5"):
        run.tools.call("prefer_layout", {"changes": [{"widget": "notes", "step": 5}]})

    with pytest.raises(ToolFailure, match="Not in the reviewed layout"):
        run.tools.call("prefer_layout", {"changes": [{"widget": "chat"}]})

    saved = run.tools.call("prefer_layout", {"changes": [{"widget": "notes", "step": 2}]})
    assert {"saved": 1} == saved
    shown = run.tools.show_plan()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert shown["layout_review"] is None
    assert [s["preferred_panels"] for s in records(shown["steps"])] == [[]] + [["notes"]] * 4
    assert {"removed": 1} == run.tools.call("use_original_layout", {"step": 4})
    assert {} == StepLayoutFile(tmp_path).load()

    with pytest.raises(ToolFailure, match="already uses its original layout"):
        run.tools.call("use_original_layout", {"step": 4})


def test_a_review_closes_unsaved_or_when_the_plan_moves_on(tmp_path: Path) -> None:
    """Dismiss unfinished layout reviews when cancelled or superseded."""
    run = Run(tmp_path).advance(3)
    run.driver.user(show=["notes"])
    run.tools.review_layout()
    assert {"saved": 0} == run.tools.prefer_layout([])
    assert run.tools.show_plan()["layout_review"] is None
    run.tools.review_layout()
    run.advance()
    assert run.tools.show_plan()["layout_review"] is None

    with pytest.raises(ToolFailure, match="review_layout"):
        run.tools.prefer_layout()

    assert not list(tmp_path.iterdir())


def test_a_host_without_a_store_has_no_layout_tools(tmp_path: Path) -> None:
    """Omit layout tools when the host supplies no preference store."""
    run = Run(tmp_path)
    session = Session(run.planner, run.session.tracker, run.filler)
    tools = PlanTools(session, response_version=1)
    assert not {"review_layout", "prefer_layout"} & {tool.name for tool in tools.definitions()}

    with pytest.raises(ToolFailure, match="does not save layouts"):
        tools.review_layout()


def test_progress_notes_survive_saving_the_tracker_state(tmp_path: Path) -> None:
    """Retain progress notes through tracker serialization."""
    run = Run(tmp_path).advance(3)
    run.driver.user(show=["notes"])
    run.driver.move("notes", "chat")
    run.review()
    restored = TrackerState.from_dict(json.loads(json.dumps(run.state.to_dict())))
    assert restored.layout == run.state.layout and restored.layout.by_user("notes")
    legacy = {k: v for k, v in run.state.to_dict().items() if k != "layout"}
    assert not TrackerState.from_dict(legacy).layout.panels  # type: ignore[arg-type]


def test_the_mcp_server_offers_the_layout_tools(tmp_path: Path) -> None:
    """Expose layout preference operations to MCP clients."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from clew.mcp_server import build_server

    run = Run(tmp_path).advance(3)
    run.driver.user(show=["notes"], collapse=["shot"])
    server = build_server(AuthoringTools(), plan=run.tools)

    def call(name: str, arguments: dict[str, object]) -> dict[str, object]:
        # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
        from mcp.types import CallToolResult

        result = asyncio.run(server.call_tool(name, arguments))
        assert isinstance(result, CallToolResult)

        return record(result.structured_content)

    assert 2 == len(records(call("review_layout", {})["changes"]))
    assert {"saved": 1} == call("prefer_layout", {"changes": [{"widget": "notes"}]})
    assert (WidgetChange(SHOW, "notes"),) == StepLayoutFile(tmp_path).load()["review/s3"].changes
    assert {"removed": 1} == call("use_original_layout", {"step": 3})
    plain = build_server(
        AuthoringTools(),
        plan=PlanTools(
            Session(run.planner, run.session.tracker, run.filler),
            response_version=1,
        ),
    )
    assert "prefer_layout" not in {tool.name for tool in asyncio.run(plain.list_tools())}
