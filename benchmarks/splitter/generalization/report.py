"""Publish counts and per-case evidence. Fail on incomplete, mixed or unstable runs."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from .text import Measurement, MeasurementRow
    from .transfer import TransferRow

from .engine import IDEAS, METHODS
from .text import GOOD, measure, save
from .timing import paired_timing, slowdowns
from .transfer import results

# Recorded methods have different JSON payloads.
Record = dict[str, Any]  # type: ignore[explicit-any]

HERE = Path(__file__).parent


def _read_rows(path: Path) -> list[Record]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def key(row: Record) -> tuple[str, str, str]:
    """Identify a row by group, suite and case."""
    return row["group"], row["suite"], row["case"]


def outcome(items: Iterable[tuple[str, object]]) -> Record:
    """Drop the timings from a result."""
    return {k: v for k, v in items if k not in ("ms", "match_ms")}


def check_prior(rows: list[Record]) -> int:
    """Check the previous method's rows against the audit and count rows that changed."""
    old = _read_rows(HERE.parent / "fast_path" / "accuracy-audit.jsonl")
    audit = {(r["group"], r["case"]): r for r in old}

    if not (len(audit) == len(rows) == 262):
        raise ValueError("The audit and the results must both have 262 distinct cases.")

    for row in rows:
        reference = audit[row["suite"], row["case"]]

        for field in ("request", "supported"):
            if row[field] != reference[field]:
                raise ValueError(f"Field {field!r} differs from the audit for {key(row)}.")

        previous = row["methods"]["previous"]

        if previous["grade"] != reference["complete"]:
            raise ValueError(f"The previous grade differs from the audit for {key(row)}.")

        for field in ("actual", "skipped", "selection", "issues", "reply"):
            if previous.get(field) != reference.get(field):
                raise ValueError(
                    f"Previous result {field!r} differs from the audit for {key(row)}."
                )

    return sum(
        any(
            row["methods"]["all"].get(k) != row["methods"]["previous"].get(k)
            for k in ("grade", "actual", "skipped", "selection", "issues")
        )
        for row in rows
    )


def compare_replay(rows: list[Record], second: list[Record]) -> None:
    # Compare every recorded observation, including replies and note contents.
    """Fail if a second run gives different results, ignoring timings."""
    def results(data: list[Record]) -> dict[tuple[str, str, str], dict[str, Record]]:
        return {key(r): {k: outcome(v.items()) for k, v in r["methods"].items()} for r in data}

    if not (len(rows) == len(second) == len(results(second))):
        raise ValueError("The two runs have different sizes or repeated cases.")

    first, repeated = results(rows), results(second)

    for k, expected in first.items():
        if repeated.get(k) != expected:
            raise ValueError(f"Replay changed for {k}")


def _timed_cases(rows: list[Record]) -> dict[tuple[str, str, str], Record]:
    """Select the supported cases that the timing run must cover."""
    expected = {
        key(r): r
        for r in rows
        if r["supported"] and (r["suite"] == "original" or r["group"] == "archive")
    }

    if len(expected) != 159:
        raise ValueError(f"Expected 159 timed cases, got {len(expected)}.")

    return expected


def _checked_timings(
    baseline: str, expected: Mapping[tuple[str, str, str], Record], wall: list[Record]
) -> set[object]:
    """Check each timing row against its case and return the (case, repeat) names seen."""
    seen: set[object] = set()
    orders: dict[tuple[str, str, str], tuple[str, ...]] = {}

    for row in wall:
        k = key(row)
        name = k, row["repeat"]

        if name in seen or k not in expected or row["repeat"] not in (0, 1):
            raise ValueError(f"Unexpected timing row {name}")

        seen.add(name)

        if row["request"] != expected[k]["request"]:
            raise ValueError(f"Timed request differs from the checked one for {k}.")

        order = tuple(row["methods"])

        if set(order) != {baseline, "all"}:
            raise ValueError(f"Timing row {name} must compare {baseline!r} with 'all'.")

        if k in orders and order != orders[k][::-1]:
            raise ValueError(f"Timing order was not reversed for {k}")

        orders[k] = order

        for method, observed in row["methods"].items():
            if outcome(observed.items()) != outcome(expected[k]["methods"][method].items()):
                raise ValueError(f"Changed timing outcome {name} {method}")

    return seen


