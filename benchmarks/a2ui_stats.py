"""Summarise host/benchmarks/a2ui_matrix.py results: A2UI route timings with a column per model.

Usage: python benchmarks/a2ui_stats.py benchmarks/results/e2e/a2ui-variants.json -o OUTPUT.md
Values are medians over the attempts that passed. The first table shows how many did.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections.abc import Callable, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import NotRequired, TypedDict, cast

ROUTES = MappingProxyType(
    {
        "a2ui": "Full session, A2UI JSON",
        "a2ui-slim": "Slim session, A2UI JSON",
        "a2ui-express": "Slim session, A2UI Express",
        "a2ui-macros": "Slim session, app-built UI",
    }
)
_LIST_TURN = 3  # the fourth message asks for a list of shots; the first three select a record


class Usage(TypedDict):
    """Token total of one prompt."""

    total_tokens: int


class Prompt(TypedDict):
    """One AI prompt's recorded usage."""

    usage: Usage


class Turn(TypedDict):
    """One turn: its time, time of the last UI update, and the usage of each prompt."""

    seconds: float
    last_ui_s: float
    ai_usage: list[Prompt]


class TokensReported(TypedDict):
    """Tokens the model reported producing."""

    output_tokens: int


class Run(TypedDict):
    """One attempt. An attempt that failed early has no measurements."""

    model: str
    mode: str
    passed: bool
    turns: NotRequired[list[Turn]]
    total_tokens: NotRequired[int]
    tokens_reported: NotRequired[TokensReported]
    cost_usd: NotRequired[float]
    error: NotRequired[str]


class Report(TypedDict):
    """The saved results file: every recorded run."""

    runs: list[Run]


def _total_wait(run: Run) -> float:
    return sum(turn["seconds"] for turn in run["turns"])


def _selection_wait(run: Run) -> float:
    return sum(turn["seconds"] for turn in run["turns"][:_LIST_TURN])


def _selection_tokens(run: Run) -> float:
    return sum(
        prompt["usage"]["total_tokens"]
        for turn in run["turns"][:_LIST_TURN]
        for prompt in turn["ai_usage"]
    )


def _wait_after_ui(run: Run) -> float:
    return sum(turn["seconds"] - turn["last_ui_s"] for turn in run["turns"])


def _output_tokens(run: Run) -> float:
    return run["tokens_reported"]["output_tokens"]


# Stays here because it needs _output_tokens and _selection_tokens at import.
METRICS: tuple[tuple[str, Callable[[Run], float], str], ...] = (  # colint: ignore[STY-004]
    ("Total wait, all four turns", _total_wait, "{:.1f} s"),
    ("Total wait, the three selections", _selection_wait, "{:.1f} s"),
    ("List turn: list appears", lambda run: run["turns"][_LIST_TURN]["last_ui_s"], "{:.1f} s"),
    (
        "List turn: chat control returns",
        lambda run: run["turns"][_LIST_TURN]["seconds"],
        "{:.1f} s",
    ),
    ("Chat still locked after the UI is ready, all four turns", _wait_after_ui, "{:.1f} s"),
    ("Total tokens, all four turns", lambda run: run["total_tokens"], "{:,.0f}"),
    ("Total tokens, the three selections", _selection_tokens, "{:,.0f}"),
    ("Output tokens, all four turns", _output_tokens, "{:,.0f}"),
    ("Estimated cost, all four turns", lambda run: run["cost_usd"], "${:.4f}"),
)


def _table(title: str, models: tuple[str, ...], cell: Callable[[str, str], str]) -> str:
    rows = (
        f"| {label} | " + " | ".join(cell(mode, model) for model in models) + " |"
        for mode, label in ROUTES.items()
    )
    lines = [
        f"### {title}",
        "",
        "| Route | " + " | ".join(models) + " |",
        "|---" + "|---:" * len(models) + "|",
        *rows,
    ]

    return "\n".join(lines) + "\n"


def _load(path: Path) -> Report:
    return cast(Report, json.loads(path.read_text(encoding="utf-8")))


def markdown(runs: Sequence[Run]) -> str:
    """One Markdown table per metric. A route with no passing attempt on a model shows "-"."""
    models = tuple(dict.fromkeys(run["model"] for run in runs))

    def select(mode: str, model: str) -> list[Run]:
        return [run for run in runs if run["mode"] == mode and run["model"] == model]

    def passed(mode: str, model: str) -> str:
        group = select(mode, model)

        return f"{sum(run['passed'] for run in group)} / {len(group)}"

    def median(
        measure: Callable[[Run], float], render: Callable[[float], str]
    ) -> Callable[[str, str], str]:
        def cell(mode: str, model: str) -> str:
            values = [measure(run) for run in select(mode, model) if run["passed"]]

            return render(statistics.median(values)) if values else "-"

        return cell

    tables = [_table("Attempts passed", models, passed)]
    tables += [
        _table(title, models, median(measure, style.format)) for title, measure, style in METRICS
    ]

    return "\n".join(tables)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    text = markdown(_load(args.report)["runs"])
    print(text)

    if args.output:
        args.output.write_text(text, encoding="utf-8")
