"""Plan-review tools: propose a plan, reject bad steps, re-plan, approve, continue at a step.

Same idea as ``clew.authoring``: ``PlanTools`` has no MCP dependency and returns JSON-ready
dicts. Hosts reach it from Python, as plain ``ToolDef`` values (``tools.definitions()``), or
through ``clew.mcp_server.register_planning``. It drives one ``Session``.

Step numbers in these tools start at 1, as a user sees them in a list. (``Session`` itself uses
0-based indexes.)
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from functools import wraps
from inspect import signature
from threading import Lock
from typing import Concatenate, NotRequired, ParamSpec, TypedDict, cast, get_args

from clew import _plan_response as wire
from clew._coverage import gap_issue, remaining
from clew._request_issues import request_issues
from clew._route_issues import route_issues, target_details
from clew.authoring import Handler, ToolDef, ToolFailure
from clew.binding import bind_text, slots_of
from clew.config import DEFAULT_CATEGORIES, EXPERIMENTAL_CATEGORIES, Matching, RankingConfig
from clew.handoff import PlanningBusy, outside
from clew.model import Fact, Step
from clew.phrases import has_named_owner
from clew.planning import Plan, PlannedStep, Planner, RevisionNeedsGuidance
from clew.session import PreviousStepAction, Proposal, RevisionFeedback, Session
from clew.telemetry import span, state_change, traced
from clew.tracking import (
    EventKind,
    GapRequest,
    PlanStatus,
    StepProgress,
    TrackerEvent,
    TrackerState,
)
from clew.visibility import Feature, visible_to

__all__ = ["PlanIssue", "PlanTools", "planning_guide"]

_log = logging.getLogger(__name__)


class PlanIssue(TypedDict):
    """Stable fields of a planning issue. Additional evidence depends on the code."""

    code: str
    next: str
    guidance: str
    step: NotRequired[int]
    ref: NotRequired[str]
    target: NotRequired[dict[str, str]]
    dispatch: NotRequired[str]  # noqa: DC06 - read by tool clients before retrying
    missing_facts: NotRequired[list[str]]
    yes_effect: NotRequired[str]  # noqa: DC06 - read by hosts displaying the decision


def _running_issues(state: TrackerState) -> list[dict[str, object]]:
    """Attach the relevant action to the failure without exposing the full scenario."""
    if not state.issue:
        return []
    issue = dict(state.issue)
    number = issue.get("step")
    if isinstance(number, int) and 1 <= number <= len(state.steps):
        planned = state.steps[number - 1].planned
        issue.setdefault("ref", planned.ref)
        if planned.step and (target := planned.step.action_target or planned.step.look_target):
            issue.setdefault("target", target_details(target, state.bindings))
    return [issue]


def _decision(session: Session, state: TrackerState) -> dict[str, object]:
    """Keep tool responses and both status reads consistent."""
    question = state.question
    issues = _running_issues(state)
    if not issues and session.pending_choice and question:
        planned = state.steps[question.step].planned
        choice: dict[str, object] = {
            "code": "ambiguous_target", "next": "supply_choice", "slot": session.pending_choice,
            "step": question.step + 1, "ref": planned.ref, "guidance": question.text,
            "yes_effect": "recheck_only",
        }
        if planned.step and (target := planned.step.action_target or planned.step.look_target):
            choice["target"] = target_details(target, state.bindings)
        issues.append(choice)
    if question and question.pins and not issues:
        current = state.steps[question.step].planned
        conflict: dict[str, object] = {
            "code": "blocked_by_pin", "next": "ask_user", "guidance": question.text,
            "step": question.step + 1, "ref": current.ref, "yes_effect": "recheck_pin",
            "pins": [{"target": str(p.target), "scope": p.scope.value} for p in question.pins],
        }
        if current.step and (target := current.step.action_target or current.step.look_target):
            conflict["target"] = target_details(target, state.bindings)
        issues.append(conflict)
    pending = remaining(
        state.intents, [s.planned for s in state.steps],
        frozenset(i for i, s in enumerate(state.steps) if s.done),
    )
    gap = session.pending_gap
    if gap and not gap.choice:
        issue = gap_issue(state, gap, stepwise=session.tracker.stepwise)
        step = state.steps[gap.step].planned.step
        if step and (target := step.action_target or step.look_target):
            issue["target"] = target_details(target, state.bindings)
        issues.append(issue)
    if not issues:
        issues = _waiting_issues(state)
    effect = issues[0].get("yes_effect") if issues and question else None
    if question and not effect:
        effect = {
            "resume_offer": "resume", "resume": "approve_changes",
            "no_room": "allow_temporary_move",
        }.get(question.kind.value)
    issues.extend(p for p in pending if not gap or p["step"] != gap.step + 1)
    return {
        "issues": issues,
        "uncovered_intents": [p["intent"] for p in pending],
        "guidance": issues[0]["guidance"] if issues else None,
        "yes_effect": effect,
        "question": question.text if question else None,
        "question_kind": question.kind.value if question else None,
        "question_step": question.step + 1 if question else None,
        "question_id": state.question_id if question else None,
        "confirm_label": state.confirm_label if question else None,
        "confirm_tip": question.confirm_tip if question else None,
    }


_GUIDE_TASKS = 40
_GUIDE_EXAMPLES = 3


@traced("clew.planning.guide")
def planning_guide(planner: Planner) -> str:
    """Prompt text for a host's AI: when to call ``propose_plan``, and what the scenarios cover.

    Add it to the prompt of an agent that has the planning tools. Build it again after the
    scenarios change. The list is capped so a large library cannot flood the prompt.
    """
    scenarios = list(visible_to(planner.lib.scenarios, Feature.GUIDE).values())
    lines = []
    for scenario in scenarios[:_GUIDE_TASKS]:
        examples = [step.phrases[0] for step in scenario.steps if step.phrases][:_GUIDE_EXAMPLES]
        said = "; ".join(f'"{text}"' for text in examples)
        lines.append(f"- {scenario.name}" + (f" (for example {said})" if said else ""))
    if len(scenarios) > _GUIDE_TASKS:
        lines.append(f"- and {len(scenarios) - _GUIDE_TASKS} more")
    return (
        "When to use guided plans: call propose_plan before any other tool when the user asks to"
        " open, find, review or change something in the app, even if only part of the request is"
        " listed below or the wording differs. Short, strong matches can start automatically."
        " Keep every part of the request, in order. You may spell out shorthand,"
        " but never drop or swap parts to get a match. A cancelled request ends here."
        " For a handoff, interpret the whole original request before acting."
        " Preserve conditions, corrections, quoted text, order, IDs and pins."
        " Reword at most once if the meaning is clear. Never run a partial guess."
        " Ask the user only if the app and conversation cannot resolve the uncertainty."
        " Skip propose_plan for general questions, for replies about the current"
        " plan, and when a message says not to plan.\n\n"
        "Reviewed walkthroughs exist for these tasks. One plan can combine steps from several:\n"
        + "\n".join(lines or ["- none yet"])
    )


def _step_json(
    number: int, planned: PlannedStep, values: Mapping[str, object] | None = None
) -> dict[str, object]:
    """One step for a person. ``values`` fills the data slots, so a step reads "open sh0040" and
    not "open <shot>" (slots with no value yet keep their placeholder)."""
    step = planned.step
    values = values or {}

    def fill(text: str | None) -> str | None:
        return None if text is None else bind_text(text, values)

    return {
        "number": number,
        "ref": planned.ref,
        "kind": planned.kind.value,
        "role": planned.role.value,
        "intent": planned.intent,
        "action": fill(step.action) if step else None,
        "look": fill(step.look) if step else None,
        "action_tip": fill(step.action_tip) if step else None,
        "look_tip": fill(step.explanation_tip) if step else None,
        "text": fill((step.action or step.look) if step else None) or planned.intent,
        "slots": sorted(slots_of(step)) if step else [],
        "needs_host_help": step is None or bool(planned.pending and planned.pending.choice),
        "user_input": bool(step and step.user_input),
        "action_target": fill(str(step.action_target)) if step and step.action_target else None,
        "look_target": fill(str(step.look_target)) if step and step.look_target else None,
    }


def _uncovered_intents(plan: Plan) -> list[str]:
    """Intents that no curated scenario step serves (only free AI could do them)."""
    covered = {i for step in plan.steps if step.step is not None for i in step.intent_indices}
    return [text for i, text in enumerate(plan.intents) if i not in covered]


_OWNER_GUIDANCE = (
    "If the request specifies an owner, keep that owner and check the relationship with the app."
)


def _guidance(
    plan: Plan, missing: list[str], packet: dict[str, object] | None,
) -> str | None:
    if plan.cancelled:
        return "The request was cancelled. Stop without executing or delegating it."
    owner = f" {_OWNER_GUIDANCE}" if any(map(has_named_owner, missing)) else ""
    if packet and packet["reason"] == "blocked_by_pin":
        return f"{packet['detail']} {route_issues(plan)[0]['guidance']}"
    if packet:
        return (
            f"{packet['detail']}{owner} This is not a dead end. Interpret the whole request "
            "using the app and conversation first. Preserve all IDs, quoted text, corrections, "
            "conditions, order and pins. Never execute an uncertain prefix or a withdrawn action. "
            "Retry once if the meaning is clear, or use your own tools. Only ask the user if "
            f"uncertainty remains. The original request was “{packet['request']}”."
        )
    if not missing:
        return None
    listed = ", ".join(f"'{text}'" for text in missing)
    return (
        f"No scenario covers {listed}. ClewKit can guide only the other steps.{owner}"
        " Check the missing part in context and ask the user only if it remains unclear."
    )


def _plan_json(plan: Plan, values: Mapping[str, object] | None = None) -> dict[str, object]:
    missing = _uncovered_intents(plan)
    packet = plan.handoff
    return {
        "issues": [{
            "code": "cancelled", "next": "stop",
            "guidance": "Stop here. Do not delegate the request.",
        }] if plan.cancelled else route_issues(plan) or request_issues(plan),
        "covered": len(missing) < len(plan.intents),
        "uncovered_intents": missing,
        "guidance": _guidance(plan, missing, packet),
        "handoff": packet,
        "cancelled": plan.cancelled,
        "request": plan.request,
        "matching": plan.matching,
        "batch_called": plan.batch_called,
        "requires_review": plan.requires_review,
        "intents": list(plan.intents),
        "steps": [_step_json(i + 1, planned, values) for i, planned in enumerate(plan.steps)],
        "rejected": [r.ref for r in plan.rejections],
        "ui_preferences": list(plan.ui_preferences),
    }


def _stopped(denied: int | None) -> dict[str, object]:
    if denied is None:
        return {"issues": []}
    return {
        "denied_plan": denied,
        "issues": [{
            "code": "plan_denied", "next": "stop", "denied_plan": denied,
            "guidance": "Keep this plan stopped until the user explicitly asks to resume it.",
        }],
    }


def _revision_result(
    result: dict[str, object], feedback: RevisionFeedback | None,
) -> dict[str, object]:
    """Attach corrections to fresh snapshots without mutating the plan or its numbering."""
    if feedback is None or result.get("cancelled"):
        return result
    numbers = [i + 1 for i in feedback.rejected]
    issue: dict[str, object] = {"code": "step_rejected", "next": "revise"}
    if feedback.reason is not None:
        guidance = (
            f"{feedback.reason} Ask what should replace the rejected steps, or call revise_plan "
            "with the same step numbers and the full ordered revised_intents, "
            "including the accepted intents."
        )
        issue.update(rejected_steps=numbers, guidance=guidance)
        result["guidance"] = guidance
    elif numbers and result["guidance"]:
        issue.update(
            previous_rejected_steps=numbers, uncovered_intents=result["uncovered_intents"],
            guidance="The correction applied. Review the remaining work using the new numbering.",
        )
    else:
        return result
    issues = result["issues"]
    assert isinstance(issues, list)
    issues.insert(0, issue)
    result.update(revision_status="needs_guidance", revision_applied=feedback.reason is None)
    return result


def _proposal_json(proposal: Proposal) -> dict[str, object]:
    supplied = {
        name: value for name, value in proposal.bindings.items() if name not in proposal.defaults
    }
    return {
        "revision": proposal.revision,
        **_plan_json(proposal.plan, proposal.bindings),
        **_proposal_coverage(proposal),
        "bindings": dict(proposal.bindings),
        "example_defaults": sorted(proposal.defaults),
        "unbound": {slot: i + 1 for slot, i in proposal.unbound.items()},
        "deferred_slots": sorted(proposal.plan.deferred_slots - proposal.bindings.keys()),
        "gaps": _gaps_json(
            proposal.plan.steps, supplied, proposal.plan.deferred_slots, proposal.done,
        ),
    }


def _proposal_coverage(proposal: Proposal) -> dict[str, object]:
    """Keep whole-request handoffs intact and report unresolved parts of a mixed plan."""
    plan = proposal.plan
    if not any(p.step for p in plan.steps):
        return {}
    pending = remaining(plan.intents, plan.steps, proposal.done)
    if not pending and not proposal.done:
        return {}
    missing = [str(p["intent"]) for p in pending]
    return {
        "uncovered_intents": missing,
        "issues": [*request_issues(plan), *pending],
        "guidance": _guidance(plan, missing, None),
    }


def _gaps_json(
    steps: Sequence[PlannedStep],
    bindings: Mapping[str, object],
    deferred_slots: frozenset[str],
    done: frozenset[int],
    readiness: Mapping[int, frozenset[Fact]] | None = None,
    pending: GapRequest | None = None,
    choice: str | None = None,
) -> list[dict[str, object]]:
    """Report each gap where it originates, with the first consumer owning each missing slot."""
    seen = {slot for p in steps if p.step for slot in p.step.output_slots}
    seen_facts: set[Fact] = set()
    gaps = []
    readiness = readiness or {}
    waiting_choice = next((i for i in readiness if steps[i].pending), None)
    choice_origin = pending.step if pending and choice else waiting_choice
    for i, planned in enumerate(steps):
        if i in done:
            continue
        active = pending if pending and pending.step == i else None
        if planned.pending and choice_origin is not None and i != choice_origin:
            continue
        used = slots_of(planned.step or Step("gap", requires=planned.facts)) - bindings.keys()
        if i == waiting_choice:
            used = frozenset(
                slot for step in steps if step.pending and step.step for slot in slots_of(step.step)
            ) - bindings.keys()
        waiting_for = readiness.get(i, frozenset())
        slots = used - seen
        if pending:
            slots -= pending.slots
        if active:
            slots |= active.slots - bindings.keys()
            if choice:
                slots = frozenset({choice})
        seen.update(used)
        facts = active.facts if active and not choice else (
            planned.facts if planned.step is None else frozenset()
        )
        agent = planned.step is None and (not facts or bool(facts - seen_facts))
        if used and not slots and not (active or waiting_for):
            agent = False
        seen_facts.update(facts)
        if not (slots or waiting_for or agent or active):
            continue
        deferred = slots if i == waiting_choice else slots & deferred_slots
        if active:
            deferred = frozenset()
        detail = active.detail if active else ""
        if not active and agent and not facts and has_named_owner(planned.intent):
            detail = _OWNER_GUIDANCE
        gaps.append({
            "step": i + 1,
            "slots": sorted(slots - deferred),
            "deferred_slots": sorted(deferred),
            "waiting_for": sorted(bind_text(str(fact), bindings) for fact in waiting_for),
            "facts": sorted(bind_text(str(fact), bindings) for fact in facts),
            "needs_agent": agent or bool(active and not slots),
            "awaiting_reply": active is not None,
            "detail": detail,
        })
    return gaps


def _waiting_issues(state: TrackerState) -> list[dict[str, object]]:
    """Report a pending observation while waiting or on a detour, never after arrival."""
    def location(index: int) -> dict[str, object]:
        planned = state.steps[index].planned
        details: dict[str, object] = {"step": index + 1, "ref": planned.ref}
        if planned.step and (target := planned.step.action_target or planned.step.look_target):
            details["target"] = target_details(target, state.bindings)
        return details

    if state.current is not None and state.status in (PlanStatus.ACTIVE, PlanStatus.PAUSED):
        tracked = state.steps[state.current]
        attempt = state.attempts.get(tracked.key)
        if attempt and attempt.get("manual"):
            return [{
                "code": "waiting", "next": "wait", **location(state.current),
                "attempt_id": attempt["id"],
                "guidance": "Wait for the user's action and check its receipt. Do not run it.",
            }]
    if not state.waiting_for or state.status not in (PlanStatus.WAITING, PlanStatus.PAUSED):
        return []
    issue: dict[str, object] = {
        "code": "waiting",
        "waiting_for": sorted(map(str, state.waiting_for)),
        "next": "wait",
        "guidance": "Wait for the pending result. Do not start the action again.",
    }
    # A final asynchronous action can finish dispatch before its results arrive.
    index = state.current
    if index is None:
        key = state.last_done
        index = next((i for i, step in enumerate(state.steps) if step.key == key), None)
    if index is not None:
        issue.update(location(index))
    return [issue]


def _invalid_input(tool: str, guidance: str, **evidence: object) -> ToolFailure:
    """Attach only known-safe argument evidence, never raw request or plugin text."""
    return ToolFailure(guidance, issue={
        "code": "invalid_input", "tool": tool, "next": "correct_input",
        "guidance": guidance, **evidence,
    })


def _step_number(
    tool: str, value: object, *, argument: str = "step", count: int | None = None,
) -> int:
    """Keep one-based numbers at the tool boundary. Never coerce booleans or floats."""
    if type(value) is not int:
        raise _invalid_input(tool, f"{argument} must be an integer.", argument=argument)
    if count == 0:
        raise _invalid_input(tool, "There are no steps to choose. Refresh the plan.")
    if value < 1 or (count is not None and value > count):
        bounds = {"allowed_range": [1, count]} if count is not None else {}
        guidance = (
            f"Refresh the plan and choose a step from 1 to {count}."
            if count is not None else f"{argument} must be at least 1."
        )
        raise _invalid_input(tool, guidance, argument=argument, received=value, **bounds)
    return value


def _validate_call(
    name: str, handler: Handler, args: tuple[object, ...], kwargs: Mapping[str, object],
    props: Mapping[str, object], required: Sequence[str],
) -> None:
    """Reject malformed tool arguments before calling any host code.

    A TypeError inside the implementation is a separate failure and must propagate.
    """
    try:
        supplied = signature(handler).bind(*args, **kwargs)
    except TypeError as error:
        raise _invalid_input(name, f"{name}: {error}") from error
    types = {
        "integer": int, "boolean": bool, "string": str, "object": Mapping, "array": Sequence,
    }
    for key, value in supplied.arguments.items():
        schema = props.get(key)
        if not isinstance(schema, Mapping) or (value is None and key not in required):
            continue
        kind = schema.get("type")
        if kind in types and (
            not isinstance(value, types[kind])
            or (kind == "integer" and isinstance(value, bool))
            or (kind == "array" and isinstance(value, str | bytes))
        ):
            raise _invalid_input(name, f"{key} must be {kind}.", argument=key)


_P = ParamSpec("_P")


def _plan_call(
    method: Callable[Concatenate[PlanTools, _P], dict[str, object]],
) -> Callable[Concatenate[PlanTools, _P], dict[str, object]]:
    """Serialize under the same session lock as the action, including direct Python calls."""
    name = method.__name__

    @wraps(method)
    def invoke(self: PlanTools, /, *args: _P.args, **kwargs: _P.kwargs) -> dict[str, object]:
        if self.response_version == 1:
            return method(self, *args, **kwargs)
        lock = self.session.lock
        try:
            reading = name in wire.READS
            with (
                lock.reading() if reading else lock,
                nullcontext() if reading else self._watch_status(),
            ):
                before = self._show_plan() if name in {
                    "advance_plan", "recheck_plan", "set_slots",
                } else None
                raw = method(self, *args, **kwargs)
                return self._response(name, raw, before)
        except (ToolFailure, PlanningBusy) as error:
            error.response = dict(wire.refusal(error.issues))
            raise

    return invoke


def _view_change(
    method: Callable[Concatenate[PlanTools, _P], dict[str, object]],
) -> Callable[Concatenate[PlanTools, _P], dict[str, object]]:
    """View preferences can change show_plan without changing plan progress."""
    @wraps(method)
    def invoke(self: PlanTools, /, *args: _P.args, **kwargs: _P.kwargs) -> dict[str, object]:
        with self.session.lock, self._watch_status():
            return method(self, *args, **kwargs)

    return invoke


class PlanTools:
    """Review and run a plan through a ``Session``. Use response_version=1 for flat replies."""

    def __init__(
        self, session: Session, *, response_version: int = 2,
        on_status: Callable[[dict[str, object]], None] | None = None,
    ) -> None:
        if type(response_version) is not int or response_version not in (1, 2):
            raise ValueError("response_version must be 1 or 2")
        if response_version == 1 and on_status is not None:
            raise ValueError("on_status requires response_version=2")
        self._on_status = on_status
        self._listeners: dict[Callable[[str], None], frozenset[str]] = {}
        self._listener_lock = Lock()
        self.response_version = response_version
        self.session = session
        settings = getattr(session, "_settings", {})
        self._auto_run_max_steps = int(settings.get("limit", 1))
        self._run_on_approve = bool(settings.get("run_on_approve", False))
        self._auto_continue_after_wait = bool(settings.get("continue", False))

    @contextmanager
    def _listen(
        self, reads: frozenset[str], changed: Callable[[str], None],
    ) -> Iterator[None]:
        """Watch selected reads for the lifetime of one client stream."""
        with self._listener_lock:
            self._listeners[changed] = reads
        try:
            yield
        finally:
            with self._listener_lock:
                del self._listeners[changed]

    @contextmanager
    def _watch_status(self) -> Iterator[None]:
        """Compare the live plan, even when a command addresses a different archive."""
        notify = self._on_status
        with self._listener_lock:
            listeners = self._listeners.copy()
        if notify is None and not listeners:
            yield
            return
        status = notify is not None or any("plan_status" in v for v in listeners.values())
        full = any("show_plan" in v for v in listeners.values())
        before = self.plan_status() if status else None
        previous = self.show_plan() if full else None
        yield
        after = self.plan_status() if status else None
        changed = set()
        if full and self.show_plan() != previous:
            changed.add("show_plan")
        if after != before:
            changed.add("plan_status")
        for send, reads in listeners.items():
            for name in reads & changed:
                send(name)
        if notify is not None and after is not None and after != before:
            try:
                with outside("clew.plugin.on_status"):
                    notify(after)
            except Exception as error:
                # The action already happened. A listener failure must not invite a retry.
                _log.warning("Plan status listener failed (%s)", type(error).__name__)

    def _response(
        self, name: str, raw: dict[str, object], before: dict[str, object] | None,
    ) -> dict[str, object]:
        """Use the addressed archive, never a different active request, for a denied edit."""
        denied = raw.get("denied_plan")
        progress_only = name == "plan_status"
        current = raw if "phase" in raw and name != "propose_plan" else self._show_plan()
        changed = before != current
        session = self.session
        plan = None
        if raw.get("cancelled"):
            current = raw
        elif isinstance(denied, int) or isinstance(current.get("denied_plan"), int):
            number = denied if isinstance(denied, int) else cast(int, current["denied_plan"])
            archived, state = session._denied_plan(number)
            current = {
                "phase": "denied", "revision": state.revision, "status": state.status.value,
                "denied_plan": number, "request": archived.request,
                "matching": archived.matching, "batch_called": archived.batch_called,
                "ui_preferences": list(archived.ui_preferences),
                "rejected": [r.ref for r in state.rejections],
                "bindings": dict(state.bindings), "intents": list(state.intents),
                "steps": [
                    {**_step_json(i, step.planned, state.bindings), "progress": step.progress.value}
                    for i, step in enumerate(state.steps, 1)
                ],
                "issues": raw.get("issues", []),
            }
            plan = wire.snapshot(
                current, state.revision, [step.key for step in state.steps],
                wire.coverage(archived.intents, archived.steps),
                progress_only=progress_only,
            )
        elif session.proposal is not None:
            proposal = session.proposal
            plan = wire.snapshot(
                current, proposal.revision, range(len(proposal.plan.steps)),
                wire.coverage(proposal.plan.intents, proposal.plan.steps),
                progress_only=progress_only,
            )
        elif session.state is not None:
            state = session.state
            if not progress_only and session._plan is not None:
                current = {
                    **current, "matching": session._plan.matching,
                    "batch_called": session._plan.batch_called,
                    "ui_preferences": list(session._plan.ui_preferences),
                }
            plan = wire.snapshot(
                current, state.revision, [step.key for step in state.steps],
                wire.coverage(state.intents, [step.planned for step in state.steps
                                              if step.fill_for is None]),
                progress_only=progress_only,
            )
        if plan is not None:
            if plan["phase"] == "denied":
                source, run = session._denied_plan(int(str(plan["denied_plan"])))
                occurrences = [step.planned for step in run.steps]
            elif session.proposal:
                source = session.proposal.plan
                occurrences = list(source.steps)
            else:
                assert session.state and session._plan
                source = session._plan
                occurrences = [item.planned for item in session.state.steps]
            plan["id"] = source.plan_id
            if progress_only and isinstance(plan.get("step"), dict):
                selected = cast(dict[str, object], plan["step"])
                selected["id"] = occurrences[cast(int, selected["number"]) - 1].occurrence_id
            if not progress_only:
                rows = cast(list[dict[str, object]], plan["steps"])
                for row, item in zip(rows, occurrences, strict=True):
                    row["id"] = item.occurrence_id
        issues = cast(list[dict[str, object]], current.get("issues", []))
        if name == "reapprove_plan":
            raw = {**raw, "reapproved_plan": session.reapproved_plan}
        return dict(wire.response(name, raw, plan, issues, changed=changed))

    @traced("clew.planning.configure_auto_continue")
    @_view_change
    def configure_auto_continue(self, auto_continue_after_wait: bool) -> dict[str, object]:
        """Set whether external results automatically resume an approved, undetoured wait."""
        if type(auto_continue_after_wait) is not bool:
            raise ToolFailure("auto_continue_after_wait must be a boolean")
        with self.session.lock:
            state_change(
                "planning.auto_continue_after_wait", self._auto_continue_after_wait,
                auto_continue_after_wait,
            )
            self._auto_continue_after_wait = auto_continue_after_wait
            self.session._settings["continue"] = auto_continue_after_wait
            self.session.checkpoint("configure_auto_continue_after_wait")
        return {"auto_continue_after_wait": auto_continue_after_wait}

    def external_update(self) -> list[TrackerEvent]:
        """Verify manual progress and apply the session's preference for native waits."""
        with self.session.lock, self._watch_status():
            return self.session.external_update(auto_continue=self._auto_continue_after_wait)

    @traced("clew.planning.configure_auto_run")
    def configure_auto_run(self, auto_run_max_steps: int) -> dict[str, object]:
        """Set this session's inclusive step limit for auto-run. Zero disables it."""
        if type(auto_run_max_steps) is not int or auto_run_max_steps < 0:
            raise ToolFailure("auto_run_max_steps must be a non-negative integer")
        with self.session.lock:
            state_change(
                "planning.auto_run_max_steps", self._auto_run_max_steps, auto_run_max_steps,
            )
            self._auto_run_max_steps = auto_run_max_steps
            self.session._settings["limit"] = auto_run_max_steps
            self.session.checkpoint("configure_auto_run_max_steps")
        return {"auto_run_max_steps": auto_run_max_steps}

    @traced("clew.planning.configure_run_on_approve")
    def configure_run_on_approve(self, run_on_approve: bool) -> dict[str, object]:
        """Set whether approvals run until completion or the first blocker in this session."""
        if type(run_on_approve) is not bool:
            raise ToolFailure("run_on_approve must be a boolean")
        with self.session.lock:
            state_change("planning.run_on_approve", self._run_on_approve, run_on_approve)
            self._run_on_approve = run_on_approve
            self.session._settings["run_on_approve"] = run_on_approve
            self.session.checkpoint("configure_run_on_approve")
        return {"run_on_approve": run_on_approve}

    def configure_matching(self, default_matching: Matching) -> dict[str, object]:
        """Set the matching default for future planning calls in this session only."""
        try:
            self.session.configure_matching(default_matching)
        except ValueError as error:
            raise ToolFailure(str(error)) from error
        return {"default_matching": default_matching}

    @traced("clew.planning.configure_ranking")
    def configure_ranking(
        self,
        categories: Sequence[str],
        weights: Mapping[str, float] | None = None,
        ui_costs: Mapping[str, float] | None = None,
    ) -> dict[str, object]:
        """Set ranking categories and weights before planning. The ui_preference weight applies
        when a request lists preferred surfaces."""
        with self.session.lock:
            if not self.session.idle or self.session.proposal is not None:
                raise ToolFailure("Configure ranking before proposing or starting a plan")
            old = self.session.planner
            base = old.config
            if weights is not None and not isinstance(weights, Mapping):
                raise ToolFailure("weights must be a mapping")
            if ui_costs is not None and not isinstance(ui_costs, Mapping):
                raise ToolFailure("ui_costs must be a mapping")
            if invalid := set(ui_costs or {}).difference(base.ui_costs):
                raise ToolFailure(f"Unknown widget operations: {invalid}")
            try:
                config = RankingConfig.from_mapping({
                    **base.to_dict(), "categories": categories,
                    "async_facts": self.session.tracker.config.async_facts,
                    "weights": {**vars(base.weights), **(weights or {})},
                    **{f"ui_{key}_cost": cost for key, cost in (ui_costs or {}).items()},
                })
            except (ValueError, OverflowError) as error:
                raise ToolFailure(str(error)) from error
            if unknown := set(weights or {}).difference(config.categories, {"ui_preference"}):
                raise ToolFailure(f"Weights must name selected categories. Invalid: {unknown}")
            if ui_costs and "ui_disruption" not in config.categories:
                raise ToolFailure("ui_costs requires the ui_disruption category")
            chosen = {name: getattr(config.weights, name) for name in config.categories}
            meaning = config.use_meaning and old.index.embeddings is not None
            if not any(w > 0 for name, w in chosen.items() if name != "meaning" or meaning):
                raise ToolFailure("Select at least one available category with a positive weight")
            self.session.use_planner(old.with_config(config))
            return {
                "categories": list(config.categories),
                "weights": {**chosen, "ui_preference": config.weights.ui_preference},
                "ui_costs": config.ui_costs if "ui_disruption" in chosen else None,
                "unavailable": ["meaning"] if "meaning" in chosen and not meaning else [],
            }

    @_plan_call
    def propose_plan(
        self, request: str, bindings: Mapping[str, object] | None = None, *,
        ui_preferences: Sequence[str] | None = None,
        matching: Matching | None = None,
    ) -> dict[str, object]:
        """Propose a plan and auto-run eligible short matches. Return its current phase."""
        with self.session.lock:
            try:
                proposal = self.session.propose(
                    request, bindings, ui_preferences=ui_preferences, matching=matching,
                )
                plan = proposal.plan
                if (
                    0 < len(plan.steps) <= self._auto_run_max_steps
                    and not plan.requires_review
                    and all(step.step is not None and step.scores.get("phrase") == 1.0
                            for step in plan.steps)
                ):
                    events = self.session.approve(auto_run=True)
                    return {
                        **self._run(events), **self._show_plan(), "auto_started": True,
                        "matching": plan.matching, "batch_called": plan.batch_called,
                        "requires_review": False,
                    }
            except ValueError as error:
                raise ToolFailure(str(error)) from error
            phase = "none" if plan.cancelled else "proposal"
            return {"phase": phase, **_proposal_json(proposal), "auto_started": False}

    @_plan_call
    def revise_plan(
        self,
        rejected_steps: Sequence[int],
        note: str = "",
        revised_intents: Sequence[str] | None = None,
        *,
        ui_preferences: Sequence[str] | None = None,
        matching: Matching | None = None,
        denied_plan: int | None = None,
    ) -> dict[str, object]:
        """Re-plan using rejected steps, a correction or a UI preference. For a route-only
        correction, send rejected_steps=[] and replacement ui_preferences. Send [] to clear them."""
        with self.session.lock:
            count = None
            if denied_plan is None:
                if self.session.proposal is not None:
                    count = len(self.session.proposal.plan.steps)
                elif self.session.state is not None:
                    count = len(self.session.state.steps)
            if isinstance(rejected_steps, str | bytes) or not isinstance(rejected_steps, Sequence):
                raise _invalid_input(
                    "revise_plan", "Send a list of step numbers.", argument="rejected_steps"
                )
            indexes = tuple(
                _step_number("revise_plan", n, argument="rejected_steps", count=count) - 1
                for n in rejected_steps
            )
            try:
                proposal = self.session.revise(
                    indexes, note,
                    revised_intents=revised_intents, require_guidance=True,
                    ui_preferences=ui_preferences, matching=matching, denied_plan=denied_plan,
                )
            except RevisionNeedsGuidance as error:
                if denied_plan is None and (self.session.proposal or self.session.state):
                    return self._read_snapshot()
                # An archived correction must never attach to a different active request.
                denied = self.session.latest_denied_plan if denied_plan is None else denied_plan
                return _revision_result(
                    {"phase": "none", "steps": [], **_stopped(denied)},
                    RevisionFeedback(indexes, str(error)),
                )
            except (ValueError, IndexError) as error:
                raise ToolFailure(str(error)) from error
            result = _revision_result(_proposal_json(proposal), self.session.revision_feedback)
            return {
                **result,
                "revision_status": "needs_guidance" if result["guidance"] else "revised",
                "revision_applied": True,
            }

    @_plan_call
    def set_slots(self, values: Mapping[str, object]) -> dict[str, object]:
        """Give data slots real values, e.g. {"shot": "sh0040"}, before or during a plan."""
        with self.session.lock:
            try:
                proposal = self.session.bind(values)
            except ValueError as error:
                raise ToolFailure(str(error)) from error
            if proposal is not None:
                return _revision_result(_proposal_json(proposal), self.session.revision_feedback)
            return self._run(self.session.recheck_gap())

    @_plan_call
    def approve_plan(self, run_through: bool | None = None) -> dict[str, object]:
        """Accept the plan. Override run-on-approve for this approval with run_through."""
        if run_through is not None and type(run_through) is not bool:
            raise ToolFailure("run_through must be a boolean")
        with self.session.lock:
            proposal = self.session.proposal
            if proposal is not None:
                plan = proposal.plan
                missing = _uncovered_intents(plan)
                if len(missing) == len(plan.intents):
                    raise ToolFailure(_guidance(plan, missing, plan.handoff) or "nothing to run")
            try:
                auto_run = self._run_on_approve if run_through is None else run_through
                return self._run(self.session.approve(auto_run=auto_run))
            except ValueError as error:
                raise ToolFailure(str(error)) from error

    @_plan_call
    def advance_plan(self) -> dict[str, object]:
        """Advance once when the user requests it. Never perform a personal action for them."""
        if self.session.proposal is not None or self.session.state is None:
            raise ToolFailure("Approve the proposal before advancing.")
        return self._run(self.session.advance())

    @_plan_call
    def continue_at_step(self, step: int) -> dict[str, object]:
        """Continue the plan at step N (1-based) from wherever the user is now, even after
        a detour. Earlier pending steps are skipped; only what step N needs is fixed."""
        try:
            with self.session.lock:
                state = self.session.state
                count = len(state.steps) if state is not None else None
                number = _step_number("continue_at_step", step, count=count)
                return self._run(self.session.jump_to(number - 1))
        except ToolFailure as error:
            issues = error.issues
            _log.warning(
                "continue_at_step rejected step %s (%s)",
                step if type(step) is int else "<invalid>",
                issues[0].get("code", "tool_failure") if issues else "tool_failure",
            )
            raise
        except (ValueError, IndexError) as error:
            raise ToolFailure(str(error)) from error

    @_plan_call
    def restore_plan_view(self, step: int) -> dict[str, object]:
        """Restore a saved view (0 for start) without replaying steps or changing progress."""
        try:
            self.session.views.restore(step)
        except ValueError as error:
            raise ToolFailure(str(error)) from error
        return {"restored": step, **self._read_snapshot()}

    @_plan_call
    def view_plan_step(self, step: int) -> dict[str, object]:
        """Show a numbered step adaptively and save its first preview if supported."""
        try:
            self.session.views.show(_step_number("view_plan_step", step))
        except (ValueError, RuntimeError) as error:
            raise ToolFailure(str(error)) from error
        return self._read_snapshot()

    @_plan_call
    def restore_step_view(self, step: int) -> dict[str, object]:
        """Restore the first preview of a numbered step."""
        try:
            self.session.views.restore_preview(_step_number("restore_step_view", step))
        except ValueError as error:
            raise ToolFailure(str(error)) from error
        return self._read_snapshot()

    @_plan_call
    def set_explanation_mode(self, enabled: bool) -> dict[str, object]:
        """Toggle the host's action and look guidance."""
        try:
            self.session.set_explanation_mode(enabled)
        except (ValueError, RuntimeError) as error:
            raise ToolFailure(str(error)) from error
        return self._read_snapshot()

    @_view_change
    def configure_navigation(self, previous_step_action: PreviousStepAction) -> dict[str, object]:
        """Set the session's Previous button default to restore or view."""
        try:
            self.session.configure_navigation(previous_step_action)
        except ValueError as error:
            raise ToolFailure(str(error)) from error
        return {"previous_step_action": previous_step_action}

    @_plan_call
    def recheck_plan(self) -> dict[str, object]:
        """Check the outstanding result without repeating or dispatching any step."""
        try:
            return self._run(self.session.recheck())
        except ValueError as error:
            raise ToolFailure(str(error)) from error

    @_plan_call
    def answer_plan(self, yes: bool, question_id: str | None = None) -> dict[str, object]:
        """Answer the displayed question. Repeat decisions require its current question_id."""
        if type(yes) is not bool:
            raise ToolFailure("yes must be a boolean")
        try:
            with self.session.lock:
                return self._run(self.session.answer(yes, question_id=question_id))
        except ValueError as error:
            raise ToolFailure(str(error)) from error

    @_plan_call
    def supply_gap_input(self, text: str) -> dict[str, object]:
        """Pass the user's reply to the current gap filler."""
        try:
            return self._run(self.session.supply_gap_input(text))
        except ValueError as error:
            raise ToolFailure(str(error)) from error

    @_plan_call
    def deny_plan(self) -> dict[str, object]:
        """Stop the approved plan and return its denied-plan ID."""
        with self.session.lock:
            try:
                self.session.deny()
            except ValueError as error:
                raise ToolFailure(str(error)) from error
            return self._show_plan()

    @_plan_call
    def reapprove_plan(self, denied_plan: int) -> dict[str, object]:
        """Restore a previously denied plan's progress after explicit user approval."""
        with self.session.lock:
            try:
                return self._run(self.session.reapprove(denied_plan))
            except ValueError as error:
                raise ToolFailure(str(error)) from error

    @_plan_call
    def discard_plan(self) -> dict[str, object]:
        """Discard the proposal currently under review."""
        self.session.discard()
        return self._read_snapshot()

    @_plan_call
    def plan_status(self) -> dict[str, object]:
        """Check progress and open questions. Use show_plan for all steps."""
        with self.session.lock.reading():
            state = self.session.state
            if self.response_version == 2 and state is not None and self.session.proposal is None:
                current = state.current
                step = None
                if current is not None:
                    tracked = state.steps[current]
                    step = _step_json(current + 1, tracked.planned, state.bindings)
                    step.update(key=tracked.key, progress=tracked.progress.value)
                return _revision_result({
                    "phase": "running", "status": state.status.value,
                    "current_step": current + 1 if current is not None else None,
                    "step": step, "requires_user_input": bool(step and step["user_input"]),
                    **_decision(self.session, state),
                }, self.session.revision_feedback)
            if (self.response_version == 2 or self.session.proposal
                    or self.session.revision_feedback):
                return {**self._show_plan(), "events": []}
            return self._run([])

    @_view_change
    def review_layout(self) -> dict[str, object]:
        """List the panels the user opened, closed or moved during this plan. Saves nothing."""
        try:
            self.session.layouts.open_review()
        except ValueError as error:
            raise ToolFailure(str(error)) from error
        return self._layout_review() or {}

    @_view_change
    def prefer_layout(
        self, changes: Sequence[Mapping[str, object]] | None = None
    ) -> dict[str, object]:
        """Save the reviewed panels for the next time. Pass [] to close the review unsaved."""
        review = self.session.layouts.review
        if review is None:
            raise ToolFailure("Call review_layout first.")
        starts = {c.widget: i for i, found in review.changes.items() for c in found}
        if changes is not None:
            chosen: dict[str, int] = {}
            for item in changes:
                if not isinstance(item, Mapping) or item.get("widget") not in starts:
                    raise ToolFailure(f"Not in the reviewed layout: {item!r}")
                widget, step = str(item["widget"]), item.get("step")
                if step is not None and type(step) is not int:
                    raise ToolFailure("step must be a step number")
                chosen[widget] = starts[widget] if step is None else step - 1
            starts = chosen
        try:
            return {"saved": self.session.layouts.prefer(starts)}
        except (OSError, ValueError) as error:
            raise ToolFailure(f"Not saved: {error}") from error

    @_view_change
    def use_original_layout(self, step: int) -> dict[str, object]:
        """Remove the saved layout from a step. The screen stays as it is now."""
        try:
            return {"removed": self.session.layouts.forget(step - 1)}
        except (OSError, ValueError) as error:
            raise ToolFailure(str(error)) from error

    def _layout_review(self) -> dict[str, object] | None:
        review = self.session.layouts.review
        if review is None:
            return None
        return {
            "changes": [
                {
                    "widget": change.widget, "change": change.kind.value,
                    "next_to": change.next_to, "step": i + 1,
                }
                for i, found in review.changes.items() for change in found
            ],
            "steps": [i + 1 for i in review.steps],
            "notes": list(review.notes),
        }

    def _mark_layouts(self, items: list[dict[str, object]], steps: Sequence[PlannedStep]) -> None:
        """Say which steps use a saved layout, and which have one that no longer fits."""
        layouts = self.session.layouts
        if not layouts.supported:
            return
        for i, (item, planned) in enumerate(zip(items, steps, strict=True)):
            item["preferred_panels"] = sorted(c.widget for c in layouts.at(steps, i))
            item["layout_outdated"] = layouts.outdated(planned)

    @_plan_call
    def show_plan(self) -> dict[str, object]:
        """The plan as the user sees it now: a proposal under review, or the running plan with
        each step's progress. Changes nothing."""
        return self._read_snapshot()

    def _read_snapshot(self) -> dict[str, object]:
        with self.session.lock.reading():
            return self._show_plan()

    def _show_plan(self) -> dict[str, object]:
        return _revision_result(self._snapshot(), self.session.revision_feedback)

    def _snapshot(self) -> dict[str, object]:
        session = self.session
        proposal, state = session.proposal, session.state
        previews = {
            "supports_previews": session.views.previews_supported,
            "supports_views": session.views.supported,
            "viewed_steps": session.views.previewed,
            "explanation_mode": session.explanation_mode,
            "previous_step_action": session.previous_step_action,
            "auto_continue_after_wait": self._auto_continue_after_wait,
            "supports_layouts": session.layouts.supported,
        }
        if proposal is not None:
            result = _proposal_json(proposal)
            for step in result["steps"]:  # type: ignore[attr-defined]
                i = step["number"] - 1
                default = StepProgress.RAN if i in proposal.done else StepProgress.PENDING
                step["progress"] = proposal.progress.get(i, default).value
            self._mark_layouts(result["steps"], proposal.plan.steps)  # type: ignore[arg-type]
            return {
                "phase": "proposal", **previews, **result,
                "status": state.status.value if state else None,
            }
        if state is None:
            return {"phase": "none", "steps": [], **_stopped(session.latest_denied_plan)}
        choice = session.pending_choice
        reapproved = session.reapproved_plan
        plan_steps = []
        for i, tracked in enumerate(state.steps):
            item = _step_json(i + 1, tracked.planned, state.bindings)
            item["progress"] = tracked.progress.value
            plan_steps.append(item)
        self._mark_layouts(plan_steps, [tracked.planned for tracked in state.steps])
        readiness = {i: state.deferred[step.key] for i, step in enumerate(state.steps)
                     if step.key in state.deferred}
        if state.current is not None and state.waiting_for:
            readiness[state.current] = readiness.get(state.current, frozenset()) | state.waiting_for
        return {
            "phase": "running",
            **previews,
            "request": session.request,
            **({"reapproved_plan": reapproved} if reapproved is not None else {}),
            **({"saved_views": session.views.saved} if session.views.supported else {}),
            "layout_review": self._layout_review(),
            **self._position(),
            "intents": list(state.intents),
            "steps": plan_steps,
            "bindings": dict(state.bindings),
            "deferred_slots": sorted(state.deferred_slots - state.bindings.keys()),
            "gaps": _gaps_json(
                [step.planned for step in state.steps], state.bindings, state.deferred_slots,
                frozenset(i for i, step in enumerate(state.steps) if step.done),
                readiness,
                session.pending_gap,
                choice,
            ),
            "status": state.status.value,
            **_decision(session, state),
            "pending_choice": choice,
            "rejected": [r.ref for r in state.rejections],
            "covered": any(s.planned.step is not None for s in state.steps),
            "handoff": None,
            "cancelled": False,
        }

    def _position(self) -> dict[str, object]:
        state = self.session.state
        if state is None or not (self.session.tracker.stepwise or state.require_user_input):
            return {}
        i = state.current
        step = state.steps[i].planned.step if i is not None else None
        return {
            "stepwise": self.session.tracker.stepwise,
            "current_step": i + 1 if i is not None else None,
            "requires_user_input": bool(step and step.user_input),
        }

    def _run(self, events: Sequence[TrackerEvent]) -> dict[str, object]:
        state = self.session.state
        result: dict[str, object] = {
            "events": [
                {
                    "kind": e.kind.value,
                    "message": (
                        state.issue["guidance"]
                        if state and state.issue and e.kind == EventKind.ERROR else e.message
                    ),
                    **({"reason": e.reason} if e.reason else {}),
                    **({"outputs": dict(e.outputs)} if e.outputs else {}),
                    "step": None if e.step is None else e.step + 1,
                }
                for e in events
            ]
        }
        if state is None:
            return {
                **result, "status": "none", "steps": [],
                **_stopped(self.session.latest_denied_plan),
            }
        return {
            **result,
            **self._position(),
            "status": state.status.value,
            **_decision(self.session, state),
            "bindings": dict(state.bindings),
            "deferred_slots": sorted(state.deferred_slots - state.bindings.keys()),
            "steps": [
                {"number": i + 1, "ref": s.planned.ref, "progress": s.progress.value}
                for i, s in enumerate(state.steps)
            ],
        }

    def call(self, name: str, arguments: Mapping[str, object] | None = None) -> dict[str, object]:
        """Run one tool by name (for hosts that dispatch tool calls themselves)."""
        for tool in self.definitions():
            if tool.name == name:
                if arguments is not None and (
                    not isinstance(arguments, Mapping)
                    or any(not isinstance(key, str) for key in arguments)
                ):
                    error = _invalid_input(name, "Send a mapping of named arguments.")
                    if self.response_version == 2 and name in wire.COMMANDS:
                        error.response = dict(wire.refusal(error.issues))
                    raise error
                return tool.handler(**dict(arguments or {}))
        raise _invalid_input(name, f"no tool {name!r}")

    def definitions(self) -> list[ToolDef]:
        """Plain tool definitions: add them to any MCP server or agent."""
        number = {"type": "integer"}
        text = {"type": "string"}
        boolean = {"type": "boolean"}

        def tool(
            name: str, handler: Handler, required: list[str], props: Mapping[str, object]
        ) -> ToolDef:
            doc = (handler.__doc__ or name).strip().splitlines()[0]
            if self.response_version == 2 and name == "propose_plan":
                doc += " " + wire.GUIDE

            def traced_handler(*args: object, **kwargs: object) -> dict[str, object]:
                with span(f"clew.tool.{name}", clew_tool_name=name):
                    try:
                        _validate_call(name, handler, args, kwargs, props, required)
                        return handler(*args, **kwargs)
                    except ToolFailure as error:
                        if self.response_version == 2 and name in wire.COMMANDS:
                            error.response = dict(wire.refusal(error.issues))
                        raise
                    except PlanningBusy as error:
                        failure = ToolFailure(str(error))
                        failure.response = error.response
                        raise failure from error

            traced_handler.__doc__ = handler.__doc__
            schema: dict[str, object] = {
                "type": "object",
                "properties": dict(props),
                "required": required,
            }
            return ToolDef(name, doc, schema, traced_handler)

        ui_preferences = {
            "type": "array",
            "description": "Host-defined surface names in preference order, favorite first.",
            "items": {"type": "string", "minLength": 1},
            "uniqueItems": True,
        }
        modes = {
            "type": "string", "enum": list(get_args(Matching)),
            "description": (
                "classic keeps the original planner. batched asks once for uncertain matches. "
                "ai also checks confident matches in one batch."
            ),
        }
        override = {
            **modes, "description": "Override for this call only. " + str(modes["description"]),
        }
        definitions = [
            tool(
                "configure_auto_continue", self.configure_auto_continue,
                ["auto_continue_after_wait"],
                {"auto_continue_after_wait": boolean},
            ),
            tool(
                "configure_run_on_approve", self.configure_run_on_approve, ["run_on_approve"],
                {"run_on_approve": boolean},
            ),
            tool(
                "configure_auto_run", self.configure_auto_run, ["auto_run_max_steps"],
                {"auto_run_max_steps": {**number, "minimum": 0}},
            ),
            tool(
                "configure_matching", self.configure_matching, ["default_matching"],
                {"default_matching": modes},
            ),
            tool(
                "configure_navigation", self.configure_navigation, ["previous_step_action"],
                {"previous_step_action": {
                    "type": "string", "enum": list(get_args(PreviousStepAction)),
                }},
            ),
            tool(
                "configure_ranking",
                self.configure_ranking,
                ["categories"],
                {
                    "categories": {
                        "type": "array", "minItems": 1, "uniqueItems": True,
                        "items": {"type": "string", "enum": [
                            *DEFAULT_CATEGORIES, *EXPERIMENTAL_CATEGORIES
                        ]},
                    },
                    "weights": {"type": "object", "additionalProperties": {
                        "type": "number", "minimum": 0,
                    }},
                    "ui_costs": {"type": "object", "additionalProperties": {
                        "type": "number", "minimum": 0,
                    }},
                },
            ),
            tool(
                "propose_plan",
                self.propose_plan,
                ["request"],
                {
                    "request": text, "bindings": {"type": "object"},
                    "ui_preferences": ui_preferences, "matching": override,
                },
            ),
            tool(
                "revise_plan",
                self.revise_plan,
                ["rejected_steps"],
                {
                    "rejected_steps": {"type": "array", "items": number},
                    "note": text,
                    "revised_intents": {"type": "array", "items": text},
                    "denied_plan": {**number, "minimum": 1},
                    "ui_preferences": ui_preferences,
                    "matching": override,
                },
            ),
            tool("set_slots", self.set_slots, ["values"], {"values": {"type": "object"}}),
            tool("approve_plan", self.approve_plan, [], {"run_through": boolean}),
            tool("advance_plan", self.advance_plan, [], {}),
            tool("continue_at_step", self.continue_at_step, ["step"], {"step": number}),
            tool("plan_status", self.plan_status, [], {}),
            tool("show_plan", self.show_plan, [], {}),
            tool("discard_plan", self.discard_plan, [], {}),
            tool("deny_plan", self.deny_plan, [], {}),
            tool("reapprove_plan", self.reapprove_plan, ["denied_plan"],
                 {"denied_plan": {**number, "minimum": 1}}),
            tool("answer_plan", self.answer_plan, ["yes"], {"yes": boolean, "question_id": text}),
            tool("recheck_plan", self.recheck_plan, [], {}),
            tool("supply_gap_input", self.supply_gap_input, ["text"], {"text": text}),
        ]
        if self.session.views.supported:
            definitions.append(
                tool("restore_plan_view", self.restore_plan_view, ["step"], {"step": number})
            )
        if self.session.views.previews_supported:
            definitions.append(
                tool("view_plan_step", self.view_plan_step, ["step"], {"step": number})
            )
            if self.session.views.supported:
                definitions.append(
                    tool("restore_step_view", self.restore_step_view, ["step"], {"step": number})
                )
        if self.session.layouts.supported:
            definitions += [
                tool("review_layout", self.review_layout, [], {}),
                tool("prefer_layout", self.prefer_layout, [], {"changes": {
                    "type": "array",
                    "items": {
                        "type": "object", "required": ["widget"],
                        "properties": {"widget": text, "step": {**number, "minimum": 1}},
                    },
                }}),
                tool("use_original_layout", self.use_original_layout, ["step"], {"step": number}),
            ]
        if self.session.explanation_mode is not None:
            definitions.append(tool(
                "set_explanation_mode", self.set_explanation_mode, ["enabled"], {"enabled": boolean}
            ))
        return definitions
