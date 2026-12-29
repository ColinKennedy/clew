"""Opt-in pytest collection for host-run agent evaluations."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import pytest

from clew.evaluation import Agent, Case, Guidance, Result, evaluate
from clew.matrix import Condition
from clew.planning import Planner
from clew.replay import ReplayReport
from clew.telemetry import span, traced
from clew.testing import ScenarioTest, discover_scenario_tests
from clew.visibility import Feature
from clew.vocabulary import Vocabulary

__all__ = ["AgentTest", "discover_agent_tests", "pytest_configure", "pytest_generate_tests"]


@dataclass(frozen=True)
class AgentTest:
    """One independently selectable attempt. The host supplies fresh app and agent state."""

    scenario: ScenarioTest
    guidance: Guidance
    repeat: int
    condition: Condition | None = None

    @property
    def id(self) -> str:
        """The pytest ID built from the scenario, guidance, condition and repeat."""
        parts = [self.scenario.id, self.guidance.value]

        if self.condition:
            parts.extend(
                f"{quote(key, safe='')}={quote(value, safe='')}"
                for key, value in sorted(self.condition.label.items())
            )

        return "-".join([*parts, f"run-{self.repeat}"])

    @traced("clew.pytest.run")
    def run(
        self, planner: Planner, report: ReplayReport, agent: Agent, *, min_route_score: float = 1.0
    ) -> Result:
        """Grade one fresh agent session against the successful reference replay."""
        case = Case.from_replay(self.scenario, report)

        with span("clew.pytest.agent", clew_attempt=self.id):
            [row] = evaluate(
                [case],
                planner,
                agent=agent,
                guidance=[self.guidance],
                label=self.condition.label if self.condition else None,
                min_route_score=min_route_score,
                cache_steps=False,
            )

        row["repeat"] = self.repeat
        grade = row["grade"]

        if "error" in row or not grade["passed"]:
            raise AssertionError(
                f"{self.id}: expected {row['expected']}, got {row['actual']}, grade {grade}"
                + (f", {row['error']}" if "error" in row else "")
            )

        return row


@traced("clew.pytest.discover")
def discover_agent_tests(
    directory: str | Path,
    *,
    pattern: str = "*",
    vocabulary: Vocabulary | None = None,
    guidance: Sequence[Guidance | str] | None = None,
    cells: Sequence[Condition] | None = None,
    repeats: int = 1,
) -> tuple[AgentTest, ...]:
    """Cross scenario rows with all six modes, selected modes or explicit matrix cells."""
    if repeats < 1:
        raise ValueError("repeats must be positive")

    variants: list[tuple[Guidance, Condition | None]]

    if cells is not None:  # colint: ignore[API-006] - empty is not None
        if guidance is not None:  # colint: ignore[API-006] - empty is not None
            raise ValueError("matrix cells already specify guidance")

        variants = [(cell.guidance, cell) for cell in cells]
    else:
        variants = [(Guidance(mode), None) for mode in (Guidance if guidance is None else guidance)]

    if not variants:
        raise ValueError("select at least one guidance mode or matrix cell")

    scenarios = discover_scenario_tests(
        directory, pattern=pattern, vocabulary=vocabulary, visible_to=Feature.AGENT
    )
    attempts = tuple(
        AgentTest(scenario, mode, repeat, cell)
        for scenario in scenarios
        for mode, cell in variants
        for repeat in range(1, repeats + 1)
    )

    if len({attempt.id for attempt in attempts}) != len(attempts):
        raise ValueError("agent test IDs must be unique")

    return attempts


def pytest_configure(config: pytest.Config) -> None:
    """Register the ``clew_agentic`` marker."""
    config.addinivalue_line(
        "markers", "clew_agentic(directory, **options): discover ClewKit agent attempts"
    )


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    """Parametrize ``clew_attempt`` for tests marked ``clew_agentic``."""
    marker = metafunc.definition.get_closest_marker("clew_agentic")

    if marker is None:
        return

    if "clew_attempt" not in metafunc.fixturenames:
        raise pytest.UsageError("clew_agentic requires the clew_attempt argument")

    with span("clew.pytest.collect"):
        attempts = discover_agent_tests(*marker.args, **marker.kwargs)
        metafunc.parametrize("clew_attempt", attempts, ids=[attempt.id for attempt in attempts])
