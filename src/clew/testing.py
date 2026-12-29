"""Discover Gherkin scenario tests for pytest or Python's built-in unittest runner."""

from __future__ import annotations

import unittest
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from logging import getLogger
from pathlib import Path

from clew.binding import SlotResolver
from clew.loader import load_library
from clew.model import Scenario
from clew.plugins import Driver
from clew.replay import MissingRequirementHook, ReplayReport, replay
from clew.telemetry import annotate, traced
from clew.visibility import Feature
from clew.visibility import visible_to as select_visible
from clew.vocabulary import Vocabulary

__all__ = ["ScenarioTest", "discover_scenario_tests", "unittest_suite"]

_LOG = getLogger(__name__)


@dataclass(frozen=True)
class ScenarioTest:
    """A scenario template and, for an outline, one zero-based Examples row."""

    stem: str
    scenario: Scenario
    example: int | None = None

    @property
    def id(self) -> str:
        """The file stem, plus the example number for an outline row."""
        return self.stem if self.example is None else f"{self.stem}-example-{self.example}"

    @property
    def example_bindings(self) -> Mapping[str, str]:  # noqa: DC08 - used by tests
        """The slot values of this example row, or none for a plain scenario."""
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


@traced("clew.testing.discover")
def discover_scenario_tests(
    directory: str | Path,
    *,
    pattern: str = "*",
    vocabulary: Vocabulary | None = None,
    visible_to: str | None = Feature.TEST,
) -> tuple[ScenarioTest, ...]:
    """Load the scenario library and select tests by glob on relative stems, e.g. 'review/*'.

    Each plain scenario yields one test. Each Examples row yields its own test. Invalid
    files raise the same diagnostics as the runtime loader. Pass ``visible_to=None`` to include
    hidden scenarios and rows.
    """
    library = load_library(directory, vocabulary=vocabulary)
    raw = {stem: scenario for stem, scenario in library.items() if fnmatchcase(stem, pattern)}
    selected = raw if visible_to is None else select_visible(raw, visible_to)
    row_feature = visible_to if visible_to in (Feature.TEST, Feature.AGENT) else None
    cases = tuple(
        ScenarioTest(stem, scenario, example)
        for stem, scenario in selected.items()
        for example in (range(len(scenario.examples)) if scenario.examples else (None,))
        if row_feature is None or example is None or not scenario.example_visibility
        or scenario.example_visibility[example].allows(row_feature)
    )
    hidden = sum(len(scenario.examples) or 1 for scenario in raw.values()) - len(cases)
    annotate(clew_feature=visible_to or "", clew_kept_count=len(cases), clew_hidden_count=hidden)

    if hidden:
        _LOG.debug('Visibility omitted %d cases from "%s" discovery', hidden, visible_to)

    return cases


def unittest_suite(
    cases: Iterable[ScenarioTest],
    run: Callable[[ScenarioTest], ReplayReport],
) -> unittest.TestSuite:
    """Wrap discovered tests for a module's `load_tests` hook.

    The callback prepares a fresh driver and returns the result of `case.replay(driver)`.
    Replay failures become unittest assertion failures with the step report.
    """
    return unittest.TestSuite(_UnittestScenarioCase(case, run) for case in cases)
