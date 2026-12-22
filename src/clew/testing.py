"""Discover Gherkin scenario tests for pytest or Python's built-in unittest runner."""

from __future__ import annotations

import unittest
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from clew.binding import SlotResolver
from clew.loader import load_library
from clew.model import Scenario
from clew.plugins import Driver
from clew.replay import MissingRequirementHook, ReplayReport, replay
from clew.vocabulary import Vocabulary

__all__ = ["ScenarioTest", "discover_scenario_tests", "unittest_suite"]


@dataclass(frozen=True)
class ScenarioTest:
    """A scenario template and, for an outline, one zero-based Examples row."""

    stem: str
    scenario: Scenario
    example: int | None = None

    @property
    def id(self) -> str:
        return self.stem if self.example is None else f"{self.stem}-example-{self.example}"

    @property
    def example_bindings(self) -> Mapping[str, str]:  # noqa: DC08 - used by tests
        return {} if self.example is None else self.scenario.examples[self.example]

    def replay(
        self,
        driver: Driver,
        bindings: Mapping[str, object] | None = None,
        *,
        resolver: SlotResolver | None = None,
        on_missing: MissingRequirementHook | None = None,
    ) -> ReplayReport:
        """Run the test using normal replay binding precedence and fact checks."""
        return replay(
            self.scenario,
            driver,
            bindings,
            resolver=resolver,
            example=self.example,
            on_missing=on_missing,
        )


def discover_scenario_tests(
    directory: str | Path,
    *,
    pattern: str = "*",
    vocabulary: Vocabulary | None = None,
) -> tuple[ScenarioTest, ...]:
    """Load the scenario library and select tests by glob on relative stems, e.g. 'review/*'.

    Each plain scenario yields one test. Each Examples row yields its own test. Invalid
    files raise the same diagnostics as the runtime loader.
    """
    library = load_library(directory, vocabulary=vocabulary)
    return tuple(
        ScenarioTest(stem, scenario, example)
        for stem, scenario in library.items()
        if fnmatchcase(stem, pattern)
        for example in (range(len(scenario.examples)) if scenario.examples else (None,))
    )


class _UnittestScenarioCase(unittest.TestCase):
    def __init__(self, case: ScenarioTest, run: Callable[[ScenarioTest], ReplayReport]) -> None:
        super().__init__()
        self._case = case
        self._run = run

    def id(self) -> str:
        return self._case.id

    def __str__(self) -> str:
        return self.id()

    def runTest(self) -> None:  # noqa: DC04 - called by unittest
        report = self._run(self._case)
        self.assertTrue(report.ok, str(report))


def unittest_suite(
    cases: Iterable[ScenarioTest],
    run: Callable[[ScenarioTest], ReplayReport],
) -> unittest.TestSuite:
    """Wrap discovered tests for a module's `load_tests` hook.

    The callback prepares a fresh driver and returns the result of `case.replay(driver)`.
    Replay failures become unittest assertion failures with the step report.
    """
    return unittest.TestSuite(_UnittestScenarioCase(case, run) for case in cases)
