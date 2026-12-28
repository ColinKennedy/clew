"""A2UI route tables: medians per model. Failed attempts are counted and left out of timings."""

from benchmarks.a2ui_stats import Run, Turn, markdown


def _run(model: str, mode: str, list_seconds: float, *, passed: bool = True) -> Run:
    selection: Turn = {
        "seconds": 1.0,
        "last_ui_s": 0.5,
        "ai_usage": [{"usage": {"total_tokens": 500}}],
    }

    return {
        "model": model,
        "mode": mode,
        "passed": passed,
        "turns": [
            selection,
            selection,
            selection,
            {**selection, "seconds": list_seconds, "last_ui_s": 1.5},
        ],
        "total_tokens": 2000,
        "tokens_reported": {"output_tokens": 100},
        "cost_usd": 0.01,
    }


def test_tables_have_a_column_per_model_and_skip_failed_attempts() -> None:
    """Keep slow or incomplete failures out of the medians while still counting them."""
    failed_early: Run = {"model": "opus", "mode": "a2ui", "passed": False, "error": "timed out"}
    text = markdown(
        {
            "runs": [
                _run("haiku", "a2ui", 2.0),
                _run("haiku", "a2ui", 4.0),
                _run("haiku", "a2ui", 90.0, passed=False),
                failed_early,
            ]
        }
    )
    tables = {part.splitlines()[0]: part.splitlines() for part in text.split("### ")[1:]}

    assert tables["Attempts passed"][2] == "| Route | haiku | opus |"
    assert tables["Attempts passed"][4] == "| Full session, A2UI JSON | 2 / 3 | 0 / 1 |"
    assert tables["Total wait, all four turns"][4] == "| Full session, A2UI JSON | 6.0 s | - |"
    assert tables["List turn: chat control returns"][4] == "| Full session, A2UI JSON | 3.0 s | - |"
    selection_tokens = tables["Total tokens, the three selections"]
    assert selection_tokens[4] == "| Full session, A2UI JSON | 1,500 | - |"
