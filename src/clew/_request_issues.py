"""Explain a refused interpretation or a pending record choice to the host."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from clew._route_issues import target_details
from clew.model import WILDCARD, ObservedState, Step
from clew.phrases import PhraseMatch, PhraseResolution, selected_ids, selection_kind

if TYPE_CHECKING:
    from clew.planning import Plan


@dataclass(frozen=True)
class TargetCheck:
    """Keep only evidence at the failed check, never the discarded prefix or sample data."""

    ref: str
    step: Step
    slot: str | None
    value: str | None
    parents: tuple[tuple[str, str], ...]
    choices: tuple[str, ...]
    choice_required: bool

    def evidence(self) -> dict[str, object]:
        """A requested name is diagnostic data. Leave unverified control addresses unbound."""
        result: dict[str, object] = {"ref": self.ref}

        if self.slot:
            result["slot"] = self.slot

        if self.value is not None:
            result["value"] = self.value

        if self.parents:
            result["parent"] = dict(self.parents)

        if self.choices:
            result["choices"] = list(self.choices)

        if target := self.step.action_target or self.step.look_target:
            result["target"] = target_details(target)

        return result


def failed_check(
    step: Step,
    match: PhraseMatch,
    state: ObservedState,
    checked: PhraseResolution | None,
    text_slots: frozenset[str],
) -> TargetCheck:
    """Report only the relevant selected parent and the literal ID the user requested."""
    available = match.values.keys() - text_slots
    slot = selection_kind(step.results_in)

    if slot not in available:
        slot = next(iter(available)) if len(available) == 1 else None

    parents = {}
    parent_slots = set()

    for fact in step.requires:
        if fact.name != "selected":
            continue

        for kind, _ in fact.args:
            if kind == slot or kind in text_slots:
                continue

            parent_slots.add(kind)
            ids = selected_ids(state, kind)

            if kind in match.values:
                parents[kind] = match.values[kind]
            elif len(ids) == 1 and WILDCARD not in ids:
                parents[kind] = next(iter(ids))

    options: tuple[str, ...] = ()

    if checked and checked.display_choices:
        # Never promote examples, inferred spellings or unrequested alternatives to choices.
        for name, values in checked.display_choices.items():
            if name not in available | parent_slots or isinstance(values, str):
                continue

            choices = tuple(dict.fromkeys(values))

            if len(choices) >= 2 and all(
                value.strip() and value != WILDCARD and not any(c in value for c in "<>\r\n")
                for value in choices
            ):
                slot, options = name, choices
                parents.pop(name, None)

                break

    return TargetCheck(
        match.ref, step, slot, match.values.get(slot) if slot else None,
        tuple(sorted(parents.items())), options, bool(checked and checked.display_choices),
    )


def _unverified_target_issues(plan: Plan) -> list[dict[str, object]]:
    """Ask which record was meant, or ask to check a target the app couldn't confirm."""
    check = plan.target_check
    evidence = check.evidence() if check else {}

    if check and check.choices:
        return [{
            **evidence, "code": "ambiguous_target", "next": "supply_choice",
            "guidance": (
                f"Which {check.slot} did you mean? Verify the chosen ID in the original "
                "request before proposing it again."
            ),
        }]

    return [{
        **evidence, "code": "unverified_target", "next": "verify_target",
        "guidance": (
            "Check the requested ID, owner and restrictions with the app. Do not "
            "substitute another record or an example. Ask if the intended record is unclear."
        ),
    }]


def request_issues(plan: Plan) -> list[dict[str, object]]:
    """Return the first unresolved choice, or the whole-request verification failure."""
    if plan.cancelled:
        return []

    packet = plan.handoff

    if packet and packet["reason"] == "unverified_request":
        return [{
            "code": "unverified_request",
            "request": packet["request"],
            "next": "clarify",
            "guidance": (
                "Check the entire request in context. Clarify any uncertain owner, condition "
                "or correction before acting. Never execute a prefix or a withdrawn action."
            ),
        }]

    if packet and packet["reason"] == "unverified_target":
        return _unverified_target_issues(plan)

    for number, planned in enumerate(plan.steps, start=1):
        if not planned.pending:
            continue

        slot = next(
            (key for key, value in planned.guard.items()
             if value is None and key not in plan.bindings),
            planned.pending.choice,
        )

        if not slot or slot in plan.bindings:
            continue

        issue: dict[str, object] = {
            "code": "ambiguous_target", "step": number, "slot": slot, "ref": planned.ref,
            "next": "supply_choice",
            "guidance": (
                f"Supply a verified {slot} or let the approved plan resolve the delegated "
                "choice. Never use an example as the answer."
            ),
        }

        if planned.step and (target := planned.step.action_target or planned.step.look_target):
            issue["target"] = target_details(target, plan.bindings)

        return [issue]

    return []
