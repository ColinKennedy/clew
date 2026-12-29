"""Compare outcomes by request. Reject mismatched inputs, lost successes and unsafe plans."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence


import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import median, quantiles

SUCCESS = {"exact", "satisfied", "completed", "same"}
ORIGINAL = ("case", "group", "suite", "request", "supported")
SUITES = {
    "replay": ("rebased-before", "final", 433, (*ORIGINAL, "initial")),
    "targeted": (
        "rebased-ui-before",
        "final-ui",
        85,
        ("group", "screen", "path", "target", "request"),
    ),
    "hidden": ("before-hide", "new-hide", 182, ("ref", "request", "expected")),
    "rewrites": ("rewrites-before", "rewrites-new", 201, ("case", "expected", "request")),
    "modified": ("modified-before", "modified-new", 1108, ("case", "group", "request")),
    "display": ("display-before", "display-new", 2974, ("case", "expected")),
}


class Row(TypedDict, total=False):
    """One result row from any suite; each suite fills its own subset of keys."""
    case: str | int
    group: str
    suite: str
    test: str
    request: str
    supported: bool
    grade: str
    path: str
    screen: str
    initial: dict[str, dict[str, str]] | str
    actions: list[str]
    executed: list[str]
    selection: dict[str, str] | str | None
    reply: object
    match_ms: float
    ms: float
    plan_ms: float | None
    wall_ms: float | None
    planner_setup_ms: float
    proposal: bool
    details: object
    stop: str
    unguided_ranking: int
    driver: str
    model_calls: int
    choices: list[object]
    decision: str
    before: str
    after: str
    with_itemizer_before: str
    with_itemizer_after: str
    start: object


class Comparison(TypedDict):
    """Grade counts before and after, and the rows that changed."""
    before: Counter[str]
    after: Counter[str]
    changes: list[dict[str, str | int | None]]


class Stats(TypedDict):
    """Count, median and 90th percentile of a set of timings."""
    count: int
    median_ms: float
    p90_ms: float


class TimingInfo(TypedDict, total=False):
    """Timing statistics of one side of the comparison."""
    planning: dict[str, Stats]
    observe_and_plan: Stats
    through_ui: Stats
    misses: Counter[str]
    unguarded_proposals: int
    planner_setup: Stats


def read(directory: Path, file: str) -> list[Row]:
    """Read a JSON Lines result file from `directory`."""
    lines = (directory / (file + ".jsonl")).read_text(encoding="utf-8").splitlines()

    return [cast(Row, json.loads(line)) for line in lines]


def paired(
    before: Sequence[Row], after: Sequence[Row], keys: tuple[str, ...]
) -> Iterator[tuple[Row, Row]]:
    """Pair before and after rows, failing if their inputs differ."""
    for i, (left, right) in enumerate(zip(before, after, strict=True), 1):
        # The suite declares which fields identify each input.
        left_fields = cast(dict[str, object], left)
        right_fields = cast(dict[str, object], right)

        if any(left_fields[key] != right_fields[key] for key in keys):
            raise ValueError(f"Input mismatch in row {i}")

        yield left, right


def compare(before: Sequence[Row], after: Sequence[Row], keys: tuple[str, ...]) -> Comparison:
    """Count grades before and after, failing on any bad grade or lost success."""
    changes: list[dict[str, str | int | None]] = []

    for old, new in paired(before, after, keys):
        a, b = old["grade"], new["grade"]
        case = new.get("case", new.get("request"))

        if b in {"unsafe", "wrong", "unknown"}:
            raise ValueError(f"{case} was {b}")

        if a in SUCCESS and b not in SUCCESS:
            raise ValueError(f"Lost success on {case}")

        if a == "stopped" and b != "stopped":
            raise ValueError(f"Lost refusal on {case}")

        if a in SUCCESS and any(
            old.get(k) != new.get(k) for k in ("actions", "executed", "selection", "reply")
        ):
            raise ValueError(f"Result changed for {case}")

        if a != b:
            changes.append({"case": case, "from": a, "to": b})

    return dict(
        before=Counter(r["grade"] for r in before),
        after=Counter(r["grade"] for r in after),
        changes=changes,
    )


def stats(values: Sequence[float]) -> Stats:
    """Summarize millisecond timings."""
    return {
        "count": len(values),
        "median_ms": round(median(values), 5),
        "p90_ms": round(quantiles(values, n=10, method="inclusive")[8], 5),
    }


def _flag_increases(groups: Iterable[str], reports: Mapping[str, TimingInfo]) -> list[str]:
    """Name the groups whose median planning time grew by over 10% and over 2 ms."""
    flagged: list[str] = []

    for key in groups:
        old = reports["before"]["planning"][key]["median_ms"]
        new = reports["now"]["planning"][key]["median_ms"]

        if new > old * 1.1 and new > old + 2:
            flagged.append(key)

    return flagged


def timings(directory: Path, before: list[Row], after: list[Row]) -> object:
    """Compare the timing runs before and now, and flag the increases."""
    # Each row has the median of eleven warm calls. Give each request equal weight.
    groups = {
        "prior_success": [i for i, r in enumerate(before) if r["grade"] in SUCCESS],
        "prior_miss": [i for i, r in enumerate(before) if r["grade"] == "deferred"],
        "still_missed": [i for i, r in enumerate(after) if r["grade"] == "deferred"],
        "unsupported": [i for i, r in enumerate(before) if not r["supported"]],
    }
    reports: dict[str, TimingInfo] = {}

    for name, replay in (("before", before), ("now", after)):
        first, second = [read(directory, f"{name}-t{i}") for i in (1, 2)]

        for records in (first, second):
            for x, y in paired(records, replay, ORIGINAL):
                if x["proposal"] != (y["grade"] in SUCCESS):
                    raise ValueError(f"Different decision for {y['case']} in timing run")

        times = [median([x["ms"], y["ms"]]) for x, y in paired(first, second, ("details",))]
        common = groups["prior_success"]
        reports[name] = dict(
            planning={g: stats([times[i] for i in rows]) for g, rows in groups.items()},
            observe_and_plan=stats([replay[i]["match_ms"] for i in common]),
            through_ui=stats([replay[i]["ms"] for i in common]),
            misses=Counter(row["stop"] for row in first if "stop" in row),
            unguarded_proposals=sum(first[i]["unguided_ranking"] for i in groups["unsupported"]),
        )

        if "planner_setup_ms" in replay[0]:
            reports[name]["planner_setup"] = stats([r["planner_setup_ms"] for r in replay])

    flagged = _flag_increases(groups, reports)

    return {**reports, "flagged_increases": flagged}


def chat_results(directory: Path) -> object:
    """Check the chat trials and summarize their times per driver."""
    trials = read(directory, "chat")
    results = {}

    for kind in ("direct", "mcp"):
        rows = [row for row in trials if row["driver"] == kind]

        if len(rows) != 11 or any(r["model_calls"] or len(r["choices"]) != 1 for r in rows):
            raise ValueError(f"Expected eleven verified {kind} trials with no model calls")

        results[kind] = {
            "wall": stats([cast(float, row["wall_ms"]) for row in rows]),
            "plan": stats([cast(float, row["plan_ms"]) for row in rows]),
            "model_calls": sum(row["model_calls"] for row in rows),
        }

    return results


def _group_counts(
    row: Row, summary: dict[str, dict[str, dict[str, Counter[str]]]]
) -> dict[str, Counter[str]]:
    """Find or create the counts for this row's suite and support group."""
    suite = row["test"]
    group = "supported" if row["supported"] else "unsupported"
    counts = summary.setdefault(suite, {}).setdefault(group, {})

    return counts


