"""``clew bench``: speed and quality of the AI plugins, for any itemizer or judge (ours or yours).

Each case from a Gherkin case file (``Then path ...`` is the expected route) is run through:

* **itemizer**: ``itemize(request)`` is timed; the intents it returns are planned and the route
  compared with the expected one. Also reported: whether it kept the intent count and the
  identifiers (``sh0040``) from the request.
* **judge**: the case's own intents are planned with the judge forced on (a wide margin, so it
  is asked even when local ranking is confident). Compared with the same plan and no judge, this
  shows what the judge adds or breaks.

Two reference rows need no AI: ``whole-request`` (the request is one intent) and ``gold`` (the
case's own intents, no judge). They bound what an AI job can add.
"""

from __future__ import annotations

import dataclasses
import math
import re
import statistics
import time
from collections.abc import Callable, Sequence
from typing import TypedDict

from clew.config import RankingConfig
from clew.evaluation import Case
from clew.model import Step
from clew.planning import Planner
from clew.plugins import Itemizer, Judge
from clew.run_scoring import path_distance
from clew.telemetry import span

__all__ = [
    "BenchReport",
    "ItemizeRow",
    "JobSummary",
    "JudgeRow",
    "MakePlanner",
    "Reference",
    "Row",
    "Stats",
    "bench",
    "markdown",
]

_IDENT = re.compile(r"\b[A-Za-z]*\d+[A-Za-z0-9_]*\b")

MakePlanner = Callable[[RankingConfig, Itemizer | None, Judge | None], Planner]


class Stats(TypedDict, total=False):
    """Summary statistics of a set of measurements."""
    n: int
    mean: float
    median: float
    p95: float  # noqa: DC06 - key of a JSON record, read by name from stored data
    max: float


class ItemizeRow(TypedDict):
    """One case's itemizer result and timing."""
    intents: list[str]
    ms: float
    count_ok: bool  # noqa: DC06 - key of a JSON record, read by name from stored data
    ids_kept: bool  # noqa: DC06 - key of a JSON record, read by name from stored data
    plan_ok: bool  # noqa: DC06 - key of a JSON record, read by name from stored data
    distance: int


class JudgeRow(TypedDict):
    """One case's judge calls, timing and resulting plan."""
    calls: int  # noqa: DC06 - key of a JSON record, read by name from stored data
    ms: list[float]
    plan_ok: bool  # noqa: DC06 - key of a JSON record, read by name from stored data
    distance: int
    gold_plan_ok: bool  # noqa: DC06 - key of a JSON record, read by name from stored data


class Row(TypedDict, total=False):
    """The results of one repeat of one benchmark case."""
    case: str
    repeat: int
    itemize: ItemizeRow
    judge: JudgeRow


class JobSummary(TypedDict, total=False):
    """Latency and quality totals for the itemizer or the judge."""
    latency_ms: Stats
    calls_per_case: Stats  # noqa: DC06 - key of a JSON record, read by name from stored data
    plan_ok_rate: float | None  # noqa: DC06 - key of a JSON record, read by name from stored data
    count_ok_rate: float | None  # noqa: DC06 - key of a JSON record, read by name from stored data
    ids_kept_rate: float | None  # noqa: DC06 - key of a JSON record, read by name from stored data


class Reference(TypedDict, total=False):
    """Plan success rates measured without AI, for comparison."""
    cases: int
    whole_request_plan_ok_rate: float | None  # noqa: DC06 - key of a JSON record, read by name from stored data
    gold_intents_plan_ok_rate: float | None  # noqa: DC06 - key of a JSON record, read by name from stored data


class BenchReport(TypedDict):
    """The full benchmark result: per-job summaries, references and rows."""
    itemizer: JobSummary
    judge: JobSummary
    reference: Reference
    rows: list[Row]


class _TimedItemizer:
    def __init__(self, inner: Itemizer) -> None:
        self.inner = inner
        self.last_ms = 0.0
        self.last: list[str] = []

    def itemize(self, request: str) -> list[str]:
        t0 = time.perf_counter()

        with span("clew.plugin.itemizer", clew_request=request, clew_bench=True):
            self.last = self.inner.itemize(request)

        self.last_ms = (time.perf_counter() - t0) * 1000

        return self.last


class _TimedJudge:
    def __init__(self, inner: Judge) -> None:
        self.inner = inner
        self.ms: list[float] = []

    def judge(self, intent: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
        t0 = time.perf_counter()

        try:
            with span(
                "clew.plugin.judge",
                clew_intent=intent,
                clew_candidate_count=len(candidates),
                clew_bench=True,
            ):
                return self.inner.judge(intent, candidates)
        finally:
            self.ms.append((time.perf_counter() - t0) * 1000)


def _stats(values: Sequence[float]) -> Stats:
    if not values:
        return {}

    ordered = sorted(values)

    return {
        "n": len(ordered),
        "mean": statistics.fmean(ordered),
        "median": statistics.median(ordered),
        "p95": ordered[min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)],
        "max": ordered[-1],
    }


