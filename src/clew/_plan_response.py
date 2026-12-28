"""Serialize planning calls separately from the durable state a host displays."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal, TypedDict, cast

from clew.planning import PlannedStep

Outcome = Literal[
    "read", "applied", "unchanged", "rejected", "cancelled", "denied", "discarded", "failed",
]

READS = {"show_plan", "plan_status"}
COMMANDS = READS | {
    "propose_plan", "revise_plan", "set_slots", "approve_plan", "advance_plan",
    "continue_at_step", "restore_plan_view", "view_plan_step", "restore_step_view",
    "set_explanation_mode", "recheck_plan", "answer_plan", "supply_gap_input",
    "deny_plan", "reapprove_plan", "discard_plan",
}
GUIDE = (
    "Planning response v2: outcome describes this call. Read plan for the current snapshot, "
    "issues for unresolved work, events for effects of this call and result for return values. "
    "Stop on cancelled or denied. A rejected revision keeps the previous numbering. "
    "Check plan.question before answering. Never repeat an uncertain write. "
    "Use plan_status for progress and show_plan for the full step list."
)


class PlanResponse(TypedDict):
    """Version 2 wire contract, shared by successful calls and error payloads."""

    outcome: Outcome
    plan: dict[str, object] | None
    issues: list[dict[str, object]]
    events: list[dict[str, object]]
    result: dict[str, object]


def coverage(intents: Sequence[str], steps: Sequence[PlannedStep]) -> str:
    """Scenario matches are independent of progress on uncovered intents."""
    matched = {i for step in steps if step.step is not None for i in step.intent_indices}

    if not matched:
        return "none"

    return "full" if matched.issuperset(range(len(intents))) else "partial"


def _issue(item: Mapping[str, object]) -> dict[str, object]:
    fields = ("code", "next", "guidance")

    return {
        **{key: item[key] for key in fields},
        "details": {key: value for key, value in item.items() if key not in fields},
    }


def refusal(issues: Sequence[Mapping[str, object]]) -> PlanResponse:
    """A transport refusal never provides a replacement for the host's last snapshot."""
    if not issues:
        issues = [{
            "code": "call_refused", "next": "inspect",
            "guidance": "Check the current plan and tool prerequisites before retrying.",
        }]

    return PlanResponse(outcome="rejected", plan=None, events=[], result={},
                        issues=[_issue(issue) for issue in issues])


def snapshot(
    source: Mapping[str, object], revision: int, keys: Sequence[int], matched: str,
    *, progress_only: bool = False,
) -> dict[str, object]:
    """Return a fresh snapshot, excluding command outcomes and old question aliases."""
    fields = {
        "kind": "question_kind", "id": "question_id", "step": "question_step",
        "text": "question", "confirm_label": "confirm_label", "confirm_tip": "confirm_tip",
        "yes_effect": "yes_effect",
    }
    common: dict[str, object] = {
        "phase": source["phase"], "status": source.get("status"),
        "revision": revision,
        "denied_plan": source.get("denied_plan"), "coverage": matched,
        "current_step": source.get("current_step"),
        "requires_user_input": source.get("requires_user_input", False),
        "question": (
            {key: source.get(field) for key, field in fields.items()}
            if source.get("question") else None
        ),
    }

    if progress_only:
        return {**common, "step_count": len(keys), "step": source.get("step")}

    steps = cast(list[dict[str, object]], source["steps"])

    return {
        **common, "request": source["request"], "intents": source["intents"],
        "steps": [{**step, "key": key} for step, key in zip(steps, keys, strict=True)],
        "stepwise": source.get("stepwise", False),
        "bindings": source["bindings"], "gaps": source.get("gaps", []),
        "inputs": {
            "example_defaults": source.get("example_defaults", []),
            "unbound": source.get("unbound", {}),
            "deferred_slots": source.get("deferred_slots", []),
            "pending_choice": source.get("pending_choice"),
        },
        "matching": {
            "mode": source.get("matching"), "batch_called": source.get("batch_called"),
            "ui_preferences": source.get("ui_preferences", []),
            "requires_review": source.get("requires_review", False),
            "rejected": source.get("rejected", []), "handoff": source.get("handoff"),
            "uncovered_intents": source.get("uncovered_intents", []),
        },
        "views": {
            "saved_views": source.get("saved_views", []),
            "viewed_steps": source.get("viewed_steps", []),
            "supports_views": source.get("supports_views", False),
            "supports_previews": source.get("supports_previews", False),
            "supports_layouts": source.get("supports_layouts", False),
            "layout_review": source.get("layout_review"),
            "explanation_mode": source.get("explanation_mode"),
            "previous_step_action": source.get("previous_step_action"),
            "auto_continue_after_wait": source.get("auto_continue_after_wait", False),
        },
    }


def response(
    name: str, call: Mapping[str, object], plan: dict[str, object] | None,
    issues: Sequence[dict[str, object]], *, changed: bool,
) -> PlanResponse:
    """Classify the operation once. Reads never inherit a previous revision outcome."""
    events = list(cast(Sequence[dict[str, object]], call.get("events", [])))
    result = {k: call[k] for k in ("denied_plan", "restored") if k in call}

    if name == "reapprove_plan" and plan is not None:  # colint: ignore[API-006] - empty is not None
        result["reapproved_plan"] = call.get("reapproved_plan")

    outcome: Outcome = "applied"

    if name in READS:
        outcome = "read"
        result = {}
    elif call.get("cancelled"):
        outcome, plan, issues, result = "cancelled", None, [], {}
    elif name == "deny_plan":
        outcome = "denied"
    elif name == "discard_plan":
        outcome, result = "discarded", {}
    elif name == "revise_plan" and call.get("revision_applied") is False:
        outcome = "rejected"
    elif any(event.get("kind") == "error" for event in events):
        outcome = "failed"
    elif not changed and name in {"advance_plan", "recheck_plan", "set_slots"}:
        outcome = "unchanged"

    if call.get("auto_started"):
        events.insert(0, {"kind": "auto_started", "step": None, "message": "Plan started."})

    active = [
        _issue(issue) for issue in issues
        if issue["code"] not in {"plan_denied", "cancelled"}
        and not (issue["code"] == "step_rejected" and "previous_rejected_steps" in issue)
    ]

    return PlanResponse(outcome=outcome, plan=plan, issues=active, events=events, result=result)
