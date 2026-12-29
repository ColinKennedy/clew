"""Local scenario ranking evaluation and weight sweeps."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from copy import copy, deepcopy
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from multiprocessing import get_context
from pathlib import Path
from statistics import mean
from typing import NotRequired, TypeAlias, TypedDict, cast

import numpy as np
from gherkin.parser import Parser
from gherkin.parser_types import ScenarioEnvelope
from numpy.typing import NDArray

from clew.config import FactorWeightsData, RankingConfig, weight_grid
from clew.index import SearchIndex
from clew.model import Fact, ObservedState, Pin, PinScope, Scenario, Screen, Step, Target
from clew.planning import Planner
from clew.ranking import fuse
from clew.replay import ReplayReport
from clew.run_scoring import (
    ExpectedEnd,
    RunGrade,
    RunRecord,
    grade_run,
    path_distance,
    route_widgets,
)
from clew.telemetry import annotate, extract_context, span, trace_carrier, traced
from clew.testing import ScenarioTest
from clew.tracking import TrackingConfig
from clew.turn_scoring import ReferenceEnd, ReferenceStep, assess, freeze_end, reference_steps
from clew.visibility import Feature

RouteJudge: TypeAlias = Callable[[dict[str, object]], object]

_Setting: TypeAlias = tuple[str, float, bool, RankingConfig]


@dataclass(frozen=True)
class Case:
    """One evaluation request and the route expected for it."""
    name: str
    request: str
    intents: tuple[str, ...]
    expected: tuple[str, ...]
    state: ObservedState = field(default_factory=ObservedState)
    holdout: bool = False
    end: ExpectedEnd | None = None
    steps: tuple[Step, ...] = ()
    observations: tuple[ObservedState, ...] = ()
    reject: bool = False
    """The app has no way to do this. The right plan leaves the whole request uncovered."""

    def graded_path(self, actual: Sequence[str]) -> list[str]:
        """A refused request may have any number of gaps, so only its curated steps count."""
        return [ref for ref in actual if ref != "GAP"] if self.reject else list(actual)

    def guidance(self, mode: Guidance, planner: Planner | None = None) -> list[object]:
        """Render one occlusion. Replay cases already contain their bound steps."""
        return _guided_context(self, planner, mode)

    @classmethod
    def from_replay(  # noqa: DC04 - public constructor used by the host
        cls, test: ScenarioTest, report: ReplayReport, *, holdout: bool = False
    ) -> Case:
        """Use the same bound route and observed screens as a successful scenario test."""
        steps = report.scenario.steps
        states = tuple(o.before for o in report.outcomes if o.before is not None)

        if not report.ok or not steps or len(states) != len(steps):
            raise ValueError(f"Cannot evaluate incomplete replay {test.id}: {report}")

        if tuple(s.id for s in steps) != tuple(s.id for s in test.scenario.steps):
            raise ValueError(f"Replay does not match {test.id}")

        request = _bound_request(report)

        end = _expected_end(states[0], steps)

        return cls(
            name=test.id,
            request=request,
            intents=tuple(step.action or step.look or request for step in steps),
            expected=tuple(f"{test.stem}/{step.id}" for step in steps),
            state=states[0],
            holdout=holdout,
            end=end if end.descriptions() else None,
            steps=steps,
            observations=states,
        )


# Stays here because it needs Case at import.
GapJudge: TypeAlias = Callable[[Case, str], float]  # colint: ignore[STY-004]


class Guidance(StrEnum):
    """How much of the expected route an agent is given."""
    INTENT = "intent"
    OUTCOME = "intent-outcome"
    STEPS = "intent-steps-outcome"  # noqa: DC06 - Guidance choice, selected by value
    ACTION = "action"
    EXPLANATION = "explanation"
    BOTH = "action-explanation"


class _ContextChange(TypedDict):
    kind: str
    widget: str
    next_to: str | None


class _ContextStep(TypedDict):
    action: str | None
    look: str | None
    action_tip: NotRequired[str | None]
    explanation_tip: NotRequired[str | None]
    requirements: NotRequired[list[str]]  # noqa: DC06 - key of a JSON record, read by name from stored data
    action_target: NotRequired[str | None]
    explanation_target: NotRequired[str | None]
    layout: NotRequired[list[_ContextChange]]


@dataclass(frozen=True)
class AgentRun:
    """What an agent did on one case: its step path, gap outputs and run record."""
    path: tuple[str, ...]
    gap_outputs: tuple[str, ...] = ()
    record: RunRecord | None = None


# Stays here because it needs AgentRun and Case at import.
Agent: TypeAlias = Callable[  # colint: ignore[STY-004]
    [Case, Sequence[object]], Sequence[str] | AgentRun
]


class RouteReference(TypedDict):
    """The expected route of a case, as saved with a result."""
    request: str
    steps: list[ReferenceStep]
    outcome: list[str]
    guidance: list[object]
    end: ReferenceEnd | None
    reject: bool


class CandidateNorm(TypedDict, total=False):
    """The factor scores of one ranked candidate."""
    ui_disruption: float  # noqa: DC06 - accessed by category name
    selection_continuity: float  # noqa: DC06 - accessed by category name
    prerequisite_readiness: float  # noqa: DC06 - accessed by category name
    chunk_continuity: float  # noqa: DC06 - accessed by category name
    keyword: float
    meaning: float
    ui: float  # noqa: DC06 - key of a JSON record, read by name from stored data
    followed: float
    keyword_per_intent: list[float]  # noqa: DC06 - key of a JSON record, read by name from stored data
    meaning_per_intent: list[float] | None  # noqa: DC06 - key of a JSON record, read by name from stored data


class Candidate(TypedDict, total=False):
    """One candidate saved for a later weight sweep."""
    unit: str
    template_group: int  # noqa: DC06 - read as a key in stored candidate JSON
    path: list[str]
    norm: CandidateNorm
    adjust: dict[str, float]
    fused: float
    judge_rank: int | None


class CachedStep(TypedDict):
    """The candidates ranked for one expected step."""
    expected: str
    candidates: list[Candidate]


class Result(TypedDict):
    """The saved record of one evaluation run."""
    case: str
    holdout: bool
    repeat: int  # noqa: DC06 - key of a JSON schema, read by name from stored data
    level: int
    actual: list[str]
    expected: list[str]
    distance: int  # noqa: DC06 - key of a JSON result record
    cache: list[CachedStep]
    gap_scores: list[float]
    label: NotRequired[dict[str, str]]
    guidance: NotRequired[str]
    record: NotRequired[RunRecord]
    allowed_widgets: NotRequired[list[str]]
    reference: NotRequired[RouteReference]
    assessment: NotRequired[dict[str, object]]  # noqa: DC06 - serialized evaluation report
    review: NotRequired[dict[str, object]]
    review_error: NotRequired[str]  # noqa: DC06 - serialized evaluation report
    error: NotRequired[str]  # noqa: DC06 - JSON field
    duration_seconds: NotRequired[float]  # noqa: DC06 - JSON field
    grade: NotRequired[RunGrade]  # noqa: DC06 - key of a JSON record, read by name from stored data


class SweepResult(TypedDict):
    """The scores of one set of weights in a sweep."""
    weights: FactorWeightsData
    tune: float | None  # noqa: DC06 - key of a JSON record, read by name from stored data
    holdout: float | None
    model: NotRequired[str]
    label: NotRequired[dict[str, str]]


class FactorPoint(TypedDict):
    """The change in score at one weight of one ranking factor."""
    model: str
    factor: str
    weight: float  # noqa: DC06 - JSON field
    baseline: float
    available: bool
    tune_delta: float | None  # noqa: DC06 - JSON field
    holdout_delta: float | None  # noqa: DC06 - JSON field


class RankerCaseResult(TypedDict):
    """How one set of ranker weights did on one case."""
    case: str
    expected: tuple[str, ...]
    actual: list[str]
    route_score: float  # noqa: DC06 - read from the serialized report
    remaining_gaps: int  # noqa: DC06 - read from the serialized report
    missing_facts: list[str]
    guidance_gaps: int  # noqa: DC06 - key in the ranker report
    async_waits: int  # noqa: DC06 - key in the ranker report
    user_inputs: int  # noqa: DC06 - key in the ranker report


class RankerWeightPoint(TypedDict):
    """The results of all cases at one share of one ranking factor."""
    factor: str
    share: float
    baseline: bool
    weights: FactorWeightsData
    mean_route_score: float  # noqa: DC06 - read from the serialized report
    remaining_gaps: int  # noqa: DC06 - read from the serialized report
    cases: list[RankerCaseResult]
    guidance_gaps: int  # noqa: DC06 - key in the ranker report
    async_waits: int  # noqa: DC06 - key in the ranker report
    user_inputs: int  # noqa: DC06 - key in the ranker report


@dataclass
class _RankerBatch:
    cases: Sequence[Case]
    library: Mapping[str, Scenario]
    index: SearchIndex
    queries: dict[str, NDArray[np.float32]]
    async_facts: frozenset[str]
    carrier: dict[str, str] | None = None

    def score(self, setting: _Setting) -> RankerWeightPoint:
        factor, share, baseline, config = setting
        async_facts = self.async_facts

        with extract_context(self.carrier):
            planner = Planner(self.library, self.index, config)
            scored: list[RankerCaseResult] = []

            for case in self.cases:
                plan = planner._plan(
                    case.intents, case.state, query_vectors=self.queries.get(case.name)
                )
                path, gaps = plan.path, plan.gaps
                scored.append(RankerCaseResult(
                    case=case.name,
                    expected=case.expected,
                    actual=path,
                    route_score=grade_run(case.expected, path, None, threshold=0)["route_score"],
                    remaining_gaps=len(gaps),
                    missing_facts=sorted(str(fact) for gap in gaps for fact in gap.facts),
                    guidance_gaps=sum(
                        not gap.facts or any(f.name not in async_facts for f in gap.facts)
                        for gap in gaps
                    ),
                    async_waits=sum(any(f.name in async_facts for f in g.facts) for g in gaps),
                    user_inputs=sum(bool(s.step and s.step.user_input) for s in plan.steps),
                ))

            return RankerWeightPoint(
                factor=factor,
                share=share,
                baseline=baseline,
                weights=config.report_weights(),
                mean_route_score=mean(row["route_score"] for row in scored),
                remaining_gaps=sum(row["remaining_gaps"] for row in scored),
                guidance_gaps=sum(row["guidance_gaps"] for row in scored),
                async_waits=sum(row["async_waits"] for row in scored),
                user_inputs=sum(row["user_inputs"] for row in scored),
                cases=scored,
            )


def _bound_request(report: ReplayReport) -> str:
    """Fill the replayed values into the scenario name."""
    request = report.scenario.name

    for key, value in report.bindings.items():
        request = request.replace(f"<{key}>", value)

    return request


def _expected_end(start: ObservedState, steps: Sequence[Step]) -> ExpectedEnd:
    """Work out what replaying ``steps`` from ``start`` should leave behind."""
    # Grade authored effects only. Later changes supersede earlier ones.
    facts: frozenset[Fact] = frozenset()
    screen = Screen(start.visible, start.collapsed)
    touched: set[str] = set()

    for step in steps:
        facts = _apply_results(facts, step)
        screen = screen.apply(step.changes)
        touched.update(change.widget for change in step.changes)

    end = ExpectedEnd(
        open=(screen.visible - screen.collapsed) & touched,
        collapsed=screen.collapsed & touched,
        hidden=frozenset(touched - screen.visible),
        facts=facts,
    )

    return end


def _apply_results(facts: frozenset[Fact], step: Step) -> frozenset[Fact]:
    return (
        frozenset(
            fact
            for fact in facts
            if not any(
                result.name == fact.name and result.kwargs.keys() == fact.kwargs.keys()
                for result in step.results_in
            )
        )
        | step.results_in
    )


def load_cases(path: Path) -> list[Case]:
    """Read request/expected path cases and their starting observation from Gherkin."""
    with span("clew.load.cases", clew_path=path.as_posix()):
        feature = Parser().parse(path.read_text(encoding="utf-8"))["feature"]

    cases: list[Case] = []

    for child in feature["children"]:
        if "scenario" not in child:
            raise ValueError("evaluation features contain standalone scenarios")

        scenario = cast(ScenarioEnvelope, child)["scenario"]
        values: dict[str, str] = {}
        visible: set[str] = set()
        collapsed: set[str] = set()
        facts: set[Fact] = set()
        pins: set[Pin] = set()
        end_widgets: dict[str, set[str]] = {
            "end-open": set(),
            "end-collapsed": set(),
            "end-hidden": set(),
        }
        end_facts: set[Fact] = set()

        for step in scenario["steps"]:
            key, sep, value = step["text"].partition(" ")

            if not sep:
                raise ValueError(f"missing value in {step['text']!r}")

            if key == "visible":
                visible.update(value.split())
            elif key == "collapsed":
                collapsed.update(value.split())
            elif key == "fact":
                facts.add(Fact.parse(value))
            elif key == "pin":
                target, scope = value.split()
                pins.add(Pin(Target.parse(target), PinScope(scope)))
            elif key in end_widgets:
                end_widgets[key].update(value.split())
            elif key == "end-fact":
                end_facts.add(Fact.parse(value))
            elif step["text"] == "reject request":
                values["path"] = ""
            elif key in {"request", "intents", "path"}:
                values[key] = value
            else:
                raise ValueError(f"unknown evaluation step: {step['text']}")

        state = ObservedState(
            visible=frozenset(visible | collapsed),
            collapsed=frozenset(collapsed),
            facts=frozenset(facts),
            pins=frozenset(pins),
        )
        cases.append(
            Case(
                scenario["name"],
                values["request"],
                tuple(v.strip() for v in values.get("intents", values["request"]).split("|")),
                tuple(values["path"].split()),
                state,
                any(tag["name"] == "@holdout" for tag in scenario["tags"]),
                ExpectedEnd(
                    frozenset(end_widgets["end-open"]),
                    frozenset(end_widgets["end-collapsed"]),
                    frozenset(end_widgets["end-hidden"]),
                    frozenset(end_facts),
                )
                if end_facts or any(end_widgets.values())
                else None,
                reject=not values["path"],
            )
        )

    return cases


def check_expected_visibility(case: Case, library: Mapping[str, Scenario]) -> None:
    """Check that an explicit benchmark route can be found by search or repair."""
    for ref in case.expected:
        name, _, _ = ref.rpartition("/")
        scenario = library.get(name)

        if scenario is not None and not any(
            scenario.visibility.allows(feature) for feature in (Feature.SEARCH, Feature.FILL)
        ):
            raise ValueError(f"{case.name}: expected step {ref!r} is hidden from search and fill")


def _expected_steps(case: Case, planner: Planner | None) -> list[Step]:
    if case.steps:
        return list(case.steps)

    if not planner:
        raise ValueError("a request fixture needs a planner to resolve its steps")

    check_expected_visibility(case, planner.lib.scenarios)

    return [
        planner.lib.steps[(scenario, step)]
        for scenario, _, step in (ref.rpartition("/") for ref in case.expected)
        if scenario
    ]


def _context(case: Case, planner: Planner, level: int) -> Sequence[object]:
    """The five information levels, available to an agent under evaluation."""
    if not 1 <= level <= 5:
        raise ValueError("information level must be from 1 to 5")

    if level == 1:
        return []

    steps = _expected_steps(case, planner)

    if level == 2:
        return sorted({str(fact) for step in steps for fact in step.results_in})

    details: list[object] = []

    for step in steps:
        item: _ContextStep = {"action": step.action, "look": step.look}

        if level >= 4:
            item["action_tip"] = step.action_tip
            item["explanation_tip"] = step.explanation_tip

        if level == 5:
            item["requirements"] = sorted(map(str, step.requires))
            item["action_target"] = str(step.action_target) if step.action_target else None
            item["explanation_target"] = (
                str(step.explanation_target) if step.explanation_target else None
            )
            item["layout"] = [cast(_ContextChange, asdict(change)) for change in step.changes]

        details.append(item)

    return details


def _guided_context(case: Case, planner: Planner | None, guidance: Guidance) -> list[object]:
    if guidance is Guidance.INTENT:
        return []

    details: list[object] = []

    if case.end is not None:
        details.append({"outcome": case.end.descriptions()})

    if guidance is Guidance.OUTCOME:
        return details

    steps: list[object] = []

    for step in _expected_steps(case, planner):
        # Structured cues stay private unless that color is explicitly requested.
        item: _ContextStep = {
            "action": step.action,
            "look": step.look if step.action is None else None,
        }

        if guidance in (Guidance.ACTION, Guidance.BOTH):
            item["action_target"] = (
                str(step.action_target) if step.action_target is not None else None
            )
            item["action_tip"] = step.action_tip

        if guidance in (Guidance.EXPLANATION, Guidance.BOTH):
            item["look"] = step.look
            item["explanation_target"] = (
                str(step.look_target) if step.look_target is not None else None
            )
            item["explanation_tip"] = step.explanation_tip

        steps.append(item)

    details.append({"steps": steps})

    return details


def label_name(label: Mapping[str, str] | None) -> str:
    """A short display name for an opaque host label, e.g. ``claude:sonnet`` (agent, then model)."""
    if not label:
        return "unlabeled"

    ordered = [label[key] for key in ("agent", "model") if key in label]
    ordered += [value for key, value in sorted(label.items()) if key not in ("agent", "model")]

    return ":".join(ordered)


def _cache_steps(case: Case, planner: Planner) -> list[CachedStep]:
    """Re-observe each question on the screen its expected predecessors would leave."""
    state = case.state
    cache: list[CachedStep] = []
    previous: tuple[str, str] | None = None

    for position, ref in enumerate(case.expected):
        if case.observations:
            state = case.observations[position]

        intent = case.intents[min(position, len(case.intents) - 1)]
        plan = planner.plan([intent], state, trace=True, previous=previous)

        if not plan.trace:
            raise RuntimeError("The planner returned no trace although one was requested.")

        expansion = plan.trace["expansions"][0]
        cache.append(
            {"expected": ref, "candidates": cast(list[Candidate], expansion["candidates"])}
        )

        if ref != "GAP":
            scenario, step_id = ref.rsplit("/", 1)
            previous = (scenario, step_id)

            if case.observations:
                continue

            step = planner.lib.steps[(scenario, step_id)]
            screen = Screen(state.visible, state.collapsed).apply(step.changes)
            state = replace(
                state,
                visible=screen.visible,
                collapsed=screen.collapsed,
                facts=_apply_results(state.facts, step),
            )

    return cache


def _review_reason(review: Mapping[str, object]) -> str:
    """Read the reason. It may be blank only when the reviewer abstains."""
    reason = review.get("reason")

    if not isinstance(reason, str) or (
        not reason.strip() and review.get("abstain") is not True
    ):
        raise ValueError("expected a review reason")

    return reason


def _review_rationale(review: Mapping[str, object]) -> dict[str, object]:
    """Read either a summary with an explanation, or a single reason."""
    rationale: dict[str, object]

    if "summary" in review or "explanation" in review:
        summary, explanation = review.get("summary"), review.get("explanation")

        if (
            not isinstance(summary, str)
            or not summary.strip()
            or len(summary.strip().splitlines()) != 1
        ):
            raise ValueError("expected a single-line review summary")

        if not isinstance(explanation, str) or not explanation.strip():
            raise ValueError("expected a review explanation")

        rationale = {
            "summary": summary.strip(),
            "explanation": explanation.strip(),
            "reason": f"{summary.strip()}\n\n{explanation.strip()}",
        }
    else:
        rationale = {"reason": _review_reason(review)}

    return rationale


def _check_review_scores(review: Mapping[str, object]) -> None:
    """Reject a review whose scores are not numbers from 0 to 1."""
    for name in ("fulfillment", "efficiency"):
        value = review.get(name)

        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not 0 <= value <= 1
        ):
            raise ValueError(f"expected {name} between 0 and 1")


def review_routes(rows: Sequence[Result], judge: RouteJudge) -> None:
    """Review frozen evidence without sharing grades or traverser identity."""
    for row in rows:
        row.pop("review", None)
        row.pop("review_error", None)

        try:
            with span("clew.evaluate.route_judge"):
                record, reference = row.get("record"), row.get("reference")

                if record is None or reference is None:
                    raise ValueError("route review requires a recorded attempt and reference")

                review = judge(deepcopy({
                    "record": record, "reference": reference, "actual": row["actual"],
                    "expected": row["expected"],
                }))

                if not isinstance(review, dict):
                    raise ValueError("expected a review object")

                rationale = _review_rationale(review)

                if review.get("abstain") is True:
                    row["review"] = {"abstain": True, **rationale}

                    if "reviewer" in review:
                        row["review"]["reviewer"] = review["reviewer"]

                    continue

                _check_review_scores(review)

                events = review.get("events", [])

                if not isinstance(events, list) or any(
                    type(i) is not int or not 0 <= i < len(record["events"]) for i in events
                ):
                    raise ValueError("invalid review event indices")

                row["review"] = {
                    "fulfillment": review["fulfillment"],
                    "efficiency": review["efficiency"],
                    **rationale,
                    "events": events,
                }

                if "reviewer" in review:
                    row["review"]["reviewer"] = review["reviewer"]
        except Exception as exc:
            row["review_error"] = str(exc)


def _variants(
    levels: Sequence[int], guidance: Sequence[Guidance | str] | None
) -> list[tuple[int, Guidance | None]]:
    """List the information levels to run. Guidance modes replace the numbered levels."""
    variants: list[tuple[int, Guidance | None]]

    if guidance is None:  # colint: ignore[API-006] - empty is not None
        variants = [(level, None) for level in levels]
    else:
        modes = list(Guidance)
        variants = [(modes.index(mode) + 1, mode) for mode in map(Guidance, guidance)]

    return variants


def evaluate(
    cases: Sequence[Case],
    planner: Planner,
    *,
    repeats: int = 1,
    levels: Sequence[int] = (1,),
    guidance: Sequence[Guidance | str] | None = None,
    min_route_score: float | None = None,
    agent: Agent | None = None,
    gap_judge: GapJudge | None = None,
    route_judge: RouteJudge | None = None,
    label: Mapping[str, str] | None = None,
    tag: str | None = None,
    cache_steps: bool = True,
) -> list[Result]:
    """Run every case at each information level.

    ``label`` is an opaque host-supplied description of what produced the results (for
    example ``{"agent": "claude", "model": "sonnet"}``). It is stored on every result, whose
    cached traces then belong to that label. ``tag`` adds batch metadata to that label.
    """
    if repeats < 1:
        raise ValueError("repeats must be positive")

    # Kept explicit: zero differs from None
    if min_route_score is not None and not 0 <= min_route_score <= 1:  # colint: ignore[API-006]
        raise ValueError("route threshold must be between 0 and 1")

    variants = _variants(levels, guidance)

    stored = dict(label or {})

    if tag is not None:  # colint: ignore[API-006] - "" is not None
        if not tag.strip():
            raise ValueError("run tag cannot be blank")

        stored["tag"] = tag

    results: list[Result] = []

    for case in cases:
        steps = _expected_steps(case, planner)
        cache = _cache_steps(case, planner) if cache_steps else []
        allowed = route_widgets(steps)

        if case.end is not None:
            allowed |= case.end.open | case.end.collapsed | case.end.hidden

        for level, mode in variants:
            context = (
                _context(case, planner, level) if mode is None else case.guidance(mode, planner)
            )

            for run in range(repeats):
                response = (
                    agent(case, context) if agent else planner.plan(case.intents, case.state).path
                )
                actual = list(response.path if isinstance(response, AgentRun) else response)
                gap_scores = []

                if gap_judge and isinstance(response, AgentRun):
                    gap_scores = [gap_judge(case, text) for text in response.gap_outputs]

                    if any(not 0 <= score <= 1 for score in gap_scores):
                        raise ValueError("gap judge scores must be between 0 and 1")

                row: Result = {
                    "case": case.name,
                    "holdout": case.holdout,
                    "repeat": run + 1,
                    "level": level,
                    "actual": actual,
                    "expected": list(case.expected),
                    "distance": path_distance(case.graded_path(actual), case.expected),
                    "cache": cache,
                    "gap_scores": gap_scores,
                }

                if stored:
                    row["label"] = stored

                if mode is not None:
                    row["guidance"] = mode.value

                if isinstance(response, AgentRun) and response.record is not None:
                    row["record"] = response.record
                    row["allowed_widgets"] = sorted(allowed)
                    stop = response.record.get("stop", "end_turn")

                    if stop != "end_turn":
                        row["error"] = (
                            response.record.get("failure") or f"Traversal stopped with {stop}"
                        )

                    row["reference"] = {
                        "request": case.request, "steps": reference_steps(steps),
                        "outcome": case.end.descriptions() if case.end else [],
                        "guidance": list(context),
                        "end": freeze_end(case.end) if case.end else None, "reject": case.reject,
                    }
                    row["assessment"] = assess(
                        response.record, row["reference"]["steps"], case.expected,
                        case.graded_path(actual), case.end, sorted(allowed),
                    )

                if min_route_score is not None:  # colint: ignore[API-006] - zero differs from None
                    row["grade"] = grade_run(
                        case.expected,
                        case.graded_path(actual),
                        row.get("record"),
                        threshold=min_route_score,
                        expected_end=case.end,
                        allowed_widgets=allowed,
                    )

                results.append(row)

    if route_judge:
        review_routes(results, route_judge)

    return results


def sweep(results: Sequence[Result], configs: Sequence[RankingConfig]) -> list[SweepResult]:
    """Recombine cached scores without calling providers or running an app.

    Results are grouped by their label (the model), each group is scored on its own cached
    traces, and rows are listed per group, best tuning score first. Labelled rows carry a
    ``label`` and a ``model`` display name. Unlabelled results give the plain rows.
    """
    groups: dict[str, list[Result]] = {}

    for result in results:
        groups.setdefault(json.dumps(result.get("label"), sort_keys=True), []).append(result)

    output: list[SweepResult] = []

    for group in groups.values():
        label = group[0].get("label")
        rows = _sweep_group(group, configs)

        if label:
            for row in rows:
                row["model"] = label_name(label)
                row["label"] = label

        output.extend(rows)

    return output


def _replayed_choice(entry: CachedStep, config: RankingConfig) -> Sequence[str]:
    """Rank one step's cached candidates again with ``config`` and return the winning path."""
    candidates = [candidate for candidate in entry["candidates"] if "norm" in candidate]
    values = [
        {
            key: value
            for key, value in candidate["norm"].items()
            if isinstance(value, float | int)
        }
        for candidate in candidates
    ]
    active = [
        factor for factor in config.categories
        if values and all(factor in row for row in values)
    ]
    missing = set(config.categories).difference(active, {"meaning"})

    if values and missing:
        raise ValueError(f"Rebuild the candidate cache with {sorted(missing)}")

    templates = [
        (True, candidate["template_group"]) if "template_group" in candidate
        else (False, i)
        for i, candidate in enumerate(candidates)
    ]
    scores, _ = fuse(values, active, config, templates=templates)
    judged = len({candidate.get("judge_rank") for candidate in candidates} - {None})
    paths = [(config.gap_score, "gap", ["GAP"])]

    for candidate, score in zip(candidates, scores, strict=True):
        score += sum(candidate["adjust"].values())
        rank = candidate.get("judge_rank")

        if rank is not None and judged > 1:
            score += config.weights.judge * (judged - 1 - rank) / (judged - 1)

        paths.append((score, candidate["unit"], candidate["path"]))

    _, _, choice = min(paths, key=lambda row: (-row[0], row[1]))

    return choice


