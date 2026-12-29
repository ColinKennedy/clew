"""Tests for the agent tests that the pytest plugin discovers."""

from __future__ import annotations

from pathlib import Path

import pytest

from clew.config import RankingConfig
from clew.evaluation import Guidance
from clew.matrix import conditions
from clew.pytest_plugin import discover_agent_tests

pytest_plugins = ["pytester"]
FIXTURES = Path(__file__).parent / "fixtures" / "good"


def test_discovery_expands_each_row_and_matrix() -> None:
    """Collect each example row and matrix combination as a distinct case."""
    attempts = discover_agent_tests(FIXTURES)
    assert 18 == len(attempts)
    assert [a.guidance for a in attempts[:6]] == list(Guidance)
    assert "review_version-example-1-action-explanation-run-1" == attempts[-1].id
    # wanna-split: ignore[WS201]  # the matrix and its asserts are the test
    cells = conditions(
        {"prompts": {"first": "Hello", "second": "Start"}},
        RankingConfig(),
        [("fake", "A"), ("fake", "B")],
        ["action", "explanation"],
    )
    selected = discover_agent_tests(FIXTURES, pattern="review_*", cells=cells, repeats=2)
    assert 32 == len({a.id for a in selected})
    assert selected[-1].condition == cells[-1]
    assert "model=B" in selected[-1].id and "prompt=second" in selected[-1].id
    assert 2 == selected[-1].repeat

    with pytest.raises(ValueError):
        discover_agent_tests(FIXTURES, guidance=[])

    with pytest.raises(ValueError):
        discover_agent_tests(FIXTURES, repeats=0)

    with pytest.raises(ValueError):
        discover_agent_tests(FIXTURES, guidance=["action", "action"])

    with pytest.raises(ValueError):
        discover_agent_tests(FIXTURES, cells=cells, guidance=["action"])


def test_plugin_collect_and_select(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Allow individual scenarios to be discovered and selected through pytest."""
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    pytester.makeconftest('pytest_plugins = ["clew.pytest_plugin"]')
    pytester.makepyfile(
        test_agent=f"""
        import pytest

        from clew.pytest_plugin import AgentTest

        @pytest.mark.clew_agentic({str(FIXTURES)!r}, repeats=2)
        def test_agent(clew_attempt: AgentTest) -> None:
            '''Run only the selected guidance and repeat combination.'''
            assert clew_attempt.id == "review_version-example-1-explanation-run-2"

        def test_unrelated() -> None:
            '''Keep unrelated tests independent of the agent fixture.'''
            pass
        """
    )
    result = pytester.runpytest_subprocess("--collect-only", "-q", "--strict-markers")
    assert 0 == result.ret
    expected = [
        f"test_agent.py::test_agent[{a.id}]" for a in discover_agent_tests(FIXTURES, repeats=2)
    ]
    assert result.stdout.lines[:36] == expected
    result = pytester.runpytest_subprocess(
        "test_agent.py::test_agent[review_version-example-1-explanation-run-2]"
    )
    result.assert_outcomes(passed=1)
