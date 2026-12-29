"""C0: package imports, fakes satisfy the plugin protocols, fake-driver smoke test."""

from __future__ import annotations

import subprocess
import sys

import pytest

from clew import (
    Chunk,
    Driver,
    Fact,
    GapFiller,
    Itemizer,
    Judge,
    ObservedState,
    Pin,
    PinScope,
    Scenario,
    Step,
    Target,
    WidgetChange,
    WidgetChangeKind,
)
from fakes import FakeDriver, FakeGapFiller, FakeReasoner

SHOW, HIDE = WidgetChangeKind.SHOW, WidgetChangeKind.HIDE
COLLAPSE, EXPAND = WidgetChangeKind.COLLAPSE, WidgetChangeKind.EXPAND


def _open_shot() -> Scenario:
    """Hand-built copy of host's scenarios/open_shot (bound to its Examples row)."""
    return Scenario(
        name="Open a shot and review its latest version",
        feature="open_shot.feature",
        start=frozenset({"project_picker"}),
        examples=({"project": "ORBIT", "shot": "sh0040"},),
        chunks=(
            Chunk("find-shot", ("pick-project", "pick-shot")),
            Chunk("review-version", ("pick-version", "check-status")),
        ),
        steps=(
            Step(
                id="pick-project",
                requires=frozenset({Fact.of("logged_in")}),
                results_in=frozenset({Fact.of("selected", project="ORBIT")}),
                action_target=Target.parse("project_picker/item[ORBIT]"),
                explanation_target=Target.parse("shot_list"),
                changes=(WidgetChange(SHOW, "shot_list"),),
                slots=frozenset({"project"}),
            ),
            Step(
                id="pick-shot",
                requires=frozenset({Fact.of("selected", project="ORBIT")}),
                results_in=frozenset({Fact.of("selected", shot="sh0040")}),
                action_target=Target.parse("shot_list/row[sh0040]"),
                explanation_target=Target.parse("shot_detail"),
                changes=(
                    WidgetChange(SHOW, "shot_detail", next_to="shot_list"),
                    WidgetChange(SHOW, "version_list", next_to="shot_detail"),
                    WidgetChange(COLLAPSE, "project_picker"),
                ),
            ),
            Step(
                id="check-status",
                requires=frozenset({Fact.of("selected", version="*")}),
                explanation_target=Target.parse("version_preview/status_badge"),
            ),
        ),
    )


def test_package_imports_and_version() -> None:
    """Verify the installed package exposes its version."""
    # NOTE: this import is what the test checks.
    import clew.cli
    import fakes

    assert isinstance(clew.__version__, str)
    assert callable(clew.cli.main) and callable(fakes.FakeDriver)


def test_cli_version() -> None:
    """Keep the CLI version consistent with the package."""
    out = subprocess.run(
        [sys.executable, "-m", "clew.cli", "--version"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.startswith("clew ")


def test_fakes_satisfy_protocols() -> None:
    """Ensure the test doubles satisfy their plugin contracts."""
    driver = FakeDriver()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert isinstance(driver, Driver)
    assert isinstance(FakeReasoner(), Itemizer) and isinstance(FakeReasoner(), Judge)
    assert isinstance(FakeGapFiller(driver), GapFiller)


def test_fact_and_target_basics() -> None:
    """Normalize fact arguments and parse widget and element references."""
    fact = Fact.of("selected", shot="<shot>")
    assert "selected(shot=<shot>)" == str(fact)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert Fact("x", (("b", "2"), ("a", "1"))) == Fact.of("x", a="1", b="2")
    assert Target.parse("shot_list/row[<shot>]") == Target("shot_list", "row[<shot>]")
    assert Target.parse("shot_list") == Target("shot_list")
    assert "a/b/c" == str(Target("a", "b/c"))

    with pytest.raises(ValueError):
        Target.parse("/oops")

    assert Pin(Target("task_list")).scope is PinScope.ALL


def test_scenario_lookup_and_look_target() -> None:
    """Resolve scenario steps and their intended explanation targets."""
    scenario = _open_shot()
    assert scenario.step("pick-shot").action_target == Target("shot_list", "row[sh0040]")
    check = scenario.step("check-status")
    assert check.action_target is None and check.look_target == check.explanation_target

    with pytest.raises(KeyError):
        scenario.step("nope")


def test_fake_driver_smoke() -> None:
    """Apply a simulated UI action and expose the resulting state."""
    scenario = _open_shot()
    driver = FakeDriver(
        ObservedState(visible=scenario.start, facts=frozenset({Fact.of("logged_in")}))
    )

    for step in scenario.steps[:2]:
        assert not driver.observe().missing(step.requires)
        driver.execute(step)
        assert not driver.observe().missing(step.results_in)

    state = driver.observe()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert {"project_picker", "shot_list", "shot_detail", "version_list"} == state.visible
    assert {"project_picker"} == state.collapsed
    assert ["pick-project", "pick-shot"] == [s.id for s in driver.executed]
    # The next step needs a version selected, which nothing has done yet.
    assert driver.observe().missing(scenario.steps[2].requires)

    driver.execute(Step("x", changes=(WidgetChange(EXPAND, "project_picker"),)))
    driver.execute(Step("y", changes=(WidgetChange(HIDE, "shot_detail"),)))
    state = driver.observe()
    assert "project_picker" not in state.collapsed
    assert "shot_detail" not in state.visible


def test_fake_reasoner_and_gap_filler() -> None:
    """Exercise request splitting and gap filling without a live model."""
    reasoner = FakeReasoner(itemized={"open sh0040": ["pick project", "pick shot"]})
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["pick project", "pick shot"] == reasoner.itemize("open sh0040")
    assert ["open a shot", "check status"] == reasoner.itemize("open a shot then check status")
    assert [0, 1, 2] == reasoner.judge("x", [[], [], []])
    backwards = FakeReasoner(ranker=lambda _i, c: list(reversed(range(len(c)))))
    assert [1, 0] == backwards.judge("x", [[], []])

    driver = FakeDriver()
    version = Fact.of("selected", version="*")
    pins = [Pin(Target("task_list"), PinScope.LAYOUT)]
    assert FakeGapFiller(driver).fill([version], "select a version", pins).ok
    assert driver.observe().has(version)
    failed = FakeGapFiller(FakeDriver(), succeed=False).fill([version], "x", [])
    assert not failed.ok