def _sweep_group(results: Sequence[Result], configs: Sequence[RankingConfig]) -> list[SweepResult]:
    cases = {result["case"]: result for result in results}
    output: list[SweepResult] = []

    for config in configs:
        totals = {"tune": [0, 0], "holdout": [0, 0]}

        for result in cases.values():
            totals_for_case = totals["holdout" if result["holdout"] else "tune"]

            for entry in result["cache"]:
                choice = _replayed_choice(entry, config)
                totals_for_case[0] += int(bool(choice) and choice[0] == entry["expected"])
                totals_for_case[1] += 1

        output.append(
            {
                "weights": config.report_weights(),
                "tune": totals["tune"][0] / totals["tune"][1] if totals["tune"][1] else None,
                "holdout": totals["holdout"][0] / totals["holdout"][1]
                if totals["holdout"][1]
                else None,
            }
        )

    return sorted(output, key=lambda row: -(row["tune"] or 0.0))


def _available_factors(group: Sequence[Result], base: RankingConfig) -> set[str]:
    """Name the factors that the group's cached candidates can be reweighted by."""
    available: set[str] = set()

    for row in group:
        for entry in row["cache"]:
            candidates = [c for c in entry["candidates"] if "norm" in c]

            if candidates:
                available.update(
                    f for f in base.categories if all(f in c["norm"] for c in candidates)
                )

            if len({c.get("judge_rank") for c in candidates} - {None}) > 1:
                available.add("judge")

    return available


