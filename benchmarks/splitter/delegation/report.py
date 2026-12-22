"""Compare outcomes by request. Reject mismatched inputs, lost successes and unsafe plans."""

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


def read(directory, file):
    lines = (directory / (file + ".jsonl")).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def paired(before, after, keys):
    for i, (left, right) in enumerate(zip(before, after, strict=True), 1):
        if any(left[key] != right[key] for key in keys):
            raise ValueError(f"Input mismatch in row {i}")
        yield left, right


def compare(before, after, keys):
    changes = []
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


def stats(values):
    return {
        "count": len(values),
        "median_ms": round(median(values), 5),
        "p90_ms": round(quantiles(values, n=10, method="inclusive")[8], 5),
    }


def timings(directory, before, after):
    # Each row has the median of eleven warm calls. Give each request equal weight.
    groups = {
        "prior_success": [i for i, r in enumerate(before) if r["grade"] in SUCCESS],
        "prior_miss": [i for i, r in enumerate(before) if r["grade"] == "deferred"],
        "still_missed": [i for i, r in enumerate(after) if r["grade"] == "deferred"],
        "unsupported": [i for i, r in enumerate(before) if not r["supported"]],
    }
    report = {}
    for name, replay in (("before", before), ("now", after)):
        first, second = [read(directory, f"{name}-t{i}") for i in (1, 2)]
        for records in (first, second):
            for x, y in paired(records, replay, ORIGINAL):
                if x["proposal"] != (y["grade"] in SUCCESS):
                    raise ValueError(f"Different decision for {y['case']} in timing run")
        times = [median([x["ms"], y["ms"]]) for x, y in paired(first, second, ("details",))]
        common = groups["prior_success"]
        report[name] = dict(
            planning={g: stats([times[i] for i in rows]) for g, rows in groups.items()},
            observe_and_plan=stats([replay[i]["match_ms"] for i in common]),
            through_ui=stats([replay[i]["ms"] for i in common]),
            misses=Counter(row["stop"] for row in first if "stop" in row),
            unguarded_proposals=sum(first[i]["unguided_ranking"] for i in groups["unsupported"]),
        )
        if "planner_setup_ms" in replay[0]:
            report[name]["planner_setup"] = stats([r["planner_setup_ms"] for r in replay])
    report["flagged_increases"] = []
    for key in groups:
        old = report["before"]["planning"][key]["median_ms"]
        new = report["now"]["planning"][key]["median_ms"]
        if new > old * 1.1 and new > old + 2:
            report["flagged_increases"].append(key)
    return report


def chat_results(directory):
    trials = read(directory, "chat")
    results = {}
    for kind in ("direct", "mcp"):
        rows = [row for row in trials if row["driver"] == kind]
        if len(rows) != 11 or any(r["model_calls"] or len(r["choices"]) != 1 for r in rows):
            raise ValueError(f"Expected eleven verified {kind} trials with no model calls")
        results[kind] = {
            "wall": stats([row["wall_ms"] for row in rows]),
            "plan": stats([row["plan_ms"] for row in rows]),
            "model_calls": sum(row["model_calls"] for row in rows),
        }
    return results


def split_decisions(audit, before, after):
    """Check the local result with a splitter present and count requests sent to it."""
    summary = {}
    for row, old, new in zip(audit, before, after, strict=True):
        suite = row["test"]
        group = "supported" if row["supported"] else "unsupported"
        counts = summary.setdefault(suite, {}).setdefault(group, {})
        for version, probe in (("before", old), ("after", new)):
            if any(probe[key] != row[key] for key in ("test", "request", "supported")):
                raise ValueError(f"Different input for splitting check on {row['request']}")
            decision = probe["decision"]
            if (decision == "local") != (row[version] in SUCCESS):
                raise ValueError(f"Different local decision for {row['request']}")
            counts.setdefault(version, Counter())[decision] += 1
            row[f"with_itemizer_{version}"] = decision
    return summary


def run(directory, display, chat, splitting=False):
    report = {}
    audit = []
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
                        "start": right.get("screen") or right["initial"]["selection"],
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
        print(suite, result.get("after", result))
