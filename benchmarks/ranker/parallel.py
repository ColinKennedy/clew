"""Time complete public API calls including embedding, spawning and pool shutdown."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from clew.model import Scenario

from time import perf_counter

from benchmarks.host_fixture import host_module

from clew.evaluation import Case, ranker_weight_effects, write_json
from clew.index import SearchIndex
from clew.loader import load_library
from clew.testing import discover_scenario_tests


def inputs(root: Path, artifact: Path) -> tuple[list[Case], dict[str, Scenario], SearchIndex]:
    replay_workflow = host_module("integration.scenario_replay").replay_workflow

    library = load_library(root)
    index = SearchIndex.load(artifact)

    if problems := index.verify(library):
        raise ValueError(problems)

    cases = [Case.from_replay(t, replay_workflow(root, t)) for t in discover_scenario_tests(root)]

    if index.embed_queries([cases[0].intents[0]]) is None:
        raise ValueError("This comparison requires a local embedding model")

    return cases, library, index


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("artifact", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    cases, library, index = inputs(args.root, args.artifact)
    times: dict[int, list[float]] = {1: [], args.jobs: []}
    reference = None

    for repeat in range(3):
        for jobs in (1, args.jobs) if repeat % 2 == 0 else (args.jobs, 1):
            start = perf_counter()
            rows = ranker_weight_effects(cases, library, index, jobs=jobs)
            seconds = perf_counter() - start
            times[jobs].append(seconds)
            print(f"{jobs} workers, {len(rows) * len(cases)} plans, {seconds:.3f}s", flush=True)

            if reference is None:
                reference = rows
            elif rows != reference:
                raise AssertionError("Ordered reports differ")

    speedup = median(times[1]) / median(times[args.jobs])
    print(f"Median speedup {speedup:.2f}x")
    write_json(args.output, dict(seconds=times, speedup=speedup, points=reference))


if __name__ == "__main__":
    main()
