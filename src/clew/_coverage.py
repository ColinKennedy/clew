"""Identify remaining unguided work by position, including repeated intent text."""

from collections.abc import Sequence

from clew.planning import PlannedStep
from clew.tracking import GapRequest, QuestionKind, TrackerState


def remaining(
    intents: Sequence[str], steps: Sequence[PlannedStep], done: frozenset[int] = frozenset(),
) -> list[dict[str, object]]:
    """Return the first gap for each uncovered intent, excluding resolved work."""
    covered = {i for s in steps if s.step is not None for i in s.intent_indices}

    if not covered:
        return []  # A whole-request handoff already explains this case.

    pending: dict[int, int] = {}

    for index, planned in enumerate(steps):
        if index in done or planned.step is not None:
            continue

        for i in planned.intent_indices:
            if i not in covered and 0 <= i < len(intents):
                pending.setdefault(i, index + 1)

    return [
        {
            "code": "partial_coverage", "next": "handle_gap",
            "intent_index": i + 1, "intent": intents[i], "step": pending[i],
            "guidance": f"Handle only the uncovered part: {intents[i]}. Keep completed work.",
        }
        for i in sorted(pending)
    ]


def _question_issue(state: TrackerState, gap: GapRequest, *, stepwise: bool) -> dict[str, object]:
    """Describe the question itself, before the details that decide the next action."""
    step = state.steps[gap.step].planned.step
    personal = bool(step and step.user_input and (state.require_user_input or stepwise))
    issue: dict[str, object] = {
        "step": gap.step + 1, "intent": gap.intent,
        "question_kind": QuestionKind.GAP_UNVERIFIED.value,
        "yes_effect": "recheck_only" if personal or gap.choice else "skip_if_still_unverified",
        "guidance": state.question.text if state.question else "Check the outstanding step.",
    }

    return issue


def gap_issue(state: TrackerState, gap: GapRequest, *, stepwise: bool) -> dict[str, object]:
    """Explain what answering yes can do before the host asks the user."""
    issue = _question_issue(state, gap, stepwise=stepwise)

    if gap.detail:
        issue["detail"] = gap.detail

    if gap.slots or gap.facts:
        issue.update(
            code="missing_requirement", next="supply_input",
            missing_facts=sorted(map(str, gap.facts)), slots=sorted(gap.slots),
        )
    else:
        issue.update(code="gap_unverified", next="ask_user")

    if gap.pins:
        issue["pins"] = [
            {"target": target, "scope": scope}
            for target, scope in sorted((str(p.target), p.scope.value) for p in gap.pins)
        ]

    return issue
