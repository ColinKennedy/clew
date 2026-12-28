"""Fake ``HostPlugin`` and animator for the C8 player and overlay tests."""

from __future__ import annotations

from collections.abc import Mapping

from clew.model import Fact, ObservedState, Scenario, Step, Target, WidgetChange, WidgetChangeKind
from clew.playback.host import ActionAnimator, AnimationHandle, Checkpoint
from fakes import FakeDriver

__all__ = ["FakeAnimator", "FakeHost", "demo_scenario"]

SHOW = WidgetChangeKind.SHOW
PROJECT = Fact.of("selected", project="ORBIT")
SHOT = Fact.of("selected", shot="sh0040")


def demo_scenario(name: str = "demo") -> Scenario:
    return Scenario(
        name,
        (
            Step(
                "pick",
                results_in=frozenset({PROJECT}),
                action="Pick the project",
                action_target=Target.parse("project_picker"),
            ),
            Step(
                "filter",
                results_in=frozenset({Fact.of("filtered", by="status")}),
                action="Filter the list",
                action_target=Target.parse("shot_list/filter"),
            ),
            Step(
                "open",
                requires=frozenset({PROJECT}),
                results_in=frozenset({SHOT}),
                action="Open the shot",
                action_target=Target.parse("shot_list"),
                changes=(WidgetChange(SHOW, "shot_detail"),),
            ),
            Step(
                "review",
                results_in=frozenset({Fact.of("viewed", shot="sh0040")}),
                action="Review it",
                action_target=Target.parse("shot_detail"),
            ),
        ),
        start=frozenset({"project_picker", "shot_list", "chat"}),
    )


class FakeAnimation:
    def __init__(self, step: Step) -> None:
        self.step = step
        self.progress = 0.0


class FakeAnimator:
    def __init__(self, host: FakeHost) -> None:
        self.host = host
        self.began: list[str] = []
        self.completed: list[str] = []
        self.cancelled: list[str] = []
        self.skip: set[str] = set()

    def begin(self, step: Step) -> FakeAnimation | None:
        if step.id in self.skip:  # colint: ignore[API-001]  # noqa: E501 - animator protocol: None skips the animation
            return None
        self.began.append(step.id)
        return FakeAnimation(step)

    def complete(self, handle: AnimationHandle) -> None:
        assert isinstance(handle, FakeAnimation)
        # Visual only: the effect must NOT already be applied.
        assert handle.step not in self.host.driver.executed
        self.completed.append(handle.step.id)

    def cancel(self, handle: AnimationHandle) -> None:
        assert isinstance(handle, FakeAnimation)
        self.cancelled.append(handle.step.id)


class FakeHost:
    def __init__(self, animated: bool = False, scenarios: list[Scenario] | None = None) -> None:
        self.library = {s.name: s for s in scenarios or [demo_scenario()]}
        self.driver = FakeDriver(
            ObservedState(visible=frozenset({"project_picker", "shot_list", "chat"}))
        )
        self.animator: ActionAnimator | None = FakeAnimator(self) if animated else None
        self.setups: list[str] = []

    def scenarios(self) -> Mapping[str, Scenario]:
        return self.library

    def bindings(self, scenario: Scenario) -> Mapping[str, object]:
        return {}

    def setup(self, scenario: Scenario) -> None:
        self.setups.append(scenario.name)

    def capture(self) -> Checkpoint:
        return (self.driver.state, len(self.driver.executed))

    def restore(self, token: Checkpoint) -> None:
        assert isinstance(token, tuple)
        self.driver.state, count = token
        del self.driver.executed[count:]

    @property
    def executed(self) -> list[str]:
        return [step.id for step in self.driver.executed]
