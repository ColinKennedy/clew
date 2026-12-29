"""Replay a named scenario, bound to real data, through a ``Driver``.

For each step: observe and check *requires*, execute, then observe and check *results in*.
Checks honour wildcards (``selected(version=*)``) via ``ObservedState.missing``.

This is a straight walk. Skipping steps that are already done, pauses, pins, adapting and
gap filling belong to plan tracking (C3) and the hybrid handoff (C5). The one seam for them
is ``on_missing``: a hook called when a step's requirements are not met, which may try to
make them true (later: a curated step or the host's gap filler) and report whether it did.
"""

from __future__ import annotations

import enum
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from clew.binding import SlotResolver, bind_scenario, resolve_bindings
from clew.model import Fact, ObservedState, Scenario, Step
from clew.plugins import Driver, DriverError
from clew.telemetry import span

__all__ = [
    "MissingRequirementHook",
    "OnProblem",
    "ReplayReport",
    "StepOutcome",
    "StepStatus",
    "replay",
]

MissingRequirementHook = Callable[[Step, frozenset[Fact], ObservedState], bool]
"""``(step, missing_facts, observed) -> handled``. Return True if it tried to make the missing
facts true; the replay then observes again and re-checks. Seam for C5 gap filling."""


class StepStatus(enum.StrEnum):
    """How replaying one step ended."""
    OK = "ok"
    REQUIREMENT_MISSING = "requirement_missing"
    RESULT_NOT_REACHED = "result_not_reached"
    DRIVER_ERROR = "driver_error"


class OnProblem(enum.StrEnum):
    """What to do after a step that isn't ``ok``.

    ``stop`` (default): end the replay; later steps are listed as not run.
    ``continue``: carry on with the next step. A step whose requirements are missing is not
    executed, but the replay still moves on to the steps after it.
    """

    STOP = "stop"
    CONTINUE = "continue"


@dataclass(frozen=True)
class StepOutcome:
    """What happened to one (bound) step.

    ``missing`` holds the unmet *requires* (``requirement_missing``) or the *results in* that
    did not become true (``result_not_reached``); it is empty otherwise. ``error`` is the
    driver's message for ``driver_error``. ``before`` / ``after`` are the observed states
    around the step, when they were observed.
    """

    step: Step
    status: StepStatus
    missing: frozenset[Fact] = frozenset()
    error: str | None = None
    before: ObservedState | None = None
    after: ObservedState | None = None

    @property
    def ok(self) -> bool:
        """Whether the step passed."""
        return self.status is StepStatus.OK

    def __str__(self) -> str:
        """Format as one line with the status, step ID and any problem."""
        text = f"{self.status.value:<19} {self.step.id}"

        if self.missing:
            what = "missing" if self.status is StepStatus.REQUIREMENT_MISSING else "not reached"
            text += f": {what} " + ", ".join(sorted(str(fact) for fact in self.missing))

        if self.error:
            text += f": {self.error}"

        return text


@dataclass(frozen=True)
class ReplayReport:
    """The result of ``replay``. ``not_run`` lists step ids skipped after a stop."""

    scenario: Scenario
    bindings: Mapping[str, str]
    outcomes: tuple[StepOutcome, ...]
    not_run: tuple[str, ...] = ()
    on_problem: OnProblem = OnProblem.STOP

    @property
    def ok(self) -> bool:
        """True if every step ran and was ``ok``."""
        return not self.not_run and all(outcome.ok for outcome in self.outcomes)

    @property
    def problems(self) -> tuple[StepOutcome, ...]:
        """The outcomes that did not pass."""
        return tuple(outcome for outcome in self.outcomes if not outcome.ok)

    def outcome(self, step_id: str) -> StepOutcome:
        """Return the outcome of ``step_id``. Raises ``KeyError`` if it did not run."""
        for outcome in self.outcomes:
            if outcome.step.id == step_id:
                return outcome

        raise KeyError(step_id)

    def __str__(self) -> str:
        """Format a summary line followed by one line per step."""
        bound = ", ".join(f"{k}={v}" for k, v in sorted(self.bindings.items()))
        total = len(self.outcomes) + len(self.not_run)
        passed = sum(outcome.ok for outcome in self.outcomes)
        verdict = "ok" if self.ok else "FAILED"
        head = f"Replay {self.scenario.name!r}"

        if bound:
            head += f" with {bound}"

        lines = [f"{head}: {verdict} ({passed}/{total} steps ok)"]
        lines += [f"  {outcome}" for outcome in self.outcomes]

        if self.not_run:
            lines.append(f"  {'not run':<19} {', '.join(self.not_run)}")

        return "\n".join(lines)


def _observe(driver: Driver) -> tuple[ObservedState | None, str | None]:
    try:
        with span("clew.driver.observe"):
            return driver.observe(), None
    except DriverError as error:
        return None, f"observe failed: {error}"


def _run_step(step: Step, driver: Driver, on_missing: MissingRequirementHook | None) -> StepOutcome:
    before, error = _observe(driver)

    if before is None:
        return StepOutcome(step, StepStatus.DRIVER_ERROR, error=error)

    if step.wait_for_result:
        missing = before.missing(step.results_in)
        status = StepStatus.RESULT_NOT_REACHED if missing else StepStatus.OK

        return StepOutcome(step, status, missing, before=before, after=before)

    missing = before.missing(step.requires)

    if missing and on_missing and on_missing(step, missing, before):
        before, error = _observe(driver)

        if before is None:
            return StepOutcome(step, StepStatus.DRIVER_ERROR, error=error)

        missing = before.missing(step.requires)

    if missing:
        return StepOutcome(step, StepStatus.REQUIREMENT_MISSING, missing, before=before)

    try:
        with span("clew.driver.execute", clew_step_id=step.id):
            driver.execute(step.with_placements())
    except DriverError as exc:
        return StepOutcome(step, StepStatus.DRIVER_ERROR, error=str(exc), before=before)

    after, error = _observe(driver)

    if after is None:
        return StepOutcome(step, StepStatus.DRIVER_ERROR, error=error, before=before)

    if not_reached := after.missing(step.results_in):
        return StepOutcome(
            step, StepStatus.RESULT_NOT_REACHED, not_reached, before=before, after=after
        )

    return StepOutcome(step, StepStatus.OK, before=before, after=after)


def replay(
    scenario: Scenario,
    driver: Driver,
    bindings: Mapping[str, object] | None = None,
    *,
    resolver: SlotResolver | None = None,
    example: int | Mapping[str, str] | None = None,
    on_problem: OnProblem | str = OnProblem.STOP,
    on_missing: MissingRequirementHook | None = None,
) -> ReplayReport:
    """Bind ``scenario``'s slots (see ``clew.binding``) and walk its steps through ``driver``.

    Raises ``UnboundSlots`` before touching the driver if any slot has no value. Only
    ``DriverError`` from the driver is caught (as ``driver_error``); other exceptions propagate.
    """
    on_problem = OnProblem(on_problem)
    values = resolve_bindings(scenario, bindings, resolver=resolver, example=example)
    bound = bind_scenario(scenario, values)

    outcomes: list[StepOutcome] = []
    not_run: tuple[str, ...] = ()

    for index, step in enumerate(bound.steps):
        outcome = _run_step(step, driver, on_missing)
        outcomes.append(outcome)

        if not outcome.ok and on_problem is OnProblem.STOP:
            not_run = tuple(s.id for s in bound.steps[index + 1 :])

            break

    return ReplayReport(bound, values, tuple(outcomes), not_run, on_problem)
