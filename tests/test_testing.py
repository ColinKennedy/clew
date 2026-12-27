"""The public scenario test API supports pytest parametrization and unittest discovery."""

from __future__ import annotations

import unittest
from pathlib import Path
from types import ModuleType

import pytest

from clew.model import Fact, ObservedState
from clew.testing import ScenarioTest, discover_scenario_tests, unittest_suite
from fakes import FakeDriver

FIXTURES = Path(__file__).parent / "fixtures" / "good"


def test_discover_scenarios_and_each_outline_example() -> None:
    """Discover plain scenarios and individual outline rows."""
    cases = discover_scenario_tests(FIXTURES)
    assert [case.id for case in cases] == [
        "plain",
        "review_version-example-0",
        "review_version-example-1",
    ]
    assert discover_scenario_tests(FIXTURES, pattern="review_*") == cases[1:]


@pytest.mark.parametrize(
    "case",
    discover_scenario_tests(FIXTURES, pattern="review_*"),
    ids=lambda case: case.id,
)
def test_outline_example(case: ScenarioTest) -> None:
    """Replay each outline row with its own bindings."""
    bindings = case.example_bindings
    state = ObservedState(
        visible=case.scenario.start,
        facts=frozenset(
            {
                Fact.of("logged_in"),
                Fact.of("selected", project=bindings["project"]),
                Fact.of("selected", shot=bindings["shot"]),
            }
        ),
    )
    report = case.replay(FakeDriver(state))
    assert report.ok, str(report)
    assert (
        report.bindings
        == {
            "review_version-example-0": {"project": "ORBIT", "shot": "sh0040", "version": "v003"},
            "review_version-example-1": {"project": "ORBIT", "shot": "sh0050", "version": "v001"},
        }[case.id]
    )


def test_unittest_load_tests_reports_each_result() -> None:
    """Report separate scenario results through unittest discovery."""
    module = ModuleType("scenario_tests")
    module.__dict__["load_tests"] = lambda *_: unittest_suite(
        discover_scenario_tests(FIXTURES), lambda case: case.replay(FakeDriver())
    )

    suite = unittest.defaultTestLoader.loadTestsFromModule(module)
    result = suite.run(unittest.TestResult())

    assert result.testsRun == 3
    assert not result.errors
    assert [test.id() for test, _ in result.failures] == [
        "review_version-example-0",
        "review_version-example-1",
    ]
    assert all("filter-shots" in trace and "logged_in" in trace for _, trace in result.failures)
