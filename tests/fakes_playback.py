"""Fake ``HostPlugin`` and animator for the C8 player and overlay tests."""

from __future__ import annotations

from collections.abc import Mapping

from clew.model import Fact, ObservedState, Scenario, Step, Target, WidgetChange, WidgetChangeKind
from clew.playback.host import ActionAnimator, AnimationHandle, Checkpoint
from fakes import FakeDriver

__all__ = ["FakeAnimation", "FakeAnimator", "FakeHost", "demo_scenario"]

_SHOW = WidgetChangeKind.SHOW
_PROJECT = Fact.of("selected", project="ORBIT")
_SHOT = Fact.of("selected", shot="sh0040")


class FakeAnimation:
    """Record the progress of one step's animation."""

    def __init__(self, step: Step) -> None:
        """Start an unplayed animation for ``step``."""
        self.step = step
        self.progress = 0.0


class FakeAnimator:
    """Animator that records which steps began, completed or were cancelled."""

    def __init__(self, host: FakeHost) -> None:
        """Watch ``host`` to check that animations run before their effects."""
        self.host = host
        self.began: list[str] = []
        self.completed: list[str] = []
        self.cancelled: list[str] = []
        self.skip: set[str] = set()

    def begin(self, step: Step) -> FakeAnimation | None:
        """Start an animation unless the step is in skip."""
        if step.id not in self.skip:
            self.began.append(step.id)

            return FakeAnimation(step)

        return None

    def complete(self, handle: AnimationHandle) -> None:
        """Record completion, asserting the step has not executed yet."""
        assert isinstance(handle, FakeAnimation)
        # Visual only: the effect must NOT already be applied.
        assert handle.step not in self.host.driver.executed
        self.completed.append(handle.step.id)

    def cancel(self, handle: AnimationHandle) -> None:
        """Record that the animation was cancelled."""
        assert isinstance(handle, FakeAnimation)
        self.cancelled.append(handle.step.id)


class FakeHost:
    """Player host backed by a ``FakeDriver`` and an in-memory scenario library."""

    def __init__(self, animated: bool = False, scenarios: list[Scenario] | None = None) -> None:
        """Load ``scenarios`` (default the demo one), with a fake animator if asked."""
        self.library = {s.name: s for s in scenarios or [demo_scenario()]}
        self.driver = FakeDriver(
            ObservedState(visible=frozenset({"project_picker", "shot_list", "chat"}))
        )
        self.animator: ActionAnimator | None = FakeAnimator(self) if animated else None
        self.setups: list[str] = []

    def scenarios(self) -> Mapping[str, Scenario]:
        """Return the scenario library."""
        return self.library

    def bindings(self, scenario: Scenario) -> Mapping[str, object]:
        """Supply no slot values."""
        return {}

    def setup(self, scenario: Scenario) -> None:
        """Record which scenario was set up."""
        self.setups.append(scenario.name)

    def capture(self) -> Checkpoint:
        """Save the screen and how many steps have run."""
        return (self.driver.state, len(self.driver.executed))

    def restore(self, token: Checkpoint) -> None:
        """Return to a captured screen and forget the later steps."""
        assert isinstance(token, tuple)
        self.driver.state, count = token
        del self.driver.executed[count:]

    @property
    def executed(self) -> list[str]:
        """List the ids of the executed steps."""
        return [step.id for step in self.driver.executed]


def demo_scenario(name: str = "demo") -> Scenario:
    """Build a three-step scenario that picks, opens and approves a shot."""
    return Scenario(
        name,
        (
            Step(
                "pick",
                results_in=frozenset({_PROJECT}),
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
                requires=frozenset({_PROJECT}),
                results_in=frozenset({_SHOT}),
                action="Open the shot",
                action_target=Target.parse("shot_list"),
                changes=(WidgetChange(_SHOW, "shot_detail"),),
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
