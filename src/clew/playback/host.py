"""The host side of interactive playback: what a host app supplies to a ``Player``.

The host owns its layout, visuals and data. clewkit only asks it to set up a scenario, execute
steps, report state, snapshot and restore itself, and (optionally) animate actions.

Animation lifecycle (all optional; a host without an ``animator`` executes steps directly):

1. ``begin(step)`` starts a purely *visual* animation of the step's action (e.g. typing) and
   returns a handle, or ``None`` to skip animating this step. The step's effect is **not**
   applied yet.
2. The host advances the animation itself and keeps ``handle.progress`` (0.0 to 1.0) current.
3. When progress reaches 1.0 (``Player.tick`` polls it, or the host calls
   ``Player.animation_finished()``) or the user presses Next, the player calls
   ``complete(handle)`` (jump the visuals to their final form) and then executes the step
   through the driver exactly once. The effect is therefore never applied twice.
4. ``cancel(handle)`` abandons the animation without the effect (Previous, jump back, stop).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, runtime_checkable

from clew.model import Scenario, Step
from clew.plugins import Driver

__all__ = ["ActionAnimator", "AnimationHandle", "Checkpoint", "HostPlugin", "SettlingHost"]

Checkpoint = object
"""Opaque host snapshot returned by ``HostPlugin.capture`` and given back to ``restore``."""


@runtime_checkable
class AnimationHandle(Protocol):
    """A running animation. The host updates ``progress`` as it plays."""

    @property
    def progress(self) -> float:
        """How much of the animation has played."""


@runtime_checkable
class ActionAnimator(Protocol):
    """A host plugin that animates the user's action for a step."""

    def begin(self, step: Step) -> AnimationHandle | None:
        """Start animating ``step``. Returns None when there is nothing to animate."""

    def complete(self, handle: AnimationHandle) -> None:
        """Finish a running animation."""

    def cancel(self, handle: AnimationHandle) -> None:
        """Abandon a running animation."""


@runtime_checkable
class SettlingHost(Protocol):
    """Optional: a host that can finish its pending waits (running jobs, timers) on demand.

    When the user clicks a step that lies beyond a wait, the ``Player`` calls ``settle()`` instead
    of making them wait, so the step's visual state can be shown at once. Hosts without it simply
    stop at the wait, as before.
    """

    def settle(self) -> None:
        """Finish any pending UI changes."""


@runtime_checkable
class HostPlugin(Protocol):
    """Everything a ``Player`` needs from the host application."""

    @property
    def driver(self) -> Driver:
        """Executes steps and observes the live UI."""
        ...

    @property
    def animator(self) -> ActionAnimator | None:
        """Optional action animations; ``None`` executes steps instantly."""
        ...

    def scenarios(self) -> Mapping[str, Scenario]:
        """The scenario library, keyed by name."""
        ...

    def bindings(self, scenario: Scenario) -> Mapping[str, object]:
        """Values for the scenario's data slots (real or fake data)."""
        ...

    def setup(self, scenario: Scenario) -> None:
        """Prepare the host UI for ``scenario`` (layout and visuals are the host's choice)."""
        ...

    def capture(self) -> Checkpoint:
        """Snapshot the host so ``restore`` can return to this exact point."""
        ...

    def restore(self, token: Checkpoint) -> None:
        """Put the host back to the state saved in ``token``."""
