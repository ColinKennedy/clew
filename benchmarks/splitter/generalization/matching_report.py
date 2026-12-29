"""Join each experiment's plan with the separately verified result in QML."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from collections.abc import Iterator


import argparse
import csv
import json
from pathlib import Path

SUCCESS = {"exact", "satisfied"}
MODES = (
    "hybrid",
    "actions",
    "sequences",
    "wording",
    "wording_sequences",
    "wording_actions",
    "action_sequences",
    "structural",
    "combined",
)


# These JSONL files combine experiment-specific records and plan payloads.
JsonRow = dict[str, Any]  # type: ignore[explicit-any]  # experiment-specific JSON payloads


def _read(path: Path) -> list[JsonRow]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def key(run: JsonRow) -> str:
    """Join a run's group, suite and case into one key."""
    return "-".join(x for x in (run["group"], run["suite"], run["case"]) if x)


def label(row: JsonRow, field: str) -> str:
    """Return a row's field, marked if the run needs review."""
    return cast(str, row[field]) + ("-review" if row["review"] else "")


def execution(old: JsonRow, new: JsonRow) -> dict[str, str | float | int]:
    """Join two runs of one request, failing on a lost completion."""
    identity = ("case", "group", "suite", "request", "supported")

    if any(old[k] != new[k] for k in identity):
        raise ValueError(f"Different requests at {key(old)}")

    if old["outcome"] in SUCCESS and (
        new["outcome"] not in SUCCESS or (new["review"] and not old["review"])
    ):
        raise ValueError(f"Lost completion at {key(old)}")

    result: dict[str, str | float | int] = {}

    for name, run in (("hybrid", old), ("combined", new)):
        if run["variant"] != name or (not run["supported"] and run["executed"]):
            raise ValueError(f"Unexpected run at {key(run)}")

        result[name + "_qml"] = label(run, "outcome")
        result[name + "_ms"] = round(run["ms"], 3)
        result[name + "_calls"] = run["splits"] + run["judgments"]

    return result


def rows(directory: Path, *, rewrites: bool) -> Iterator[dict[str, str | float | int | bool]]:
    # Rewrites use one shared observation to compare action names. Their
    # separately chosen QML screens can legitimately produce different plans.
    """Join each plan with its two runs."""
    prefix = "all-" if rewrites else ""
    source = "rewrites" if rewrites else "screens"
    plans = _read(directory / f"{source}.jsonl")
    before = _read(directory / f"{prefix}hybrid.jsonl")
    after = _read(directory / f"{prefix}combined.jsonl")
    runs = iter(zip(before, after, strict=True))
    seen = set()

    for plan in plans:
        case = plan["case"]

        if case in seen:
            raise ValueError(f"Duplicate case {case}")

        seen.add(case)
        result: dict[str, str | float | int | bool] = dict(case=case, supported=plan["supported"])
        result.update({name: label(plan[name], "grade") for name in MODES})

        if not rewrites or plan["supported"]:
            old, new = next(runs)

            for run in (old, new):
                if (run["case"] if rewrites else key(run)) != case or (
                    run["supported"] != plan["supported"]
                ):
                    raise ValueError(f"Different cases at {case}")

                expected = plan[run["variant"]]

                if not rewrites and (
                    run["proposed"] != expected["path"]
                    or run["review"] != expected["review"]
                    or run["splits"] + run["judgments"] != expected["calls"]
                ):
                    raise ValueError(f"Plan changed between saved and live screens at {case}")

            result.update(execution(old, new))

        result["combined_plan"] = json.dumps(
            {k: plan["combined"][k] for k in ("path", "bindings", "targets", "review", "calls")},
            ensure_ascii=False,
            separators=(",", ":"),
        )

        yield result

    if next(runs, None) or len(seen) != (201 if rewrites else 433):
        raise ValueError(f"Incomplete or unmatched {source} data")


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)

    return parser.parse_args()


def main() -> None:
    """Write the joined rows as a TSV file."""
    args = _parse_args()

    report = [*rows(args.directory, rewrites=False), *rows(args.directory, rewrites=True)]

    with args.output.open("x", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(
            out,
            fieldnames=list(report[0]),
            delimiter="\t",
            lineterminator="\n",
            quoting=csv.QUOTE_NONE,
            quotechar=None,
        )
        writer.writeheader()
        writer.writerows(report)


if __name__ == "__main__":
    main()