def factor_effects(
    results: Sequence[Result],
    base: RankingConfig,
    factors: Sequence[str] | None = None,
    step: float = 0.25,
) -> list[FactorPoint]:
    """Change one raw weight at a time. Deltas are percentage points vs the base config.

    The same cached candidates and judge decisions are used throughout. Guidance and
    repeat rows share one cache per case, exactly as in sweep().
    """
    chosen = tuple(factors) if factors is not None else (*base.categories, "judge")
    weight_grid(base, chosen[:1], step)  # validate the interval without building a grid
    weights = asdict(base.weights)

    if len(set(chosen)) != len(chosen) or set(chosen) - {*base.categories, "judge"}:
        raise ValueError(f"Invalid weight factors: {chosen}")

    groups: dict[str, list[Result]] = {}

    for result in results:
        groups.setdefault(json.dumps(result.get("label"), sort_keys=True), []).append(result)

    points: list[FactorPoint] = []
    units = round(1 / step)

    for group in groups.values():
        model = label_name(group[0].get("label"))
        baseline = _sweep_group(group, [base])[0]
        available = _available_factors(group, base)

        for factor in chosen:
            original = float(weights[factor])
            values = sorted({i / units for i in range(units + 1)} | {original})

            for value in values if factor in available else [original]:
                config = base.with_weights(**{factor: value})
                score = _sweep_group(group, [config])[0] if factor in available else None
                tune, holdout = baseline["tune"], baseline["holdout"]
                t = score["tune"] if score else None
                h = score["holdout"] if score else None
                points.append(
                    FactorPoint(
                        model=model,
                        factor=factor,
                        weight=value,
                        baseline=original,
                        available=factor in available,
                        tune_delta=None if t is None or tune is None else 100 * (t - tune),
                        holdout_delta=None if h is None or holdout is None else 100 * (h - holdout),
                    )
                )

    return points


