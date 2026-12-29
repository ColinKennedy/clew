"""Summarise host/benchmarks/latency.py result files into one statistics table.

Usage: python benchmarks/e2e_stats.py benchmarks/results/e2e -o benchmarks/results/e2e/stats.md
Rows: Agent with A2UI tools, clewkit + Claude splitter (live.json), clewkit + local model on CPU/GPU
(live-localsplit-*.json, split into first request after server start and steady state).
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import NotRequired, TypedDict, cast


class Phases(TypedDict, total=False):
    """Planning time recorded for one run."""

    plan_total_ms: float


class Run(TypedDict):
    """One live run: wall time, outcome, mode and repeat number."""

    wall_s: float
    phases_ms: NotRequired[Phases]
    ok: bool
    mode: str
    repeat: int


class Input(TypedDict):
    """A results file holding recorded runs."""

    runs: list[Run]


class StatsRow(TypedDict):
    """Summary statistics of one setup's runs."""

    label: str
    n: int
    median: float
    mean: float
    sd: float
    min: float
    p95: float
    max: float
    plan_median: float
    ok: int


def _p95(xs: list[float]) -> float:
    s = sorted(xs)

    return s[min(len(s) - 1, round(0.95 * (len(s) - 1) + 0.4999))]


def _row(label: str, runs: list[Run]) -> StatsRow:
    w = [r["wall_s"] for r in runs]
    ph = [r.get("phases_ms", {}).get("plan_total_ms", 0) / 1000 for r in runs]

    return {
        "label": label,
        "n": len(w),
        "median": statistics.median(w),
        "mean": statistics.fmean(w),
        "sd": statistics.stdev(w) if len(w) > 1 else 0.0,
        "min": min(w),
        "p95": _p95(w),
        "max": max(w),
        "plan_median": statistics.median(ph),
        "ok": sum(bool(r["ok"]) for r in runs),
    }


def _load(path: Path) -> Input:
    return cast(Input, json.loads(path.read_text(encoding="utf-8")))


def rows(folder: Path) -> list[StatsRow]:
    """Summarize the live result files in `folder`, one row per setup."""
    out = []
    live = _load(folder / "live.json")["runs"]
    out.append(_row("Agent with A2UI tools", [r for r in live if r["mode"] == "a2ui"]))
    out.append(_row("clewkit + Claude splitter", [r for r in live if r["mode"] == "clew"]))

    for dev in ("cpu", "gpu"):
        runs = _load(folder / f"live-localsplit-{dev}.json")["runs"]
        out.append(_row(f"clewkit + local 2B, {dev.upper()}, all", runs))
        out.append(_row(f"  first request ({dev.upper()})", [r for r in runs if r["repeat"] == 0]))
        out.append(_row(f"  steady state ({dev.upper()})", [r for r in runs if r["repeat"] > 0]))

    return out


def markdown(table: list[StatsRow]) -> str:
    """Format the summary rows as a Markdown table."""
    head = (
        "| Setup | n | median s | mean s | sd | min | p95 | max | plan median "
        "s | end state |\n|---|---|---|---|---|---|---|---|---|---|\n"
    )
    body = "".join(
        f"| {r['label']} | {r['n']} | {r['median']:.2f} | "
        f"{r['mean']:.2f} | {r['sd']:.2f} | {r['min']:.2f} | "
        f"{r['p95']:.2f} | {r['max']:.2f} | {r['plan_median']:.2f} | {r['ok']} / {r['n']} |\n"
        for r in table
    )

    return head + body


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("-o", "--output", type=Path)
    a = ap.parse_args()
    t = rows(a.folder)
    md = markdown(t)
    print(md)

    if a.output:
        a.output.write_text(md, encoding="utf-8")
        a.output.with_suffix(".json").write_text(json.dumps(t, indent=1), encoding="utf-8")