def check_wall(rows: list[Record], wall: list[Record], baseline: str) -> None:
    """Check that the timing run covers the expected cases."""
    expected = _timed_cases(rows)

    seen = _checked_timings(baseline, expected, wall)

    if len(seen) != 2 * len(expected):
        raise ValueError("Incomplete timing run")


def ui_measure(rows: list[Record], reference: str = "previous") -> Measurement:
    """Measure gains and losses from the rows' grades."""
    return measure(
        [
            dict(supported=r["supported"], grades={k: v["grade"] for k, v in r["methods"].items()})
            for r in rows
        ],
        reference,
    )


def compact(table: Measurement) -> Measurement:
    """Keep only the `previous` and `all` methods."""
    return {**table, "methods": {m: table["methods"][m] for m in ("previous", "all")}}


def no_errors(result: dict[str, int | float]) -> bool:
    """Tell whether nothing was unsafe, wrong or lost."""
    return not any(result.get(k) for k in ("unsafe", "wrong", "lost"))


def ten_points(table: Measurement) -> bool:
    """Tell whether `all` gained at least ten points without errors."""
    row = table["methods"]["all"]

    return no_errors(row) and 10 * (row["gained"] - row["lost"]) >= table["supported"] > 0


def rewrite_evidence(rows: list[Record]) -> Record:
    # Count "open shot sh0050" and "open shot sh0100" as one wording.
    # Only group an exact shNNNN token. Never merge cases with different grades.
    """Count gains with rewrites that differ only in shot number collapsed."""
    def form(request: str) -> tuple[object, ...]:
        parts = request.casefold().split()

        return tuple(
            "<shot>" if len(p) == 6 and p.startswith("sh") and p[2:].isdecimal() else p
            for p in parts
        )

    done = set()
    collapsed = []

    for row in rows:
        if not row["supported"]:
            continue

        k = form(row["request"]), row["grades"]["previous"], row["grades"]["all"]

        if k not in done:
            done.add(k)
            collapsed.append(row)

    return dict(
        previous_successes=[r["case"] for r in rows if r["grades"]["previous"] in GOOD],
        full_successes=[r["case"] for r in rows if r["grades"]["all"] in GOOD],
        gains={
            r["case"]: r["request"]
            for r in rows
            if r["grades"]["previous"] not in GOOD and r["grades"]["all"] in GOOD
        },
        grouped_supported=compact(measure(cast("list[MeasurementRow]", collapsed))),
    )


def _methods_by_grade(row: Record) -> dict[str, list[str]]:
    """Group the method names by the grade each one got."""
    by_grade: dict[str, list[str]] = {}

    # wanna-split: ignore[WS208]  # the helper is already this grouping
    for method, detail in row["methods"].items():
        by_grade.setdefault(detail["grade"], []).append(method)

    return by_grade


def _matching_source(row: Record, text: dict[str, Record]) -> Record:
    """Find the text result for an audit row, rejecting one for a different input."""
    source = text[row["case"]]

    if not (source["request"] == row["request"] and source["supported"] == row["supported"]):
        raise ValueError(f"The text result does not match the audit row {row['case']!r}.")

    return source


def audit(row: Record, text: dict[str, Record]) -> Record:
    """Flatten one row into an audit record."""
    # wanna-split: ignore[WS201]  # one audit record, assembled in output order
    result = {k: v for k, v in row.items() if k != "methods"}
    by_grade = _methods_by_grade(row)

    result["grades"] = by_grade
    run = row["methods"]["all"]

    for field in ("actual", "skipped", "selection", "added", "reply", "expected_reply", "issues"):
        if run.get(field) is not None and run[field] != []:
            result[field] = run[field]

    if row["group"] == "archive":
        source = _matching_source(row, text)

        result["text_steps"] = source["paths"]["all"]

    if row["methods"]["previous"]["grade"] in ("wrong", "unsafe"):
        result["previous_failure"] = outcome(row["methods"]["previous"].items())

    return result


