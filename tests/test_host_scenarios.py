"""Exercise the sibling host scenario suite from clewkit's test run."""
from __future__ import annotations

from importlib import import_module

import pytest
from benchmarks.host_fixture import HOST_ROOT, package_name

from clew.testing import discover_scenario_tests

SCENARIOS = HOST_ROOT / "scenarios"
SUITE = HOST_ROOT / "scenario_tests"
CASES = discover_scenario_tests(SCENARIOS) if SUITE.is_dir() else ()


@pytest.mark.parametrize("case", CASES, ids=[case.id for case in CASES])
def test_host_scenario(case: object, monkeypatch: pytest.MonkeyPatch) -> None:
    """Replay each discovered scenario through the sibling host's driver."""
    monkeypatch.syspath_prepend(str(HOST_ROOT))
    run_scenario = import_module(f"scenario_tests.test_{package_name()}_scenarios").run_scenario

    report = run_scenario(case)
    assert report.ok, str(report)
