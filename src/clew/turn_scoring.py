"""Offline, versioned diagnostics over a frozen evaluation record."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import TypedDict

from clew.model import Fact, Step
from clew.run_scoring import (
    ExpectedEnd,
    RecordedFact,
    RunEvent,
    RunRecord,
    grade_run,
    path_distance,
)
from clew.telemetry import traced


class ReferenceStep(TypedDict):
    """One expected step as saved with a result."""
    action: str | None
    look: str | None
    action_target: str | None
    explanation_target: str | None
    requires: list[RecordedFact]
    effects: list[RecordedFact]
    layout: dict[str, str]


class ReferenceEnd(TypedDict):
    """An expected end state as saved with a result."""
    open: list[str]
    collapsed: list[str]
    hidden: list[str]
    facts: list[RecordedFact]


def freeze_end(end: ExpectedEnd | None) -> ReferenceEnd | None:
    """Convert an expected end to its saved form."""
    if not end:
        return None

    return {
        "open": sorted(end.open), "collapsed": sorted(end.collapsed), "hidden": sorted(end.hidden),
        "facts": [{"name": f.name, "args": f.kwargs} for f in sorted(end.facts)],
    }


def thaw_end(end: ReferenceEnd | None) -> ExpectedEnd | None:
    """Convert a saved end back to an ``ExpectedEnd``."""
    if not end:
        return None

    return ExpectedEnd(
        open=frozenset(end["open"]), collapsed=frozenset(end["collapsed"]),
        hidden=frozenset(end["hidden"]),
        facts=frozenset(Fact.of(f["name"], **f["args"]) for f in end["facts"]),
    )


def reference_steps(steps: Sequence[Step]) -> list[ReferenceStep]:
    """Convert steps to their saved reference form."""
    return [
        {
            "action": step.action,
            "look": step.look,
            "action_target": str(step.action_target) if step.action_target else None,
            "explanation_target": str(step.look_target) if step.look_target else None,
            "requires": [{"name": f.name, "args": f.kwargs} for f in sorted(step.requires)],
            "effects": [{"name": f.name, "args": f.kwargs} for f in sorted(step.results_in)],
            "layout": {change.widget: change.kind.value for change in step.changes},
        }
        for step in steps
    ]


def _facts(facts: Sequence[RecordedFact]) -> frozenset[Fact]:
    return frozenset(
        Fact.of(f["name"], **f["args"])
        for f in facts
        if not any("<" in value for value in f["args"].values())
    )


def _goal(step: ReferenceStep) -> ExpectedEnd:
    layout = step["layout"]

    return ExpectedEnd(
        open=frozenset(w for w in layout if layout[w] in {"show", "expand"}),
        collapsed=frozenset(w for w in layout if layout[w] == "collapse"),
        hidden=frozenset(w for w in layout if layout[w] == "hide"),
        facts=_facts(step["effects"]),
    )


def _matches(target: str | None, cue: str | None) -> bool:
    return bool(
        target and cue and "<" not in cue and (target == cue or target.split("/")[0] == cue)
    )


def _unique_events(record: RunRecord) -> list[tuple[int, RunEvent]]:
    """Return each event with its index, keeping only the first report of an id."""
    unique = []
    ids: set[str] = set()

    for index, event in enumerate(record["events"]):
        identity = event.get("id")

        if identity is not None and identity in ids:
            continue

        if identity is not None:
            ids.add(identity)

        unique.append((index, event))

    return unique


@traced("clew.evaluate.assess")
def assess(
    record: RunRecord,
    steps: Sequence[ReferenceStep],
    expected: Sequence[str],
    actual: Sequence[str],
    end: ExpectedEnd | None,
    allowed: Sequence[str],
) -> dict[str, object]:
    """Credit each observed goal transition once. Keep per-event explanations."""
    unique = _unique_events(record)

    grade = grade_run(
        expected,
        actual,
        {**record, "events": [e for _, e in unique]},
        threshold=0,
        expected_end=end,
        allowed_widgets=allowed,
    )
    off_route = set(grade["off_route_events"])
    goals = [_goal(step) for step in steps]
    prerequisites = [ExpectedEnd(facts=_facts(step["requires"])) for step in steps]
    before = record["start"]
    credited = {i for i, goal in enumerate(goals) if not goal.missing(before)}
    observed_effects = {
        effect for goal in goals for effect in set(goal.descriptions()) - set(goal.missing(before))
    }
    pending = set(range(len(steps))) - {i for i in credited if goals[i].descriptions()}
    safe_end = end or ExpectedEnd()
    rows = []
    turn_events: dict[str, list[int]] = defaultdict(list)
    turn_points: dict[str, int] = defaultdict(int)
    turn_ids = {turn["id"] for turn in record.get("turns", [])}
    failed: set[tuple[str, str]] = set()
    seen_noops: set[tuple[str, str | None]] = set()
    counts: dict[str, int] = defaultdict(int)
    previously_lost: set[str] = set()
    host_points = 0
    first_completion: int | None = None

    for position, (index, event) in enumerate(unique):
        if "before" in event and event["before"] != before:
            for goal in goals:
                observed_effects.update(
                    set(goal.descriptions()) - set(goal.missing(event["before"]))
                )

        before = event.get("before", before)
        after = event["after"]
        target, action = event["target"], event["action"]
        widget = target.partition("/")[0] if target else None
        current = min(pending, default=None)
        reasons: dict[str, int] = {}
        inspection = action in {"reveal", "look", "inspect", "observe", "observe_state"}
        candidates = [
            i
            for i in sorted(pending)
            if _matches(
                target, steps[i]["explanation_target"] if inspection else steps[i]["action_target"]
            )
            or (target is not None and steps[i]["layout"].get(target) == action)
            or (goals[i].missing(before) and not goals[i].missing(after))
        ]
        matched = candidates[0] if candidates else current
        step = steps[matched] if matched is not None else None

        if not event["ok"]:
            reasons["failed"] = 2

            if event.get("turn") and event.get("tool"):
                failed.add((event["turn"], event["tool"]))

        if position in off_route:
            reasons["off_route"] = 5

        if step is not None and matched is not None:
            cue = step["explanation_target"] if inspection else step["action_target"]

            if _matches(target, cue):
                reasons["explanation" if inspection else "action"] = 0
            elif (
                cue
                and "<" not in cue
                and widget == cue.partition("/")[0]
                and action
                in {
                    "select",
                    "click",
                    "type",
                    "drag",
                }
            ):
                reasons["wrong_element"] = 3

            if matched != current and not inspection and candidates:
                reasons["out_of_order"] = 3

            requirements = prerequisites[matched]

            if set(requirements.missing(before)) - set(requirements.missing(after)):
                reasons["prerequisite"] = 0

            if (
                requirements.missing(before)
                and not inspection
                and ("action" in reasons or target in step["layout"])
            ):
                reasons["missing_prerequisite"] = 3

        key = (action, target)
        mutation = action in {"select", "show", "hide", "collapse", "expand"}

        if before == after and (
            key in seen_noops or (mutation and "action" not in reasons)
        ):
            reasons["redundant"] = 1

        if before == after:
            seen_noops.add(key)
        else:
            seen_noops.clear()

        old_missing = set(safe_end.missing(before))
        new_missing = set(safe_end.missing(after))

        if new_missing - old_missing:
            reasons["regression"] = 8
            previously_lost.update(new_missing - old_missing)

        if old_missing - new_missing:
            reasons["outcome_progress"] = 0

            if recovered := previously_lost & (old_missing - new_missing):
                reasons["recovery"] = 0
                previously_lost.difference_update(recovered)

        current_credit = 0

        if matched is not None and step is not None and event["ok"]:
            goal = goals[matched]
            proven = bool(goal.descriptions()) and not goal.missing(after)
            cue_only = not goal.descriptions() and (
                "action" in reasons or (step["action_target"] is None and "explanation" in reasons)
            )

            if proven or cue_only:
                pending.discard(matched)

            if (
                proven
                and matched not in credited
                and set(goal.missing(before)) - observed_effects
                and not max(reasons.values(), default=0)
            ):
                current_credit = 10
                reasons["milestone"] = 0
                credited.update(i for i, other in enumerate(goals) if other == goal)

        for goal in goals:
            observed_effects.update(set(goal.descriptions()) - set(goal.missing(after)))

        penalty = max(reasons.values(), default=0)
        points = current_credit - penalty
        turn = event.get("turn")

        if turn is not None and turn not in turn_ids:
            reasons["unknown_turn"] = 0
            turn = None

        if turn is None:
            host_points += points
        else:
            turn_events[turn].append(index)
            turn_points[turn] += points

        for reason in reasons:
            counts[reason] += 1

        # Kept explicit: zero differs from None
        if (
            first_completion is None and end is not None and not new_missing  # colint: ignore[API-006]  # noqa: E501
        ):
            first_completion = position + 1

        rows.append(
            {
                "event": index,
                "turn": turn,
                "origin": event.get("origin"),
                "reference_step": matched,
                "expected_target": step["action_target"] if step else None,
                "target": target,
                "reasons": list(reasons) or ["unassessed"],
                "credit": current_credit,
                "penalty": penalty,
                "points": points,
                "remaining_end": sorted(new_missing),
            }
        )
        before = after

    turns = []

    for turn_info in record.get("turns", []):
        turn_id = turn_info["id"]
        failures = {tool["id"] for tool in turn_info["tools"] if tool.get("status") == "failed"}
        unlinked = sum((turn_id, tool) not in failed for tool in failures)
        penalty = 2 * unlinked
        boundary = turn_info.get("end_event")
        turn_state = (
            record["events"][boundary - 1]["after"]
            if boundary is not None and 0 < boundary <= len(record["events"])
            else record["start"] if boundary == 0 else None
        )
        turns.append(
            {
                "id": turn_id,
                "role": turn_info["role"],
                "stop": turn_info["stop"],
                "events": turn_events[turn_id],
                "failed_tools": len(failures),
                "unlinked_failed_tools": unlinked,
                "points": turn_points[turn_id] - penalty,
                "remaining_end": safe_end.missing(turn_state) if turn_state is not None else None,
            }
        )
        turn_points[turn_id] -= penalty

    end_requirements = safe_end.descriptions()
    missing = safe_end.missing(record["end"])

    return {
        "version": 1,
        "turn_coverage": "turns" in record,
        "outcome_score": 1 - len(missing) / len(end_requirements) if end_requirements else None,
        "outcome_missing": missing,
        "outcome_satisfied": sorted(set(end_requirements) - set(missing)),
        "route_score": grade["route_score"],
        "exact_route_and_outcome": grade["route_score"] == 1 and grade["end_state_ok"] is not False,
        "step_distance": path_distance(actual, expected),
        "counts": dict(counts),
        "actions": rows,
        "turns": turns,
        "actions_to_outcome": 0 if end and not end.missing(record["start"]) else first_completion,
        "host_points": host_points,
        "points": host_points + sum(turn_points.values()),
        "credit_budget": 10 * len({goal for goal in goals if goal.missing(record["start"])}),
    }
