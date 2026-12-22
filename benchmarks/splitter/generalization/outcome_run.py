"""Time local matching on 433 original screens and 56 rewrites without a model."""

import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import median

import clew
from clew.telemetry import span, state_change


def main():
    from .fixtures import archive_cases, paired_cases, reference_cases
    from .production import trial
    from .wording_checks import wording_checks

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sets = {
        "original": [*reference_cases(), *archive_cases(), *paired_cases()],
        "short": list(wording_checks()),
    }
    print("Testing", clew.__file__, flush=True)
    save_trials(args.output, sets, trial)


def save_trials(output, sets, trial):
    with span("clew.bench.outcomes", clew_path=str(output)), output.open(
        "x", encoding="utf-8"
    ) as stream:
        state_change("outcome report", None, str(output))
        for name, cases in sets.items():
            counts = Counter()
            elapsed = []
            for i, case in enumerate(cases, 1):
                row = trial(case, with_session=True, include_start=True)
                outcome = row.get("outcome", row["grade"])
                if outcome in {"exact", "satisfied"}:
                    outcome = "review" if row["review"] else "automatic"
                row.update(dataset=name, result=outcome)
                print(json.dumps(row, ensure_ascii=False), file=stream, flush=True)
                counts[outcome] += 1
                elapsed.append(row["ms"])
                if i % 50 == 0:
                    print(name, i, dict(counts), flush=True)
            print(name, dict(counts), "median ms", round(median(elapsed), 3), flush=True)
            if set(counts) - {"automatic", "review", "deferred", "stopped"}:
                raise SystemExit(f"Unexpected result in {name}")


if __name__ == "__main__":
    main()