def _rate(flags: Sequence[bool]) -> float | None:
    return sum(flags) / len(flags) if flags else None


def bench(
    cases: Sequence[Case],
    make_planner: MakePlanner,
    *,
    itemizer: Itemizer | None = None,
    judge: Judge | None = None,
    repeats: int = 1,
    config: RankingConfig | None = None,
) -> BenchReport:
    """Measure the given plugins. Either may be omitted to measure only the other."""
    base = config or RankingConfig()
    forced = dataclasses.replace(base, judge_margin=10.0, judge_top_k=4, max_judge_calls=50)
    rows: list[Row] = []
    ref_whole: list[bool] = []
    ref_gold: list[bool] = []
    local = make_planner(base, None, None)

    for case in cases:
        whole = local.plan([case.request], case.state).path
        gold = local.plan(case.intents, case.state).path
        ref_whole.append(list(whole) == list(case.expected))
        ref_gold.append(list(gold) == list(case.expected))

        for repeat in range(repeats):
            row: Row = {"case": case.name, "repeat": repeat + 1}

            if itemizer:
                timed = _TimedItemizer(itemizer)
                intents = timed.itemize(case.request)
                path = make_planner(base, None, None).plan(intents, case.state).path
                joined = " ".join(intents).lower()
                row["itemize"] = {
                    "intents": intents,
                    "ms": timed.last_ms,
                    "count_ok": len(intents) == len(case.intents),
                    "ids_kept": all(i.lower() in joined for i in _IDENT.findall(case.request)),
                    "plan_ok": list(path) == list(case.expected),
                    "distance": path_distance(path, case.expected),
                }

            if judge:
                timed_judge = _TimedJudge(judge)
                path = make_planner(forced, None, timed_judge).plan(case.intents, case.state).path
                row["judge"] = {
                    "calls": len(timed_judge.ms),
                    "ms": timed_judge.ms,
                    "plan_ok": list(path) == list(case.expected),
                    "distance": path_distance(path, case.expected),
                    "gold_plan_ok": list(gold) == list(case.expected),
                }

            rows.append(row)

    item_rows = [r["itemize"] for r in rows if "itemize" in r]
    judge_rows = [r["judge"] for r in rows if "judge" in r]
    report: BenchReport = {"itemizer": {}, "judge": {}, "reference": {}, "rows": rows}

    if itemizer:
        report["itemizer"] = {
            "latency_ms": _stats([r["ms"] for r in item_rows]),
            "plan_ok_rate": _rate([r["plan_ok"] for r in item_rows]),
            "count_ok_rate": _rate([r["count_ok"] for r in item_rows]),
            "ids_kept_rate": _rate([r["ids_kept"] for r in item_rows]),
        }

    if judge:
        report["judge"] = {
            "latency_ms": _stats([ms for r in judge_rows for ms in r["ms"]]),
            "calls_per_case": _stats([float(r["calls"]) for r in judge_rows]),
            "plan_ok_rate": _rate([r["plan_ok"] for r in judge_rows]),
        }

    report["reference"] = {
        "cases": len(cases),
        "whole_request_plan_ok_rate": _rate(ref_whole),
        "gold_intents_plan_ok_rate": _rate(ref_gold),
    }

    return report


def markdown(report: BenchReport) -> str:
    """Format a benchmark report as a Markdown table."""

    def pct(value: float | None) -> str:
        return "-" if value is None else f"{100 * value:.0f}%"

    lines = [
        "| job | latency median ms (p95) | route ok | intent count ok | ids kept |",
        "|---|---|---|---|---|",
    ]
    ref = report["reference"]
    lines.append(
        f"| whole-request (no AI) | - | {pct(ref.get('whole_request_plan_ok_rate'))} | - | - |"
    )
    lines.append(
        f"| gold intents (no AI) | - | {pct(ref.get('gold_intents_plan_ok_rate'))} | - | - |"
    )

    for job, entry in (("itemizer", report["itemizer"]), ("judge", report["judge"])):
        if not entry:
            continue

        lat = entry.get("latency_ms", {})
        lines.append(
            f"| {job} | {lat.get('median', 0):.0f} ({lat.get('p95', 0):.0f}) "
            f"| {pct(entry.get('plan_ok_rate'))} | {pct(entry.get('count_ok_rate'))} "
            f"| {pct(entry.get('ids_kept_rate'))} |"
        )

    return "\n".join(lines)
