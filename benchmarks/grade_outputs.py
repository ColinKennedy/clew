"""Blind AI grading of itemizer outputs from `slm_matrix.py` results.

For each case, every model's split of the request is shown to Claude with anonymous labels in a
random
order; Claude scores each 1-5 for faithfulness, minimality and kept identifiers. Scores are
averaged per model.
Uses the `claude` CLI in print mode (spends subscription tokens: one call per case).
"""

from __future__ import annotations

import argparse
import json
import random
import re
import statistics
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from concurrent.futures import ThreadPoolExecutor

from benchmarks.host_fixture import HOST_ROOT

from clew.evaluation import load_cases

PROMPT = (
    "You are grading how well different systems split a user's request about a "
    "desktop app into ordered UI intents.\n"
    "Request: {request}\n"
    "Each candidate is a list of intents. Score each 1-5:\n"
    "5 = every distinct thing the user asked for appears once, in order, nothing "
    "invented, names/ids kept verbatim.\n"
    "3 = usable but merged, split too finely, or reworded in a way that may lose "
    "meaning.\n"
    "1 = wrong, missing parts, invented steps, or garbled.\n"
    "Candidates:\n"
    "{candidates}\n"
    "Reply with ONLY a JSON object mapping each label to its integer score, for "
    'example {{"A": 5, "B": 2}}.'
)


def _read_outputs(matrix_dir: Path) -> dict[str, dict[str, list[str]]]:
    """Collect each case's intents by model from the matrix files."""
    outputs: dict[str, dict[str, list[str]]] = defaultdict(
        dict
    )  # case -> model -> intents (first repeat, gpu else cpu)

    for path in sorted(matrix_dir.glob("*.json")):
        model, device = path.stem.rsplit(".", 1)

        for row in json.loads(path.read_text(encoding="utf-8"))["rows"]:
            if (
                row.get("repeat") == 1
                and "itemize" in row
                and (device == "gpu" or model not in outputs[row["case"]])
            ):
                outputs[row["case"]][model] = row["itemize"]["intents"]

    return outputs


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    ap = argparse.ArgumentParser()
    ap.add_argument("matrix_dir", type=Path)
    ap.add_argument("-o", "--output", type=Path, required=True)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument(
        "--cases",
        type=Path,
        default=HOST_ROOT / "checks" / "bench.feature",
    )
    args = ap.parse_args()

    return args


def main() -> int:
    """Grade the saved model outputs of a matrix run and write the scores."""
    args = _parse_args()
    outputs = _read_outputs(args.matrix_dir)

    requests = {}

    for c in load_cases(args.cases):
        requests[c.name] = c.request

    scores: dict[str, list[int]] = defaultdict(list)
    detail = {}

    def grade(case: str) -> tuple[str, dict[str, str], dict[str, object]]:
        by_model = outputs[case]
        models = sorted(by_model)
        random.Random(f"{args.seed}:{case}").shuffle(
            models
        )  # stable per case, independent of thread timing
        labels = {chr(65 + i): m for i, m in enumerate(models)}
        text = "\n".join(f"{lab}: {json.dumps(by_model[m])}" for lab, m in labels.items())
        reply = subprocess.run(
            ["claude", "-p", "--max-turns", "1"],
            input=PROMPT.format(request=json.dumps(requests[case]), candidates=text),
            capture_output=True,
            text=True,
            cwd=args.output.parent,
            timeout=300,
        ).stdout
        match = re.search(r"\{.*\}", reply, re.S)

        try:
            graded = json.loads(match.group(0)) if match else {}
        except ValueError:
            graded = {}

        return case, labels, graded

    with ThreadPoolExecutor(
        max_workers=8
    ) as pool:  # the calls are independent: run them side by side
        for case, labels, graded in pool.map(grade, list(outputs)):
            detail[case] = {labels[k]: v for k, v in graded.items() if k in labels}

            for label, score in graded.items():
                if label in labels and isinstance(score, int):
                    scores[labels[label]].append(score)

            print(case, detail[case], flush=True)

    summary = {m: {"mean": statistics.fmean(v), "n": len(v)} for m, v in scores.items()}
    args.output.write_text(
        json.dumps({"summary": summary, "detail": detail}, indent=2), encoding="utf-8"
    )

    for m, s in sorted(summary.items(), key=lambda kv: -kv[1]["mean"]):
        print(f"{m:40} {s['mean']:.2f} (n={s['n']})")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
