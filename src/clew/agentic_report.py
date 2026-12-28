"""Build the companion dashboard from saved agentic attempts."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from statistics import median
from typing import NotRequired, TypedDict

from clew.evaluation import Result
from clew.run_tags import ordered_tags
from clew.telemetry import span
from clew.turn_scoring import ReferenceStep


class _Look(TypedDict):
    target: str
    at: float


class _Link(TypedDict):
    events: list[int]
    turns: list[str]
    look: NotRequired[_Look]


def _matches_target(target: str | None, expected: str | None) -> bool:
    if not target or not expected:
        return False

    pattern = re.sub(r"<[^>]+>", lambda _: r"[^\[\]/]+", re.escape(expected))

    return re.fullmatch(pattern, target) is not None


def _cues_by_ref(row: Result) -> dict[str, ReferenceStep]:
    """Pair each expected ref with its authored step, or nothing if the counts differ."""
    expected = [ref for ref in row["expected"] if ref != "GAP"]
    authored = row["reference"]["steps"] if "reference" in row else []

    return dict(zip(expected, authored, strict=True)) if len(expected) == len(authored) else {}


def _route_evidence(row: Result) -> list[_Link]:
    """Relate recorded actions to the authored cues without changing a grade."""
    path = row.get("actual", [])
    record = row.get("record")
    links: list[_Link] = [{"events": [], "turns": []} for _ in path]

    if not path or record is None:
        return links

    cues = _cues_by_ref(row)
    steps: list[ReferenceStep | None] = [cues.get(ref) for ref in path]
    anchors: list[list[float]] = [[] for _ in path]

    for index, event in enumerate(record["events"]):
        if event.get("turn"):
            continue

        action, target = event["action"], event["target"]
        candidates = [
            offset for offset, step in enumerate(steps)
            if step is not None and (
                (action == "select" and _matches_target(target, step["action_target"]))
                or (action == "reveal" and _matches_target(target, step["explanation_target"]))
                or (target is not None and step["layout"].get(target) == action)
            )
        ]

        if len(candidates) == 1:
            (candidate,) = candidates
            links[candidate]["events"].append(index)
            anchors[candidate].append(index + 0.5)

    gaps = [index for index, ref in enumerate(path) if ref == "GAP"]
    turns = [
        turn for turn in record.get("turns", [])
        if turn["role"] == "traversal" and "start_event" in turn
    ]

    if len(gaps) == len(turns):
        for index, turn in zip(gaps, turns, strict=True):
            at = turn["start_event"]

            if all(max(group) <= at for group in anchors[:index] if group) and all(
                at <= min(group) for group in anchors[index + 1:] if group
            ):
                links[index]["turns"].append(turn["id"])
                anchors[index].append(at)

    for index, step in enumerate(steps):
        if (
            step is None
            or anchors[index]
            or step["action_target"]
            or not step["explanation_target"]
        ):
            continue

        before = max((max(group) for group in anchors[:index] if group), default=None)
        after = min((min(group) for group in anchors[index + 1:] if group), default=None)

        if before is not None and after is not None:
            if before >= after:
                continue

            position = (before + after) / 2
        elif before is not None:
            position = before + 0.25
        elif after is not None:
            position = after - 0.25
        else:
            continue

        links[index]["look"] = {"target": step["explanation_target"], "at": position}

    return links


def _summary(rows: Sequence[Result], tags: list[str | None]) -> list[dict[str, object]]:
    groups: dict[tuple[str | None, str, str, str], list[Result]] = defaultdict(list)

    for row in rows:
        label = row.get("label", {})
        condition = json.dumps(
            {key: value for key, value in label.items() if key != "tag"},
            sort_keys=True, ensure_ascii=False,
        )
        guidance = row.get("guidance", str(row.get("level", "Unspecified")))
        groups[label.get("tag"), row["case"], guidance, condition].append(row)

    tag_order = {tag: index for index, tag in enumerate(tags)}
    summaries = []

    for tag, case, guidance, condition in sorted(
        groups, key=lambda key: (tag_order[key[0]], *key[1:]),
    ):
        attempts = groups[tag, case, guidance, condition]
        grades = [row["grade"] for row in attempts if "grade" in row and "error" not in row]
        end_checks = [
            grade["end_state_ok"] for grade in grades if grade["end_state_ok"] is not None
        ]
        reviews = [row["review"] for row in attempts if "fulfillment" in row.get("review", {})]
        summary: dict[str, object] = {
            "tag": tag, "case": case, "guidance": guidance, "label": json.loads(condition),
            "attempts": len(attempts), "graded": len(grades),
            "passed": sum(grade["passed"] for grade in grades),
            "outcomes_checked": len(end_checks), "outcomes_met": sum(end_checks),
            "reviewed": len(reviews), "errors": sum("error" in row for row in attempts),
        }
        scores: dict[str, list[object]] = {
            "route": [grade["route_score"] for grade in grades],
            "outcome": [row.get("assessment", {}).get("outcome_score") for row in attempts],
            "points": [row.get("assessment", {}).get("points") for row in attempts],
            "fulfillment": [review.get("fulfillment") for review in reviews],
            "efficiency": [review.get("efficiency") for review in reviews],
            "seconds": [row.get("duration_seconds") for row in attempts],
            "traversal_turns": [
                sum(turn["role"] == "traversal" for turn in row["record"]["turns"])
                for row in attempts if "record" in row and "turns" in row["record"]
            ],
        }

        for metric, values in scores.items():
            samples = [value for value in values if isinstance(value, int | float)]
            summary[f"{metric}_n"] = len(samples)
            summary[f"{metric}_median"] = median(samples) if samples else None
            summary[f"{metric}_min"] = min(samples, default=None)
            summary[f"{metric}_max"] = max(samples, default=None)

        summaries.append(summary)

    return summaries


def _dashboard_payload(rows: Sequence[Result], plan: Mapping[str, object] | None) -> str:
    """Encode the dashboard data as JSON that is safe inside an HTML script element."""
    tags = ordered_tags(row.get("label", {}).get("tag") for row in rows)

    return json.dumps({
        "rows": [
            {
                **row, "guidance": row.get("guidance", str(row.get("level", "Unspecified"))),
                "repeat": row.get("repeat", 1),
            }
            for row in rows
        ],
        "summary": _summary(rows, tags),
        "plan": plan,
        "tags": tags,
        "evidence": [_route_evidence(row) for row in rows],
    }).replace("<", "\\u003c")


def write_agentic_html(
    output: Path, rows: Sequence[Result], plan: Mapping[str, object] | None = None,
) -> None:
    """Write a self-contained dashboard with linked repeat scores and recorded actions."""
    if not rows:
        raise ValueError("the evaluation report has no attempts")

    payload = _dashboard_payload(rows, plan)

    with span("clew.write.agentic_html", clew_path=output.as_posix()):
        template = Path(__file__).with_name("agentic_views.html").read_text(encoding="utf-8")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(template.replace("__PAYLOAD__", payload), encoding="utf-8")