def _write_times(path: Path, wall: list[Record], baseline: str) -> None:
    with path.open("w", encoding="utf-8") as file:
        print(
            "group",
            "case",
            "pass",
            "first",
            baseline,
            "all",
            baseline + "_ms",
            "all_ms",
            sep="\t",
            file=file,
        )

        for r in wall:
            a, b = r["methods"][baseline], r["methods"]["all"]
            print(
                r["group"],
                r["case"],
                r["repeat"],
                next(iter(r["methods"])),
                a["grade"],
                b["grade"],
                round(a["ms"], 5),
                round(b["ms"], 5),
                sep="\t",
                file=file,
            )


def run(directory: Path, transfer: bool, repeat: Path | None) -> None:
    """Check the saved runs and publish the report."""
    def load(file: str) -> Record:
        return cast("Record", json.loads((directory / file).read_text(encoding="utf-8")))

    rows = _read_rows(directory / "check.jsonl")
    wall = _read_rows(directory / "wall.jsonl")
    overall = _read_rows(directory / "overall.jsonl")

    if not (len(set(map(key, rows))) == len(rows) == 433):
        raise ValueError("check.jsonl must have 433 distinct rows.")

    if Counter(r["group"] for r in rows) != dict(prior=262, archive=125, pairs=40, stops=6):
        raise ValueError("check.jsonl has the wrong number of rows per group.")

    if not all(set(r["methods"]) == set(METHODS) for r in rows):
        raise ValueError("Some rows in check.jsonl are missing methods.")

    if repeat:
        compare_replay(rows, _read_rows(repeat))

    check_wall(rows, wall, "without_questions")
    check_wall(rows, overall, "previous")
    local = load("local-time.json")
    times = paired_timing(wall)
    before_after = paired_timing(overall, "previous")
    flags = slowdowns(local["matcher_ms"], times["common"])
    archive = [r for r in rows if r["group"] == "archive"]
    prior = [r for r in rows if r["group"] == "prior"]
    targeted = [r for r in rows if r["group"] in ("pairs", "stops")]
    changed = check_prior(prior)
    ui: Record = dict(
        original=compact(ui_measure([r for r in prior if r["suite"] == "original"])),
        prior=compact(ui_measure(prior)),
        archive=ui_measure(archive),
        targeted=ui_measure(targeted),
        overall=ui_measure(rows),
    )
    text = load("text.json")
    generated = _read_rows(directory / "generated.jsonl")

    if len(set(map(key, generated))) != len(generated):
        raise ValueError("generated.jsonl has repeated cases.")

    if Counter((r["group"], r["supported"]) for r in generated) != (
        {
            (group, ok): count
            for group, count in (("combine", text["inferred"]), ("suggestions", text["accepted"]))
            for ok in (True, False)
        }
    ):
        raise ValueError("generated.jsonl has the wrong number of cases per group.")

    diagnostics = {}

    for group in ("combine", "suggestions"):
        comparison = ui_measure(
            [row for row in generated if row["group"] == group], "without_" + group
        )
        comparison["methods"] = {
            k: v
            for k, v in comparison["methods"].items()
            if k in ("literal", group, "without_" + group, "all")
        }
        diagnostics[group] = comparison

    rewrites = _read_rows(directory / "rewrites.jsonl")

    if not (
        len(rewrites) == 201 and measure(cast("list[MeasurementRow]", rewrites)) == text["rewrites"]
    ):
        raise ValueError("rewrites.jsonl does not match the rewrites in text.json.")

    corpus = _read_rows(directory / "paraphrase-holdout.jsonl")

    if not (
        len(corpus) == 125
        and measure(cast("list[MeasurementRow]", corpus)) == text["paraphrase-holdout"]
    ):
        raise ValueError("paraphrase-holdout.jsonl does not match text.json.")

    archive_text = {r["case"]: r for r in corpus}

    for count in (1, 2, 3):
        ui[f"clauses-{count}"] = compact(
            ui_measure([r for r in archive if len(archive_text[r["case"]]["accepted"]) == count])
        )

    # Group by the first accepted scenario in the archived label, never by
    # the matcher's choice. Some steps have more than one valid walkthrough.
    by_task: dict[str, list[Record]] = {}

    for row in archive:
        actions = archive_text[row["case"]]["accepted"]

        if row["supported"] and len(actions) == 1:
            task = actions[0][0].split("/")[0]
            by_task.setdefault(task, []).append(row)

    ui["single_action_by_scenario"] = {
        task: dict(
            supported=len(group),
            **{
                m: sum(r["methods"][m]["grade"] in GOOD for r in group) for m in ("previous", "all")
            },
        )
        for task, group in by_task.items()
    }
    literal = ui_measure(archive, "literal")["methods"]
    controls = ui_measure(rows, "literal")["methods"]
    checks = dict(
        past_outcomes_changed=changed,
        original_retained=ui["original"]["methods"]["all"]["completed"] == 74,
        archive_at_least_35=ui["archive"]["methods"]["all"]["completed"] >= 35,
        all_ui_no_errors_or_losses=no_errors(ui["overall"]["methods"]["all"]),
        at_least_five_vs_literal=[
            m for m in IDEAS if literal[m]["gained"] >= 5 and no_errors(literal[m])
        ],
        also_safe_on_all_ui=[
            m for m in IDEAS if literal[m]["gained"] >= 5 and no_errors(controls[m])
        ],
        rewrites_ten_points_no_errors=ten_points(text["rewrites"]),
        slowdown_flags=flags,
        overall_slowdown_flags=slowdowns(local["matcher_ms"], before_after["common"], "previous"),
    )
    data: Record = dict(
        checks=checks,
        ui=ui,
        generated_phrases=diagnostics,
        text={
            k: compact(cast("Measurement", v))
            if isinstance(v, dict) and k not in ("paraphrase-holdout", "rewrites")
            else v
            for k, v in text.items()
        },
        rewrite_evidence=rewrite_evidence(rewrites),
        timing=dict(
            local=local, wall_ms=times, overall_ms=before_after, pairs_per_comparison=len(wall)
        ),
    )

    if transfer:
        extra = load("transfer.json")
        public_rows = cast("list[TransferRow]", _read_rows(directory / "transfer-audit.jsonl"))

        if not (len(public_rows) == 2974 and results(public_rows) == extra["total"]):
            raise ValueError("transfer-audit.jsonl does not match the totals in transfer.json.")

        if results([r for r in public_rows if not r["named"]]) != extra["without_slots"]:
            raise ValueError("Results without slots do not match transfer.json.")

        checks["public_ten_points_no_errors"] = ten_points(extra["total"])
        data["public"] = {k: v for k, v in extra.items() if k != "per_action"}
        data["public"]["selected"] = [
            {k: r[k] for k in ("id", "expected", "named")} | {"grade": r["grades"]["all"]}
            for r in public_rows
            if r["grades"]["all"] not in ("deferred", "stopped")
        ]
        data["public"]["per_action"] = {
            k: dict(supported=v["supported"], **v["methods"]["all"])
            for k, v in extra["per_action"].items()
        }

    save(directory / "audit.jsonl", [audit(r, archive_text) for r in rows])
    save(directory / "generated-audit.jsonl", [audit(r, {}) for r in generated])
    _write_times(directory / "wall.tsv", wall, "without_questions")
    _write_times(directory / "overall.tsv", overall, "previous")
    (directory / "results.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(checks)
    print("Reference app", ui["archive"]["methods"]["all"])
    print("Common successes", times["common"])
    print("Earlier vs all six", before_after["common"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--transfer", action="store_true")
    parser.add_argument("--repeat", type=Path)
    args = parser.parse_args()
    run(args.directory, args.transfer, args.repeat)
