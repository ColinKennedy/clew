"""Warm, rotating wall-clock measurements. End-to-end plays are in ui.py."""

from __future__ import annotations

import argparse
import gc
import json
from collections import defaultdict
from collections.abc import Iterable
from math import ceil
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from typing import TYPE_CHECKING, TypeVar, overload

if TYPE_CHECKING:
    from collections.abc import Mapping

    from clew.ranking import Library

    from .report import Record

from benchmarks.host_fixture import host_module

from ..e2e.pipeline import load_set
from .engine import METHODS, Matcher, sources
from .text import SELECTION, make_entries

TRIALS = ("previous", "without_questions", "all", "lean")

_T = TypeVar("_T")


def stats(samples: Iterable[float]) -> dict[str, int | float]:
    """Count, median and 90th percentile, or nothing without samples."""
    ordered = sorted(samples)

    if not ordered:
        return {}

    return {
        "n": len(ordered),
        "median": round(median(ordered), 5),
        "p90": round(ordered[ceil(0.9 * len(ordered)) - 1], 5),
    }


@overload
def rotated(group: tuple[_T, ...], i: int) -> tuple[_T, ...]: ...


@overload
def rotated(group: list[_T], i: int) -> list[_T]: ...


def rotated(group: tuple[_T, ...] | list[_T], i: int) -> tuple[_T, ...] | list[_T]:
    """Rotate the group left by `i` places."""
    i = i % len(group)

    if isinstance(group, tuple):
        return group[i:] + group[:i]

    return group[i:] + group[:i]


def _time_index_builds(lib: Library) -> tuple[dict[str, list[float]], dict[str, Matcher]]:
    """Time building each method's matcher, dropping the first two rounds as warm-up."""
    build: defaultdict[str, list[float]] = defaultdict(list)
    models: dict[str, Matcher] = {}

    for i in range(32):
        for method in rotated(TRIALS, i):
            gc.collect()
            start = perf_counter_ns()
            engine = Matcher(
                lib,
                make_entries(lib.steps.items()),
                METHODS[method],
                sources() if method != "previous" else None,
            )
            end = perf_counter_ns()

            if i >= 2:
                build[method].append((end - start) / 1e6)

            models[method] = engine

    return build, models


def time_local() -> object:
    """Time index builds and warm matching for each method."""
    # NOTE: `fast_path_fixtures` needs the optional host checkout, so it is imported only when this
    # runs.
    from fast_path_fixtures import study_library

    DataService = host_module("data.service").DataService

    lib = study_library()
    data = DataService()
    build, models = _time_index_builds(lib)

    requests = [c.text for c in load_set("paraphrase-holdout")]

    # Cold compilation and imports are not part of warm per-request time.
    for model in models.values():
        for request in requests:
            model.match(request, data, SELECTION)

    raw: dict[str, dict[str, list[float]]] = {m: defaultdict(list) for m in TRIALS}

    for i in range(24):
        for j, request in enumerate(rotated(requests, i)):
            for method in rotated(TRIALS, i + j):
                model = models[method]
                t0 = perf_counter_ns()
                model.match(request, data, SELECTION)
                raw[method][request].append((perf_counter_ns() - t0) / 1e6)

    return {
        "index_ms": {k: stats(v) for k, v in build.items()},
        "matcher_ms": {k: stats([median(v) for v in rows.values()]) for k, rows in raw.items()},
        "calls_per_input": 24,
    }


def _group_samples(
    baseline: str, rows: list[Record]
) -> dict[str, dict[str, dict[tuple[str, str, str], list[float]]]]:
    """Collect each request's times by outcome category, then by method and metric."""
    groups: dict[str, dict[str, dict[tuple[str, str, str], list[float]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    done = {"exact", "satisfied"}

    for row in rows:
        key = (row["group"], row["suite"], row["case"])
        methods = row["methods"]
        old = methods[baseline]["grade"]
        new = methods["all"]["grade"]

        if old in done and new in done:
            category = "common"
        elif old == "deferred" and new in done:
            category = "new"
        elif old == "deferred" and new == "deferred":
            category = "deferred"
        else:
            raise ValueError(f"Unexpected comparison {key}: {old}, {new}")

        for group in (category, category + "_" + row["group"], "supported"):
            for name, result in methods.items():
                for metric in ("ms", "match_ms"):
                    groups[group][name + "_" + metric][key].append(result[metric])

    return groups


def _summarize_groups(
    baseline: str, groups: Mapping[str, Mapping[str, Mapping[tuple[str, str, str], list[float]]]]
) -> Record:
    """Summarize per-request medians, plus the paired change for requests both sides finished."""
    output: Record = {}

    for group, metrics in groups.items():
        output[group] = {}

        for name, by_case in metrics.items():
            output[group][name] = stats([median(values) for values in by_case.values()])

    if "common" in groups:
        common = groups["common"]
        # The difference of two medians and the median change for one
        # request need not coincide. Report both and show the spread.
        changes = [
            median(common["all_ms"][key]) - median(values)
            for key, values in common[baseline + "_ms"].items()
        ]
        output["paired_changes"] = dict(
            n=len(changes),
            median_change_ms=round(median(changes), 5),
            slower_over_10_ms=sum(x > 10 for x in changes),
            faster_over_10_ms=sum(x < -10 for x in changes),
        )

    return output


def paired_timing(rows: list[Record], baseline: str = "without_questions") -> Record:
    """Compare each method's timings with the baseline's."""
    groups = _group_samples(baseline, rows)

    return _summarize_groups(baseline, groups)


def slowdowns(matcher_ms: Record, common: Record, baseline: str = "without_questions") -> list[str]:
    """List the metrics where `all` is clearly slower than the baseline."""
    flags = []

    for metric, source, old, new, tolerance in (
        ("match", matcher_ms, baseline, "all", 2),
        ("end_to_end", common, baseline + "_ms", "all_ms", 10),
    ):
        for quantile in ("median", "p90"):
            a, b = source[old][quantile], source[new][quantile]

            if b - a > tolerance and b > 1.1 * a:
                flags.append(f"{metric}-{quantile}")

    return flags


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    local = time_local()
    (args.output / "local-time.json").write_text(
        json.dumps(local, indent=2) + "\n", encoding="utf-8"
    )
    print(local)