def split_decisions(
    audit: list[Row], before: list[Row], after: list[Row]
) -> dict[str, dict[str, dict[str, Counter[str]]]]:
    """Check the local result with a splitter present and count requests sent to it."""
    summary: dict[str, dict[str, dict[str, Counter[str]]]] = {}

    for row, old, new in zip(audit, before, after, strict=True):
        counts = _group_counts(row, summary)

        for version, probe in (("before", old), ("after", new)):
            if any(probe[key] != row[key] for key in ("test", "request", "supported")):
                raise ValueError(f"Different input for splitting check on {row['request']}")

            decision = probe["decision"]
            previous = row["before"] if version == "before" else row["after"]

            if (decision == "local") != (previous in SUCCESS):
                raise ValueError(f"Different local decision for {row['request']}")

            counts.setdefault(version, Counter())[decision] += 1

            if version == "before":
                row["with_itemizer_before"] = decision
            else:
                row["with_itemizer_after"] = decision

    return summary


def run(directory: Path, display: bool, chat: bool, splitting: bool = False) -> dict[str, object]:
    """Compare every suite and collect the report."""
    report: dict[str, object] = {}
    audit: list[Row] = []

    for suite, (old, new, size, keys) in SUITES.items():
        if suite == "display" and not display:
            continue

        before, after = read(directory, old), read(directory, new)

        if len(before) != size:
            raise ValueError(f"Expected {size} rows in {old}")

        report[suite] = compare(before, after, keys)

        if suite == "replay":
            report["timing"] = timings(directory, before, after)

        if suite == "targeted":
            delta = sum(r["grade"] == "completed" for r in after) - sum(
                r["grade"] == "completed" for r in before
            )

            if delta < 0.1 * sum(r["path"] != "-" for r in before):
                raise ValueError(
                    "Less than ten percentage points of improvement on targeted requests"
                )

        if suite in ("replay", "targeted"):
            probes = read(directory, "now-t1") if suite == "replay" else []

            for i, (left, right) in enumerate(zip(before, after, strict=True)):
                audit.append(
                    {
                        "test": suite,
                        "group": right["group"],
                        "request": right["request"],
                        "supported": right.get("supported", right.get("path") != "-"),
                        "start": right.get("screen")
                        or cast(dict[str, dict[str, str]], right["initial"])["selection"],
                        "before": left["grade"],
                        "after": right["grade"],
                        "actions": right.get("executed", right.get("actions", [])),
                        "selection": right.get("selection"),
                        "plan_ms": right.get("plan_ms", right.get("match_ms")),
                        "wall_ms": right.get("wall_ms", right.get("ms")),
                    }
                )

                if probes and "stop" in probes[i]:
                    audit[-1]["stop"] = probes[i]["stop"]

    if splitting:
        report["splitting"] = split_decisions(
            audit, read(directory, "split-before"), read(directory, "split-new")
        )

    if chat:
        report["chat"] = chat_results(directory)

    with (directory / "audit.jsonl").open("w", encoding="utf-8") as stream:
        for record in audit:
            print(json.dumps(record, ensure_ascii=False, separators=(",", ":")), file=stream)

    (directory / "results.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--display", action="store_true")
    parser.add_argument("--chat", action="store_true")
    parser.add_argument("--splitting", action="store_true")
    args = parser.parse_args()

    for suite, result in run(args.directory, args.display, args.chat, args.splitting).items():
        print(suite, result.get("after", result) if isinstance(result, dict) else result)