@traced("clew.evaluation.ranker_weight_effects")
def ranker_weight_effects(
    cases: Sequence[Case],
    library: Mapping[str, Scenario],
    index: SearchIndex,
    base: RankingConfig | None = None,
    *,
    step: float = 0.05,
    tracking: TrackingConfig | None = None,
    jobs: int = 1,
) -> list[RankerWeightPoint]:
    """Replan fixed intents as each factor's share runs from zero to one.

    Other active weights keep their relative proportions. The planner uses no itemizer or judge
    and no steps are executed. The report counts all gaps left in each plan, even if the expected
    curated route matches with gaps inserted. Waits are predicted from the tracker's fact names.
    Queries are embedded once in the caller. With jobs > 1, independent settings are scored
    in worker processes. Call from an importable main module with a guarded entry point.
    """
    if type(jobs) is not int or jobs < 1:
        raise ValueError("jobs must be a positive integer")

    if not cases or len({case.name for case in cases}) != len(cases):
        raise ValueError("ranker sweep needs at least one case and distinct case names")

    base = (base or RankingConfig()).with_weights(judge=0)

    if tracking:
        base = replace(base, async_facts=tracking.async_facts)

    async_facts = frozenset(base.async_facts)
    weight_grid(base, base.categories[:1], step)  # validate the sampling interval
    units = round(1 / step)
    intents = tuple(dict.fromkeys(intent for case in cases for intent in case.intents))
    terms = {intent: i for i, intent in enumerate(intents)}
    vectors = None

    if "meaning" in base.categories and base.use_meaning and intents:
        with span("clew.index.embed_queries", clew_query_count=len(intents)):
            vectors = index.embed_queries(intents)

    if vectors is None:
        base = replace(base, use_meaning=False).with_weights(meaning=0)

    active = tuple(f for f in base.categories if f != "meaning" or base.use_meaning)
    original = {factor: float(getattr(base.weights, factor)) for factor in active}

    if not (total := sum(original.values())):
        raise ValueError("ranker sweep needs at least one nonzero active base weight")

    queries = (
        {case.name: vectors[[terms[intent] for intent in case.intents]] for case in cases}
        if vectors is not None else {}
    )

    settings: list[_Setting] = []

    for factor in active:
        baseline = original[factor] / total
        others = {name: value for name, value in original.items() if name != factor}
        other_total = sum(others.values())
        shares = {i / units for i in range(units + 1)} if others else set()

        for share in sorted(shares | {baseline}):
            weights = {
                name: (1 - share) * (value / other_total if other_total else 1 / len(others))
                for name, value in others.items()
            }
            config = base if share == baseline else base.with_weights(**weights, **{factor: share})
            settings.append((factor, share, share == baseline, config))

    workers = min(jobs, len(settings))
    annotate(clew_jobs=workers, clew_settings=len(settings), clew_cases=len(cases))
    batch = _RankerBatch(cases, library, index, queries, async_facts)

    if workers == 1:
        return list(map(batch.score, settings))

    # The live embedding session cannot be pickled. Workers only need the vectors.
    batch.index = copy(index)
    batch.index.embedder = None
    batch.library = dict(library)
    batch.cases = tuple(cases)
    batch.carrier = trace_carrier()
    # Send the index once per chunk and preserve the serial order across workers.
    chunksize = max(1, len(settings) // (2 * workers))

    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
        return list(pool.map(batch.score, settings, chunksize=chunksize))


def write_json(path: Path, value: object) -> None:
    """Write ``value`` as indented JSON, creating parent folders."""
    with span("clew.write.json", clew_path=path.as_posix()):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
