from pathlib import Path

import pytest

from clew.config import RankingConfig
from clew.evaluation import Guidance
from clew.matrix import conditions
from clew.pytest_plugin import discover_agent_tests

pytest_plugins = ["pytester"]
FIXTURES = Path(__file__).parent / "fixtures" / "good"


def test_discovery_expands_each_row_and_matrix():
    """Collect each example row and matrix combination as a distinct case."""
    attempts = discover_agent_tests(FIXTURES)
    assert len(attempts) == 18
    assert [a.guidance for a in attempts[:6]] == list(Guidance)
    assert attempts[-1].id == "review_version-example-1-action-explanation-run-1"
    cells = conditions(
        {"prompts": {"first": "Hello", "second": "Start"}},
        RankingConfig(),
        [("fake", "A"), ("fake", "B")],
        ["action", "explanation"],
    )
    selected = discover_agent_tests(FIXTURES, pattern="review_*", cells=cells, repeats=2)
    assert len({a.id for a in selected}) == 32
    assert selected[-1].condition == cells[-1]
    assert "model=B" in selected[-1].id and "prompt=second" in selected[-1].id
    assert selected[-1].repeat == 2
    for invalid in (
        dict(guidance=[]),
        dict(repeats=0),
        dict(guidance=["action", "action"]),
        dict(cells=cells, guidance=["action"]),
    ):
        with pytest.raises(ValueError):
            discover_agent_tests(FIXTURES, **invalid)


def test_plugin_collect_and_select(pytester, monkeypatch):
    """Allow individual scenarios to be discovered and selected through pytest."""
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    pytester.makeconftest('pytest_plugins = ["clew.pytest_plugin"]')
    pytester.makepyfile(
        test_agent=f"""
        import pytest

        @pytest.mark.clew_agentic({str(FIXTURES)!r}, repeats=2)
        def test_agent(clew_attempt):
            assert clew_attempt.id == "review_version-example-1-explanation-run-2"

        def test_unrelated():
            pass
        """
    )
    result = pytester.runpytest_subprocess("--collect-only", "-q", "--strict-markers")
    assert result.ret == 0
    expected = [
        f"test_agent.py::test_agent[{a.id}]" for a in discover_agent_tests(FIXTURES, repeats=2)
    ]
    assert result.stdout.lines[:36] == expected
    result = pytester.runpytest_subprocess(
        "test_agent.py::test_agent[review_version-example-1-explanation-run-2]"
    )
    result.assert_outcomes(passed=1)
