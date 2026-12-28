"""Compare two ways to handle Korean on a host's own scenarios and graded requests.

``examples`` keeps the English scenarios and their ``# example(ko):`` lines. ``model`` removes
every example line, because a step with examples never runs on a meaning score, and uses a
multilingual embedding model at several cutoffs. ``model, ending removed`` also drops the polite
Korean ending, which hides the meaning of a short request from that model. No AI is called.

Run from the host checkout with both packages on the path::

    python -m benchmarks.ranker.korean_host HOST.integration.thresholds:local_host
"""

from __future__ import annotations

import argparse
import shutil
import tempfile
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, cast
from unittest.mock import patch

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from clew.thresholds import ThresholdReport

from clew import _korean
from clew.index import Embedder
from clew.thresholds import ThresholdTest, run_thresholds

from .korean import MULTILINGUAL

CUTOFFS = (0.25, 0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.65, 0.7)
TUNING = (
    "bench",
    "capabilities_regression",
    "capabilities_fresh",
    "capabilities_blind",
    "tuning_extra",
)
WRITTEN = "written_by_model"
"""Requests by a language model that never saw an example line. Only ``korean_model`` uses them."""


def _copy_library(source: Path, target: Path, *, examples: bool) -> None:
    """Write each scenario file into `target`, dropping example lines unless wanted."""
    for path in source.iterdir():
        if path.suffix not in {".feature", ".yaml"}:
            continue

        lines = path.read_text(encoding="utf-8").splitlines()
        kept = [line for line in lines if examples or not line.lstrip().startswith("# example")]
        (target / path.name).write_text("\n".join(kept) + "\n", encoding="utf-8")


def scenarios(source: Path, target: Path, *, examples: bool) -> Path:
    """Copy the library, with or without its example lines."""
    target.mkdir()

    _copy_library(source, target, examples=examples)

    return target


# API-002: the helper hides this lookup from callers.
def grade(case: Mapping[str, object], same: Mapping[str, str]) -> str:  # colint: ignore[API-002]
    """Steps that do the same thing in two scenarios count as one."""
    wanted, actual = (
        [same.get(ref, ref) for ref in cast("Sequence[str]", case[key]) if ref != "GAP"]
        for key in ("expected", "actual")
    )

    if not wanted:
        return "refused" if not actual else "acted on an unsupported request"

    if actual == wanted and "GAP" not in cast("Sequence[str]", case["actual"]):
        return "right"

    return "missed" if set(actual) <= set(wanted) else "wrong"


def _run_reports(
    args: argparse.Namespace, files: Sequence[Path], work: Path
) -> dict[str, ThresholdReport]:
    """Run the threshold tests with example lines, the model, and the model without endings."""
    common = {
        "host": args.host,
        "cases": tuple(f for f in files if f.stem in TUNING),
        "holdout": tuple(f for f in files if f.stem not in TUNING),
    }
    authored = scenarios(args.scenarios, work / "examples", examples=True)
    # wanna-split: ignore[WS201] # a helper could not type the shared keyword arguments
    plain = scenarios(args.scenarios, work / "plain", examples=False)
    cutoffs = {f"cutoff {c}": {"min_meaning": c, "meaning_floor": c - 0.1} for c in CUTOFFS}
    model = ThresholdTest(plain, embeddings=MULTILINGUAL, candidates=cutoffs, **common)
    reports = {
        "examples": run_thresholds(ThresholdTest(authored, **common), work / "a", jobs=1),
        "model": run_thresholds(model, work / "b", jobs=1),
    }
    embed = Embedder.embed_queries

    def without_ending(self: Embedder, texts: list[str]) -> object:
        return embed(self, [_korean._ENDING.sub("", text.rstrip(" ?!.")) for text in texts])

    with patch.object(Embedder, "embed_queries", without_ending):
        reports["model, ending removed"] = run_thresholds(model, work / "c", jobs=1)

    return reports


def _print_reports(reports: Mapping[str, ThresholdReport], same: Mapping[str, str]) -> None:
    """Print the grade counts for the tuning and holdout cases of every row."""
    for name, report in reports.items():
        for row in report.rows:
            for part, held in (("tuning", False), ("holdout", True)):
                counts = Counter(grade(c, same) for c in row["cases"] if c["holdout"] == held)
                print(f"{name} / {row['name']} / {part}: {dict(sorted(counts.items()))}")


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("--scenarios", type=Path, default=Path("scenarios"))
    parser.add_argument("--requests", type=Path, default=Path("checks/korean"))
    parser.add_argument("--same", action="append", default=[], metavar="STEP=STEP")

    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    same = dict(pair.split("=") for pair in args.same)
    files = sorted(f for f in args.requests.resolve().glob("*.feature") if f.stem != WRITTEN)
    work = Path(tempfile.mkdtemp())
    reports = _run_reports(args, files, work)

    _print_reports(reports, same)

    shutil.rmtree(work)


if __name__ == "__main__":
    main()
