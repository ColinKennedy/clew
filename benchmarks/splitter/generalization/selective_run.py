"""Measure the selective splitter on the same 433 QML screens as classic."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .production import ProductionResult

from clew.local_llm import LocalLLM, OpenAICompatBackend

from .batched import SUCCESS, delegated_cases, save_table, timing
from .fixtures import archive_cases, paired_cases, reference_cases
from .matching_trials import TRIALS
from .production import trial
from .selective import (
    CautiousPlanner,
    DelegatedPlanner,
    HybridPlanner,
    LocalSplitPlanner,
    ReorderedPlanner,
    SelectivePlanner,
)
from .wording_checks import wording_checks

VARIANTS = {
    "filter": SelectivePlanner,
    "reordered": ReorderedPlanner,
    "guarded": CautiousPlanner,
    "local": LocalSplitPlanner,
    "hybrid": HybridPlanner,
    "delegated": DelegatedPlanner,
    **TRIALS,
}


def compare(path: Path, files: Sequence[Path]) -> None:
    """Check request identity and compare each completion to the original classic audit."""
    modes = ("filter", "guarded", "hybrid")
    runs = [
        [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines()]
        for source in files
    ]
    pairs = [dict(zip(modes, group, strict=True)) for group in zip(*runs, strict=True)]

    with Path(__file__).with_name("batch-audit.tsv").open(encoding="utf-8", newline="") as src:
        baseline = list(csv.DictReader(src, delimiter="\t"))

    for old, pair in zip(baseline, pairs, strict=True):
        for mode, row in pair.items():
            key = "-".join(v for v in (row["group"], row["suite"], row["case"]) if v)

            if (
                key != old["case"]
                or str(row["supported"]) != old["supported"]
                or row["variant"] != mode
            ):
                raise ValueError(f"Incompatible inputs for {mode} at {key}")

            if old["classic_outcome"] in SUCCESS and (
                row["outcome"] not in SUCCESS or row["review"]
            ):
                print(mode, "lost automatic completion", key)

    save_table(pairs, path, modes)


def _warmed_model(args: argparse.Namespace) -> LocalLLM:
    """Load the local model and stop if its warmup fails."""
    model = LocalLLM(OpenAICompatBackend(base_url=args.url, model=args.model))
    model.itemize("warm up the local model")

    if model.stats["itemize_failed"]:
        raise SystemExit("The requested backend failed its warmup")

    return model


def _run_trials(args: argparse.Namespace, model: LocalLLM) -> list[ProductionResult]:
    """Run the chosen cases, writing each row with its model call counts."""
    def calls(job: str) -> int:
        return len(model.latency_ms[job])

    if args.delegated:
        cases = list(delegated_cases())
    elif args.wording:
        cases = list(wording_checks())
    else:
        cases = [*reference_cases(), *archive_cases(), *paired_cases()]

    results = []

    with args.output.open("x", encoding="utf-8") as stream:
        for i, case in enumerate(cases, 1):
            splits, judgments = calls("itemize"), calls("judge")
            row = trial(case, reasoner=model, planner_class=VARIANTS[args.variant])
            row["variant"] = args.variant
            row["splits"] = calls("itemize") - splits
            row["judgments"] = calls("judge") - judgments
            row.setdefault("outcome", row["grade"])
            results.append(row)
            print(json.dumps(row, ensure_ascii=False), file=stream, flush=True)

            if i % 25 == 0:
                print(i, len(cases), flush=True)

    return results


def _print_summary(model: LocalLLM, results: Sequence[ProductionResult]) -> None:
    """Print the outcomes, model calls and timing of a live run."""
    splits, judgments = (len(model.latency_ms[job]) for job in ("itemize", "judge"))
    print("Results", Counter(r["outcome"] for r in results))
    print("Automatic", sum(r["outcome"] in SUCCESS and not r["review"] for r in results))
    print("Splits", splits - 1, "judgments", judgments, "failures", model.stats)
    print("All", timing(results))
    print("Supported", timing([r for r in results if r["supported"]]))
    print("Unsupported", timing([r for r in results if not r["supported"]]))


def _make_parser() -> argparse.ArgumentParser:
    """Describe the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--url")
    parser.add_argument("--model")
    parser.add_argument("--variant", choices=VARIANTS, default="guarded")
    subset = parser.add_mutually_exclusive_group()
    subset.add_argument("--delegated", action="store_true", help="Use only the 12 choice probes")
    subset.add_argument("--wording", action="store_true", help="Check the new matches on screen")
    parser.add_argument("--compare", nargs=3, type=Path, metavar=("FILTER", "GUARDED", "HYBRID"))

    return parser


def main() -> None:
    """Run the trials live, or compare two saved runs."""
    parser = _make_parser()
    args = parser.parse_args()

    if args.compare:
        compare(args.output, args.compare)

        return

    if not args.url or not args.model:
        parser.error("Supply --url and --model for a live run")

    model = _warmed_model(args)

    results = _run_trials(args, model)

    _print_summary(model, results)


if __name__ == "__main__":
    main()
