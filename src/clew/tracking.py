"""Plan tracking, pauses and pins (PLAN.md C3).

A ``PlanTracker`` runs a C4 ``Plan`` against a ``Driver``, one turn at a time. The plan is
tracked by **facts**, not a step counter: every ``tick`` observes the live UI first and then
decides what to do with the next pending step. All progress lives in a ``TrackerState``, a
plain object with ``to_dict`` / ``from_dict``, so a host can keep it across requests and
pauses (C6) and build a fresh tracker whenever it needs one.

For changes made outside the walkthrough, ``reconcile`` checks every pending step against
one observation. It never executes a step, infers a missing action from a later result,
or restores the view. A prior unverified result cannot satisfy a dependent step.

Each tick, for the next pending step (after any number of free skips):

==============  ==================================================================================
skip            its *results in* already hold (the user did it), see "Already done" below
run             requirements met, the step's own widget changes fit: execute it as written
adapt           requirements met, but running it as written would disrupt the user's screen or
                touch a pin: execute an *adapted* step instead (see below)
ask             the change count is over ``TrackingConfig.ask_threshold``, or only changing a
                pinned widget would do: return a ``Question``; never force
wait            it requires an async fact (``TrackingConfig.async_facts``, e.g. ``finished``)
                that isn't true yet. When a later observation shows it true: ``resume_offered``
re-satisfy      a requirement is missing: insert curated fill steps
                (``clew.ranking.curated_fill``, the planner's fill search), else ``needs_gap_fill``
==============  ==================================================================================

At most one step is executed per tick (skips, inserted fills and gap checks are free).

**Adapted step.** Same id, action, look, targets and facts; only its widget changes differ:

- *only what's missing*: ``show`` / ``expand`` for the step's own shown widgets and for its
  action and explanation target widgets that aren't open and expanded on the user's current screen;
- *the user's layout is kept*: the step's own ``hide`` / ``collapse`` changes are dropped, and
  scenario context widgets are never restored (no snap-back to the scenario's layout);
- *placement hints*: never a tracker decision. The counted ``changes`` carry no ``next_to``;
  the executed step's ``placements`` list the hint for every widget it shows (the step's own,
  else one the library uses for that widget, same scenario first), even for a widget that is
  already open. The host decides whether, and where, to place it.

A step runs **as written** when its own changes leave its targets open, touch no pin, and
either the screen hasn't drifted since the tracker last acted or the changes only show/expand.
When the screen changes outside the plan, an authored ``hide`` or
``collapse`` would undo the user's layout, so the step is adapted instead.

**Pins are hard constraints.** Scope ``layout``: no show / hide / collapse / expand of the pinned
widget. A placement hint alone never blocks a step. Scope ``all`` additionally: no acting inside
it and no results that change content tied to it (``clew.ranking.pin_violations``). A step
blocked by a pin, even after adapting, becomes an ``unpin`` question; a "yes" never overrides the
pin, the host removes it (or the user does the step) and the next tick re-checks. Curated fills
that would touch a pin are never used; gap requests carry the pins as constraints.

**Already done.** A pending step is marked verified when (a) it has *results in* and they all hold,
(b) it has none, but the next step with declared results already satisfies them (the user
is past it), or (c) it has none and the widgets it shows and targets are already open and expanded.
When results already hold but a displayed widget is missing, the driver restores that part of
the view without repeating the action.

Fact checks are slot-aware (``clew.ranking.fact_satisfied``): bind slots with ``bindings`` for
exact checks; an unbound ``<version>`` matches any value.
"""

from __future__ import annotations

import enum
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import asdict, dataclass, field, fields, replace
from typing import NotRequired, TypedDict, cast

from clew import _receipts
from clew.binding import bind_fact, bind_step, bind_text, slots_of
from clew.handoff import outside
from clew.model import (
    WILDCARD,
    Fact,
    ObservedState,
    Pin,
    PinScope,
    Placement,
    Scenario,
    Screen,
    Step,
    Target,
    WidgetChange,
    WidgetChangeKind,
)
from clew.phrases import PhraseMatch, selected_ids
from clew.planning import Plan, PlannedStep, Rejection, StepKind, StepRole, banned_keys
from clew.plugins import (
    Driver,
    DriverError,
    GapFillResult,
    NoRoom,
    ResultProvider,
    SlotFillRequest,
    SlotFillResult,
)
from clew.ranking import (
    Library,
    curated_fill,
    fact_satisfied,
    is_slot,
    missing_facts,
    observed_facts,
    pin_violations,
)
from clew.step_layouts import LayoutNotes, LayoutNotesData
from clew.telemetry import annotate, state_change, traced

__all__ = [
    "EventKind",
    "GapHook",
    "GapRequest",
    "PlanStatus",
    "PlanTracker",
    "Question",
    "QuestionKind",
    "StepProgress",
    "TrackedStep",
    "TrackerEvent",
    "TrackerState",
    "TrackingConfig",
    "TrackingConfigData",
    "failed_attempt",
]

_STATE_VERSION = 2

"""``(request) -> handled``. Seam for C5: try to fill the gap now and return True; the tracker
then observes and verifies the facts. Return False (or pass no hook) to surface the gap as a
``needs_gap_fill`` event instead. A result with ``defer_until`` postpones a fact gap."""


# --------------------------------------------------------------------------- config


class _TrackingOptions(TypedDict, total=False):
    ask_threshold: int
    async_facts: tuple[str, ...]
    max_fill_depth: int
    pin_content_facts: tuple[str, ...]


class TrackingConfigData(TypedDict):
    """``TrackingConfig`` in its JSON form."""
    ask_threshold: int
    async_facts: list[str]
    max_fill_depth: int
    pin_content_facts: list[str]


@dataclass(frozen=True)
class TrackingConfig:
    """Knobs of plan tracking.

    Separate from ``RankingConfig``: these act at runtime on the user's live screen, not on
    candidate ranking. Unknown keys in ``from_mapping`` are errors.
    """

    ask_threshold: int = 3
    """Most widget changes the tracker makes on its own for one step. More: ask first."""
    async_facts: tuple[str, ...] = ("finished",)
    """Fact names that become true by themselves later (jobs). Missing ones mean *wait*."""
    max_fill_depth: int = 2
    """How many curated steps may be chained to re-satisfy one requirement."""
    pin_content_facts: tuple[str, ...] = ("selected",)
    """As ``RankingConfig.pin_content_facts``: results that change a scope-``all`` pin's content."""

    def __post_init__(self) -> None:
        """Store the fact lists as tuples and check the limits."""
        object.__setattr__(self, "async_facts", tuple(self.async_facts))
        object.__setattr__(self, "pin_content_facts", tuple(self.pin_content_facts))

        if self.ask_threshold < 0:
            raise ValueError("ask_threshold must be at least 0")

    @classmethod
    def from_mapping(cls, data: Mapping[str, object]) -> TrackingConfig:
        """Build a config from a mapping. Unknown keys are errors."""
        if unknown := set(data) - {f.name for f in fields(cls)}:
            raise ValueError(f"unknown tracking config key(s): {sorted(unknown)}")

        return cls(**cast(_TrackingOptions, dict(data)))

    def to_dict(self) -> TrackingConfigData:
        """Return the config as JSON-compatible data."""
        data = asdict(self)
        data["async_facts"] = list(self.async_facts)
        data["pin_content_facts"] = list(self.pin_content_facts)

        return cast(TrackingConfigData, data)


# --------------------------------------------------------------------------- outcome types


class StepProgress(enum.StrEnum):
    """How far one step of a tracked plan has got."""
    PENDING = "pending"
    RAN = "ran"
    ADAPTED = "adapted"
    VERIFIED = "verified"
    """The tracker found the step's work already complete in the observed state."""
    SKIPPED = "skipped"
    FILLED = "filled"
    """A gap step the host's gap filler completed."""


class PlanStatus(enum.StrEnum):
    """The state of a tracked plan."""
    ACTIVE = "active"
    """Ready: the next ``tick`` acts."""
    WAITING = "waiting"
    """The next step needs an async fact or a deferred gap's prerequisites."""
    OFFERED = "offered"
    """An awaited result arrived; a resume offer is open (``answer``)."""
    ASKING = "asking"
    """A question is open (``answer``): resume despite a big change, or unpin."""
    NEEDS_GAP = "needs_gap"
    """Facts must be made true by the host's gap filler; the next tick re-checks them."""
    PAUSED = "paused"
    """Paused by the host or by a "no" answer. ``resume`` continues."""
    ERROR = "error"
    """The driver failed or a step's results didn't appear; the next tick re-evaluates."""
    DONE = "done"


class EventKind(enum.StrEnum):
    """What a ``TrackerEvent`` reports."""
    RAN = "ran"
    SKIPPED = "skipped"
    ADAPTED = "adapted"
    RESATISFY = "resatisfy"
    """Curated fill steps were inserted to supply a missing (often broken) requirement."""
    ASKED = "asked"
    WAITING = "waiting"
    RESUME_OFFERED = "resume_offered"
    NEEDS_GAP_FILL = "needs_gap_fill"
    GAP_FILLED = "gap_filled"
    GAP_DEFERRED = "gap_deferred"
    PAUSED = "paused"
    DONE = "done"
    ERROR = "error"


class QuestionKind(enum.StrEnum):
    """What an open question asks the user."""
    RESUME = "resume"
    """The next step needs more widget changes than ``ask_threshold``. Yes approves them."""
    UNPIN = "unpin"
    """The next step needs a pinned widget changed. Yes: the host has unpinned it, re-check."""
    RESUME_OFFER = "resume_offer"
    """An awaited result arrived. Yes resumes (adapted to the current screen)."""
    NO_ROOM = "no_room"
    """The host found no spot without moving panels the user placed. Yes lets it move them
    temporarily for this step (their preferred spots are kept)."""
    CONFIRM_REPEAT = "confirm_repeat"
    CONFIRM_RETRY = "confirm_retry"
    GAP_UNVERIFIED = "gap_unverified"
    """Raised by ``clew.session`` (C5): a gap fill wasn't verified. Yes continues past the step.
    ``PlanTracker.answer`` doesn't handle it: answer through the ``Session``."""


@dataclass(frozen=True)
class Question:
    """A question for the host to put to the user. Answer with ``PlanTracker.answer``."""

    kind: QuestionKind
    step: int
    """0-based index of the step it is about (``state.steps``)."""
    key: int
    """That step's stable ``TrackedStep.key``."""
    text: str
    pins: tuple[Pin, ...] = ()
    changes: tuple[WidgetChange, ...] = ()
    question_id: str | None = None
    confirm_label: str | None = None
    bindings: tuple[tuple[str, str], ...] = ()
    confirm_tip: str | None = None

    def __str__(self) -> str:
        """Return the question text."""
        return self.text


@dataclass(frozen=True)
class GapRequest:
    """Facts the host's gap filler (C5) must make true, for ``intent``, under ``pins``.

    ``slots`` names missing values for a slot gap. An intent-only gap has neither
    facts nor slots. ``broken`` holds facts undone since they were last observed.
    """

    step: int
    facts: frozenset[Fact]
    intent: str
    pins: frozenset[Pin] = frozenset()
    broken: frozenset[Fact] = frozenset()
    slots: frozenset[str] = frozenset()
    detail: str = ""
    choice: str | None = None
    """A concrete record is required before these reviewed templates are runnable."""

    def __str__(self) -> str:
        """Describe what the gap filler or the user must do."""
        what = ", ".join(sorted(map(str, self.facts))) or f"intent {self.intent!r}"

        if self.slots:
            return "choose values for " + ", ".join(sorted(self.slots))

        return f"make true {what}" + (f" (pins: {_pins_text(self.pins)})" if self.pins else "")


# Stays here because it needs GapRequest at import.
GapHook = Callable[[GapRequest], bool | GapFillResult]  # colint: ignore[STY-004]


@dataclass(frozen=True)
class TrackerEvent:
    """One thing that happened in a tick. ``str()`` is a readable one-liner for hosts and logs.

    ``executed`` is the step handed to the driver (the adapted one, if adapted); ``changes``
    the widget changes it makes; ``dropped`` the original changes an adaptation left out.
    """

    kind: EventKind
    message: str
    step: int | None = None
    ref: str | None = None
    executed: Step | None = None
    changes: tuple[WidgetChange, ...] = ()
    dropped: tuple[WidgetChange, ...] = ()
    facts: frozenset[Fact] = frozenset()
    question: Question | None = None
    gap: GapRequest | None = None
    reason: str | None = None
    outputs: Mapping[str, str] = field(default_factory=dict, hash=False)

    def __str__(self) -> str:
        """Format as ``kind: message``."""
        return f"{self.kind.value}: {self.message}"


# --------------------------------------------------------------------------- state


@dataclass(frozen=True)
class TrackedStep:
    """A plan step plus its progress. ``key`` is stable when fill steps are inserted."""

    planned: PlannedStep
    progress: StepProgress = StepProgress.PENDING
    key: int = 0
    fill_for: int | None = None
    """For an inserted curated fill: the ``key`` of the step it supplies."""

    @property
    def done(self) -> bool:
        """Whether the step is no longer pending."""
        return self.progress is not StepProgress.PENDING


class _Attempt(TypedDict):
    """A protected or uncertain dispatch. Keep it even when a jump resets progress."""

    id: str
    inputs: dict[str, str]
    issue: dict[str, object] | None
    manual: NotRequired[bool]  # noqa: DC06 - optional key in saved attempts
    awaiting_transition: NotRequired[bool]  # noqa: DC06 - optional key in saved attempts


@dataclass
class TrackerState:
    """Everything a tracker needs to continue a plan. Serializable with ``to_dict``."""

    intents: tuple[str, ...]
    steps: list[TrackedStep]
    bindings: dict[str, str] = field(default_factory=dict)
    status: PlanStatus = PlanStatus.ACTIVE
    question: Question | None = None
    waiting_for: frozenset[Fact] = frozenset()
    """Async facts awaited (from a step's pending results or a step's requirements)."""
    screen: Screen | None = None
    """The screen when the tracker last acted (None before the first tick): drift detection."""
    seen: frozenset[Fact] = frozenset()
    """Every fact observed true so far: a missing one of these was *broken*."""
    approved: int | None = None
    """Key of a step the user approved despite a big change (a "yes" to a resume question)."""
    next_key: int = 0
    rejections: tuple[Rejection, ...] = ()
    """Steps the user rejected for this request: never inserted as repair steps either."""
    deferred: dict[int, frozenset[Fact]] = field(default_factory=dict)
    """Readiness facts for deferred gaps, keyed by stable tracked-step key."""
    deferred_slots: frozenset[str] = frozenset()
    require_user_input: bool = False
    layout: LayoutNotes = field(default_factory=LayoutNotes)
    """Which panels the plan and the user changed, for saving and applying step layouts."""

    attempts: dict[int, _Attempt] = field(default_factory=dict)
    issue: dict[str, object] | None = None
    revision: int = 0

    @property
    def question_id(self) -> str | None:
        """Identify the one question whose answer could authorize another write."""
        return self.question.question_id if self.question else None

    @property
    def confirm_label(self) -> str | None:
        """The open question's confirm label, or None."""
        return self.question.confirm_label if self.question else None

    def carry_attempts(self, previous: TrackerState, kept: Mapping[int, int]) -> None:
        """Preserve attempted actions when a revision renumbers retained steps.

        The progress map covers completed steps only. Pair pending attempts by occurrence
        within their authored step so that a revision cannot silently replay a failed write.
        """
        available = [step for step in self.steps if step.key not in kept.values()]

        for old in previous.steps:
            key = kept.get(old.key)

            if key is None:
                match = next(
                    (s for s in available if s.planned.ref == old.planned.ref), None
                )

                if match is None:
                    continue

                available.remove(match)
                key = match.key

            if old.key in previous.attempts:
                self.attempts[key] = previous.attempts[old.key]
                state_change(f"plan.attempt.{key}", None, "retained")

    def __setattr__(self, name: str, value: object) -> None:
        """Set an attribute and record changes of status, question or issue."""
        if name == "issue":
            old_issue = self.__dict__.get("issue")
            state_change(
                "plan.issue", old_issue and old_issue["code"],
                value.get("code") if isinstance(value, dict) else None,
            )

        # Every change of status or open question is a state change worth recording.
        if name in ("status", "question") and "status" in self.__dict__:
            old = self.__dict__.get(name)

            if name == "question":
                before = cast(Question | None, old)
                after = cast(Question | None, value)
                state_change(
                    "plan.question", before.kind if before else None, after.kind if after else None
                )
            else:
                state_change("plan.status", old, value)

        super().__setattr__(name, value)

    @classmethod
    def from_plan(cls, plan: Plan, bindings: Mapping[str, object] | None = None) -> TrackerState:
        """Start tracking a new plan with the given slot values."""
        steps = [TrackedStep(p, key=i) for i, p in enumerate(plan.steps)]
        bound = dict(plan.typed_values)
        bound.update({k: str(v) for k, v in (bindings or {}).items()})
        bound.update(plan.bindings)

        return cls(
            tuple(plan.intents),
            steps,
            bound,
            next_key=len(steps),
            rejections=plan.rejections,
            deferred_slots=plan.deferred_slots,
        )

    @property
    def current(self) -> int | None:
        """Index of the next pending step, or None when every step is done."""
        return next((i for i, s in enumerate(self.steps) if not s.done), None)

    @property
    def path(self) -> list[str]:
        """The reference of each step, in order."""
        return [s.planned.ref for s in self.steps]

    @property
    def last_done(self) -> int | None:
        """Key of the last finished step before the current one."""
        return next(
            (
                s.key for s in reversed(self.steps[: self.current])
                if s.progress not in (StepProgress.PENDING, StepProgress.SKIPPED)
            ),
            None,
        )

    def __str__(self) -> str:
        """Format the plan's status and steps for reading."""
        done = sum(s.done for s in self.steps)
        head = f"Plan: {done}/{len(self.steps)} steps done, {self.status.value}"

        if self.waiting_for:
            head += ", waiting for " + ", ".join(sorted(map(str, self.waiting_for)))

        if self.question is not None:
            head += f": {self.question}"

        current = self.current
        lines = [head]

        for i, s in enumerate(self.steps):
            mark = ">" if i == current else " "
            lines.append(f" {mark}{i + 1:>2}. {s.progress.value:<8} {s.planned.ref}")

        return "\n".join(lines)

    # ------------------------------------------------------------------ (de)serialization

    def to_dict(self) -> _TrackerData:
        """JSON-serializable; ``from_dict(to_dict())`` round-trips."""
        return {
            "version": _STATE_VERSION,
            "revision": self.revision,
            "attempts": {str(k): a for k, a in self.attempts.items()},
            "issue": self.issue,
            "intents": list(self.intents),
            "steps": [_tracked_to(s) for s in self.steps],
            "bindings": dict(self.bindings),
            "status": self.status.value,
            "question": _question_to(self.question),
            "waiting_for": _facts_to(self.waiting_for),
            "screen": _screen_to(self.screen),
            "seen": _facts_to(self.seen),
            "approved": self.approved,
            "next_key": self.next_key,
            "rejections": [{"ref": r.ref, "intents": list(r.intents)} for r in self.rejections],
            "deferred": {str(key): _facts_to(facts) for key, facts in self.deferred.items()},
            "deferred_slots": sorted(self.deferred_slots),
            "require_user_input": self.require_user_input,
            "layout": self.layout.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: _TrackerData) -> TrackerState:  # noqa: DC04 - host restore path (see module docstring)
        """Restore state from its saved dict. Raises ``ValueError`` for another version."""
        if data.get("version") != _STATE_VERSION:
            raise ValueError(f"unsupported tracker state version {data.get('version')!r}")

        screen = data["screen"]

        return cls(
            revision=data.get("revision", 0),
            attempts={int(k): a for k, a in data.get("attempts", {}).items()},
            issue=data.get("issue"),
            intents=tuple(data["intents"]),
            steps=[_tracked_from(s) for s in data["steps"]],
            bindings=dict(data["bindings"]),
            deferred_slots=frozenset(data.get("deferred_slots", ())),
            require_user_input=data.get("require_user_input", False),
            layout=LayoutNotes.from_dict(data["layout"]) if "layout" in data else LayoutNotes(),
            status=PlanStatus(data["status"]),
            question=_question_from(data["question"]),
            waiting_for=_facts_from(data["waiting_for"]),
            screen=None
            if screen is None
            else Screen(frozenset(screen["visible"]), frozenset(screen["collapsed"])),
            seen=_facts_from(data["seen"]),
            approved=data["approved"],
            next_key=data["next_key"],
            deferred={
                int(key): _facts_from(facts) for key, facts in data.get("deferred", {}).items()
            },
            rejections=tuple(
                Rejection(r["ref"], tuple(r["intents"])) for r in data.get("rejections", [])
            ),
        )


# --------------------------------------------------------------------------- tracker


@dataclass(frozen=True)
class _Decision:
    step: Step
    adapted: bool
    changes: tuple[WidgetChange, ...]
    dropped: tuple[WidgetChange, ...] = ()
    blocking: tuple[Pin, ...] = ()
    reasons: tuple[str, ...] = ()


class _ProgressFacts:
    """Index one observation or the growing set of unverified prerequisites.

    Concrete facts match by equality. Only a required pattern or a known slot
    can match a different fact. Restrict those comparisons to the same predicate.
    """

    def __init__(self) -> None:
        self._exact: set[Fact] = set()
        self._groups: dict[tuple[str, tuple[str, ...]], list[Fact]] = {}
        self._arguments: dict[tuple[str, int, str, str | None], list[Fact]] = {}
        self._templates: set[str] = set()

    def update(self, facts: Iterable[Fact]) -> None:
        for fact in facts:
            if fact in self._exact:
                continue

            self._exact.add(fact)
            keys = tuple(key for key, _ in fact.args)
            self._groups.setdefault((fact.name, keys), []).append(fact)

            for position, (key, value) in enumerate(fact.args):
                slot = is_slot(value)

                if slot:
                    self._templates.add(fact.name)

                index = (fact.name, position, key, None if slot else value)
                self._arguments.setdefault(index, []).append(fact)

    def matches(self, required: Fact) -> bool:
        if required in self._exact:
            return True

        if required.name not in self._templates and not any(
            value == WILDCARD or is_slot(value) for _, value in required.args
        ):
            return False

        # For ready(shot=sh0030, version=*), check only this shot and unbound shots.
        keys = tuple(key for key, _ in required.args)
        candidates = self._groups.get((required.name, keys), [])
        slots: list[Fact] = []

        for position, (key, value) in enumerate(required.args):
            if value == WILDCARD or is_slot(value):
                continue

            same = self._arguments.get((required.name, position, key, value), [])
            unbound = self._arguments.get((required.name, position, key, None), [])

            if len(same) + len(unbound) < len(candidates) + len(slots):
                candidates, slots = same, unbound

        return any(
            fact_satisfied(required, fact) for group in (candidates, slots) for fact in group
        )

    def selections(self, observed: ObservedState) -> dict[str, set[str]]:
        """Use the stable host selection in preference to names in selected facts."""
        selected: dict[str, set[str]] = {}

        for fact in self._exact:
            if fact.name != "selected":
                continue

            for kind, value in fact.args:
                selected.setdefault(kind, set()).add(value)

        for kind, value in observed.selection.items():
            selected[kind] = {value}

        return selected


class PlanTracker:
    """Runs plans turn by turn against ``driver``. Holds no plan state: pass a ``TrackerState``.

    ``library`` (the scenarios the plan was made from) enables curated re-satisfy fills,
    ``next_to`` hints from other steps, and content pins tied to widgets; without it, missing
    requirements always become gap requests. ``gap_hook``: see ``GapHook``.
    """

    def __init__(
        self,
        driver: Driver,
        config: TrackingConfig | None = None,
        library: Mapping[str, Scenario] | Library | None = None,
        gap_hook: GapHook | None = None,
        *,
        stepwise: bool = False,
        resolve_slots: Callable[[SlotFillRequest], SlotFillResult] | None = None,
    ) -> None:
        """Keep the driver and settings. The class docstring explains the arguments."""
        self.driver = driver
        self.config = config if config is not None else TrackingConfig()

        # Kept explicit: empty is not None
        if library is not None and not isinstance(library, Library):  # colint: ignore[API-006]
            library = Library(library)

        self.lib = library
        self.gap_hook = gap_hook
        self.stepwise = stepwise
        self.resolve_slots = resolve_slots
        # Set by ``Session``, which owns the views and the choice of a record.
        self._on_progress: Callable[[TrackedStep], None] | None = None
        self._reserve: Callable[[TrackerState, int, Step, dict[str, str]], bool] | None = None
        self._receipt: Callable[[TrackerState, int, Step, dict[str, str]], None] | None = None
        self._choice_hook: Callable[
            [GapRequest, ObservedState], Plan | GapFillResult | None
        ] | None = None
        self._hints: dict[tuple[str | None, str], str] = {}

        if library is not None:  # colint: ignore[API-006] - empty is not None
            self._collect_hints(library)

    def _collect_hints(self, library: Library) -> None:
        """Remember where the scenarios place each widget they show."""
        for (scenario, _), step in sorted(library.steps.items()):
            for change in step.changes:
                if change.kind is WidgetChangeKind.SHOW and change.next_to:
                    self._hints.setdefault((scenario, change.widget), change.next_to)
                    self._hints.setdefault((None, change.widget), change.next_to)

    # ------------------------------------------------------------------ public

    def start(self, plan: Plan, bindings: Mapping[str, object] | None = None) -> TrackerState:
        """A fresh state for ``plan``. Starting alone neither observes nor executes."""
        if plan.requires_review:
            raise ValueError("Review the approximate match through Session.approve() first.")

        return TrackerState.from_plan(plan, bindings)

    @traced("clew.tracker.reconcile")
    def reconcile(
        self, state: TrackerState, observed: ObservedState | None = None,
    ) -> list[TrackerEvent]:
        """Verify work visible in one host observation without running the next action.

        Independent results can arrive in any order. Leave decisions and native
        waits to their own handlers, including the offer to resume a paused plan.
        """
        paused_wait = state.status is PlanStatus.PAUSED and bool(state.waiting_for)

        if state.question or (
            state.status not in (PlanStatus.ACTIVE, PlanStatus.WAITING) and not paused_wait
        ):
            return []

        events: list[TrackerEvent] = []

        if not observed:
            observed = self._observe(state, events)

        if not observed:
            return events

        facts = observed_facts(observed)
        before = state.waiting_for

        if not paused_wait:
            self._verify_observed_steps(state, observed, facts, events)

        self._check_wait(state, facts, events)

        if events or before != state.waiting_for:
            state.seen |= facts

        if state.status is PlanStatus.ACTIVE and state.current is None:
            self._finish(state, events)

        return events

    def _verify_observed_steps(
        self, state: TrackerState, observed: ObservedState, facts: frozenset[Fact],
        events: list[TrackerEvent],
    ) -> None:
        """Carry unverified results forward only along declared dependencies."""
        waiting = state.current if state.status is PlanStatus.WAITING else None
        visible = _ProgressFacts()
        visible.update(facts)
        selections = visible.selections(observed)
        unverified = _ProgressFacts()

        for i, tracked in enumerate(state.steps):
            if tracked.done:
                continue

            planned = tracked.planned

            if planned.pending:
                # Resolving the delegated choice can replace the entire remaining route.
                break

            if planned.step is None:
                unverified.update(bind_fact(f, state.bindings) for f in planned.facts)

                continue

            slots = slots_of(planned.step)
            bindings = {key: state.bindings[key] for key in slots if key in state.bindings}
            step = _bind(planned.step, bindings) if bindings else planned.step

            if (
                i == waiting or tracked.key in state.deferred or tracked.key in state.attempts
                or len(bindings) != len(slots)
                or any(unverified.matches(req) for req in step.requires)
                or not self._observed_completion(planned, step, observed, visible, selections)
            ):
                # A stale result cannot stand in for a required earlier occurrence.
                unverified.update(step.results_in)

                continue

            self._mark(state, i, StepProgress.VERIFIED)
            events.append(_event(
                EventKind.SKIPPED, state, i, f"{_at(state, i)} verified by host observation",
                facts=step.results_in,
            ))

    @staticmethod
    def _observed_completion(
        planned: PlannedStep, step: Step, observed: ObservedState,
        facts: _ProgressFacts, selections: Mapping[str, set[str]],
    ) -> bool:
        """Require direct evidence for this bound occurrence in its intended context."""
        if planned.kind is StepKind.GAP or planned.answer is not None:
            return False

        # Durable steps need an occurrence receipt for effects and generated outputs.
        if not step.repeatable or step.output_slots:
            return False

        if any(
            selections.get(kind, set()) != ({value} if value is not None else set())
            for kind, value in planned.guard.items()
        ):
            return False

        if not all(facts.matches(req) for req in step.requires):
            return False

        if step.results_in:
            return all(facts.matches(result) for result in step.results_in)

        return bool(step.changes) and not step.user_input and not _effective(
            step.changes, _screen(observed)
        )

    @traced("clew.tracker.tick")
    def tick(self, state: TrackerState) -> list[TrackerEvent]:
        """One turn: observe, then skip what's done and decide one action for the next step."""
        return self._tick(state)

    def _tick(self, state: TrackerState, permitted: int | None = None) -> list[TrackerEvent]:
        if state.status is PlanStatus.DONE:
            return []

        events: list[TrackerEvent] = []
        observed = self._observe(state, events)

        if observed is None:
            return events

        facts = observed_facts(observed)

        if state.screen is None:
            state.screen = _screen(observed)

        if state.layout.screen is None:
            state.layout.look(observed, None)

        state.seen = state.seen | facts

        self._check_wait(state, facts, events)

        if state.status in (PlanStatus.DONE, PlanStatus.PAUSED, PlanStatus.OFFERED) or (
            state.status is PlanStatus.WAITING and not self._deferred_current(state)
        ):
            return events

        self._advance(state, observed, events, permitted)

        if self.stepwise and state.status is PlanStatus.ACTIVE and state.current is None:
            self._finish(state, events)

        return events

    def _check_wait(
        self, state: TrackerState, facts: frozenset[Fact], events: list[TrackerEvent]
    ) -> None:
        """Process arrivals from the same observation used to check step progress."""
        if state.waiting_for:
            arrived = frozenset(f for f in state.waiting_for if not missing_facts([f], facts))
            state_change("wait.remaining", len(state.waiting_for), len(state.waiting_for - arrived))
            state.waiting_for -= arrived

            if arrived and (
                state.status is PlanStatus.PAUSED
                or (state.status is PlanStatus.WAITING and not self._deferred_current(state))
            ):
                self._arrived(state, arrived, facts, events)

    @traced("clew.tracker.run")
    def run(self, state: TrackerState, max_ticks: int = 100) -> list[TrackerEvent]:
        """Tick until the plan is done or needs the host (asking, waiting, gap, error...)."""
        events: list[TrackerEvent] = []

        for _ in range(max_ticks):
            new = self.tick(state)
            events += new

            if (
                self.stepwise or state.status is not PlanStatus.ACTIVE or not new
                or any(event.kind is EventKind.WAITING for event in new)
            ):
                break

        return events

    @traced("clew.tracker.answer")
    def answer(
        self, state: TrackerState, yes: bool, *, question_id: str | None = None
    ) -> list[TrackerEvent]:
        """Answer the open question or resume offer.

        No pauses the plan; yes continues (a resume question's yes approves that step's changes;
        pins are never overridden).
        """
        question = _open_question(state)

        if question.question_id != question_id:
            raise ValueError("Answer the current question using its question_id.")

        if question_id is not None and (  # colint: ignore[API-006] - "" is not None
            state.current != question.step
            or state.steps[question.step].key != question.key
            or question.bindings != tuple(sorted(state.bindings.items()))
        ):
            raise ValueError("The step changed. Refresh the question before answering.")

        state.question = None

        if not yes:
            return self.pause(state, f"declined: {question.text}")

        if question.kind in (QuestionKind.RESUME, QuestionKind.NO_ROOM):
            state.approved = question.key

        state.status = PlanStatus.ACTIVE

        if question_id is not None:  # colint: ignore[API-006] - "" is not None
            return self._tick(state, permitted=question.key)

        return self.tick(state)

    @traced("clew.tracker.recheck")
    def recheck(self, state: TrackerState) -> list[TrackerEvent]:
        """Read evidence for the current attempt without dispatching this or the next step."""
        i = state.current

        if i is None:
            return []

        events: list[TrackerEvent] = []
        observed = self._observe(state, events)

        if observed is None:
            return events

        tracked = state.steps[i]
        attempt = state.attempts.get(tracked.key)

        if attempt and tracked.planned.step:
            if self._reuse(state, i, tracked.planned.step, attempt, observed, events):
                if state.current is None:
                    self._finish(state, events)
            elif attempt.get("manual"):
                return events
            elif state.status is PlanStatus.ERROR or (
                state.question_id and state.question
                and state.question.bindings != tuple(sorted(state.bindings.items()))
            ):
                self._confirm(state, i, tracked.planned.step, attempt, events)
        elif state.issue and state.issue["code"] == "observation_failed":
            state.issue = None
            state.status = PlanStatus.ACTIVE

        return events

    @traced("clew.tracker.pause")
    def pause(self, state: TrackerState, reason: str = "") -> list[TrackerEvent]:
        """Pause the plan. Awaited results still produce a resume offer when they arrive."""
        if state.status is PlanStatus.DONE:
            return []

        state.status, state.question = PlanStatus.PAUSED, None
        where = state.current
        text = "plan paused" + (f" at {_at(state, where)}" if where is not None else "")

        return [TrackerEvent(EventKind.PAUSED, text + (f" ({reason})" if reason else ""), where)]

    @traced("clew.tracker.resume")
    def resume(self, state: TrackerState) -> list[TrackerEvent]:
        """Continue a paused plan: re-observe, skip done steps, re-satisfy, adapt (ask if big)."""
        if state.status is PlanStatus.DONE:
            return []

        state.status, state.question = PlanStatus.ACTIVE, None

        return self.tick(state)

    @traced("clew.tracker.gap_done")
    def gap_done(self, state: TrackerState) -> list[TrackerEvent]:
        """Record that the host's gap filler finished.

        Fact gaps are verified by observing; an intent-only gap step (no facts to check) is marked
        filled.
        """
        if state.status is not PlanStatus.NEEDS_GAP:
            raise ValueError("no gap is open")

        i = state.current
        events: list[TrackerEvent] = []

        if i is not None:
            planned = state.steps[i].planned

            if planned.kind is StepKind.GAP and not planned.facts:
                self._mark(state, i, StepProgress.FILLED)
                events.append(
                    _event(EventKind.GAP_FILLED, state, i, f"{_at(state, i)} filled by the host")
                )

        state.status = PlanStatus.ACTIVE

        if self.stepwise and events:
            if state.current is None:
                self._finish(state, events)

            return events

        return events + self.tick(state)

    @traced("clew.tracker.skip_unverified")
    def skip_unverified(self, state: TrackerState) -> list[TrackerEvent]:
        """Skip the blocked step after the host accepted the unverified-gap question."""
        question = _unverified_gap_question(state)

        i = question.step

        if i != state.current or state.steps[i].key != question.key:
            raise ValueError("the unverified gap is no longer current")

        if state.steps[i].planned.pending:
            raise ValueError("Select a record before continuing.")

        self._mark(state, i, StepProgress.SKIPPED)
        state.status, state.question = PlanStatus.ACTIVE, None
        events = [_event(EventKind.SKIPPED, state, i, "skipped at the user's request")]

        if self.stepwise and state.current is None:
            self._finish(state, events)

        return events

    @traced("clew.tracker.jump")
    def jump(self, state: TrackerState, index: int) -> list[TrackerEvent]:
        """Continue at step ``index`` (0-based) from whatever the screen shows now.

        Steps before it that are still pending are skipped. Steps from it on are pending again,
        so going back re-runs them (a step whose results are already true is skipped as usual).
        The tracker then re-observes the screen and does only what ``index`` needs: curated fill
        steps, then a gap request, a question, or adapting in place. It never asks the user to
        return to the screen the earlier steps would have left. Works from any status.
        """
        if not 0 <= index < len(state.steps):
            raise IndexError(f"plan has {len(state.steps)} steps; cannot continue at {index}")

        if index and any(s.planned.pending for s in state.steps[:index]):
            raise ValueError("Resolve the selected record before jumping past it.")

        if (self.stepwise or state.require_user_input) and any(
            not s.done and s.planned.step and s.planned.step.user_input
            for s in state.steps[:index]
        ):
            raise ValueError("Complete the required user action before continuing further.")

        for earlier in state.steps[:index]:
            if earlier.key in state.attempts and state.attempts[earlier.key]["issue"]:
                raise ValueError("Resolve the uncertain action before jumping past it.")

            if earlier.planned.step and earlier.planned.step.output_slots - state.bindings.keys():
                raise ValueError("Resolve the generated output before jumping past it.")

        annotate(clew_jump_step=index)
        events: list[TrackerEvent] = []

        for i, tracked in enumerate(list(state.steps)):
            if i < index and not tracked.done:
                self._mark(state, i, StepProgress.SKIPPED)
                text = f"{_at(state, i)} skipped: continuing at step {index + 1}"
                events.append(_event(EventKind.SKIPPED, state, i, text))
            elif i >= index and tracked.done:
                self._mark(state, i, StepProgress.PENDING)

        state.layout.rerun(tracked.key for tracked in state.steps[index:])
        state.waiting_for, state.approved = frozenset(), None

        for key in list(state.deferred):
            self._clear_deferral(state, key)

        state.status, state.question = PlanStatus.ACTIVE, None

        return events + self.tick(state)

    def look(
        self, state: TrackerState, observed: ObservedState, *, automated: bool = False
    ) -> None:
        """Note which panels changed since the last look, by the user unless ``automated``."""
        state.layout.automated |= automated
        state.layout.look(observed, state.last_done)
        # A gap filler or unrelated host work may still be changing panels.
        state.layout.automated = state.status is PlanStatus.NEEDS_GAP or (
            state.layout.automated and state.status in (PlanStatus.PAUSED, PlanStatus.OFFERED)
        )

    # ------------------------------------------------------------------ turn logic

    def _deferred_current(self, state: TrackerState) -> bool:
        i = state.current

        return i is not None and state.steps[i].key in state.deferred

    def _clear_deferral(self, state: TrackerState, key: int) -> None:
        if state.deferred.pop(key, None) is not None:
            state_change(f"plan.step[{key}].gap", "deferred", "cleared")

    def _arrived(
        self,
        state: TrackerState,
        arrived: frozenset[Fact],
        facts: frozenset[Fact],
        events: list[TrackerEvent],
    ) -> None:
        i = state.current

        if i is None:
            if not state.waiting_for:
                self._finish(state, events)

            return

        if missing := self._async_missing(state, i, facts):
            state.waiting_for |= missing

            return  # still blocked on another result

        what = ", ".join(sorted(map(str, arrived)))
        question = Question(
            QuestionKind.RESUME_OFFER,
            i,
            state.steps[i].key,
            f"{what} is true now. Resume at {_at(state, i)}?",
        )
        state.status, state.question = PlanStatus.OFFERED, question
        events.append(
            _event(EventKind.RESUME_OFFERED, state, i, question.text, facts=arrived, q=question)
        )

    def _advance(
        self, state: TrackerState, observed: ObservedState, events: list[TrackerEvent],
        permitted: int | None = None,
    ) -> None:
        asked = state.question if state.status is PlanStatus.ASKING else None
        state.status, state.question = PlanStatus.ACTIVE, None
        state.issue = None

        for _ in range(4 * len(state.steps) + 8):
            i = state.current

            if i is None:
                self._finish(state, events)

                return

            tracked = state.steps[i]
            template = tracked.planned.step
            attempt = state.attempts.get(tracked.key)

            if attempt and template:
                if self._reuse(state, i, template, attempt, observed, events):
                    if self.stepwise:
                        return

                    continue

                if attempt.get("manual"):
                    events.append(_event(EventKind.WAITING, state, i, "Waiting for your action."))

                    return

                if permitted != tracked.key:
                    self._confirm(state, i, template, attempt, events, asked)

                    return

            pending = self._pending_slots(state, i)

            if pending and state.steps[i].planned.step is not None:
                # Restore any known prerequisite before querying its dependent data.
                missing = missing_facts(self._known_requires(state, i), observed_facts(observed))
                waiting = frozenset(f for f in missing if f.name in self.config.async_facts)

                if self._wait_for_facts(state, i, waiting, events):
                    return

                if missing:
                    after = self._requirements(state, i, missing, observed, events)

                    if after is None or self.stepwise:
                        return

                    observed = after

                    continue

            retrying_gap = state.steps[i].key in state.deferred

            if retrying_gap:
                next_step = self._deferred_step(state, i, observed, events)

                if next_step is None:
                    return

                if next_step != i:
                    i, pending = next_step, frozenset()

            if pending and not self._resolve_slots(state, i, pending, observed, events):
                return

            planned = state.steps[i].planned

            if planned.kind is StepKind.GAP or planned.step is None:
                after = self._gap_step(state, i, observed, events, retrying=retrying_gap)

                if after is None or self.stepwise:
                    return

                observed = after

                continue

            if changed := sorted(
                k
                for k, v in planned.guard.items()
                if selected_ids(observed, k) != ({v} if v is not None else set())
            ):
                notice = "Selection changed (" + ", ".join(changed) + "). Restore it or replan."
                events.extend(self.pause(state, notice))

                return

            if planned.pending:
                after = self._choice(state, observed, events)

                if after is None:
                    return

                observed = after

                continue

            step = _bind(planned.step, state.bindings)

            if step.wait_for_result:
                if self._wait_for_results(state, i, observed_facts(observed), events):
                    return

                self._mark(state, i, StepProgress.VERIFIED)
                events.append(_event(
                    EventKind.SKIPPED, state, i, "external results observed", facts=step.results_in,
                ))

                if self.stepwise:
                    return

                continue

            if (
                step.repeatable and not step.output_slots and not attempt
                and (reason := self._already_done(
                    state, i, step, observed, infer_from_later=not retrying_gap
                ))
            ):
                if step.results_in:
                    # The selection or write can already be done even if its view is gone.
                    step, preferred = self._prefer(state, i, step, observed)
                    view = replace(
                        step, action=None, action_target=None, action_tip=None, user_input=False,
                        requires=frozenset(), results_in=frozenset(),
                        changes=tuple(
                            c for c in step.changes
                            if c.kind in (WidgetChangeKind.SHOW, WidgetChangeKind.EXPAND)
                        ),
                    )

                    if self._essential(planned, view, _screen(observed)):
                        self._act(state, i, view, observed, asked, events, preferred)

                        return

                self._mark(state, i, StepProgress.VERIFIED)
                events.append(_event(EventKind.SKIPPED, state, i, reason, facts=step.results_in))

                if self.stepwise:
                    return

                continue

            facts = observed_facts(observed)

            if self._wait_for_results(state, i, facts, events):
                return

            if missing := missing_facts(step.requires, facts):
                after = self._requirements(state, i, missing, observed, events)

                if after is None or self.stepwise:
                    return

                observed = after

                continue

            if (self.stepwise or state.require_user_input) and step.user_input:
                if not step.repeatable or step.output_slots:
                    # Associate a manual action with this occurrence, not a previous job.
                    state.attempts[tracked.key] = {
                        "id": uuid.uuid4().hex,
                        "inputs": {k: v for k, v in state.bindings.items()
                                   if k not in step.output_slots},
                        "issue": None, "manual": True,
                        "awaiting_transition": bool(missing_facts(step.results_in, facts)),
                    }
                    state_change(f"plan.attempt.{tracked.key}", None, "awaiting_user")

                text = f"Still waiting for your action: {step.action or step.id}"
                events.append(_event(EventKind.WAITING, state, i, text))

                return

            step, preferred = self._prefer(state, i, step, observed)
            self._act(state, i, step, observed, asked, events, preferred)

            return

        state.status = PlanStatus.ERROR
        events.append(TrackerEvent(EventKind.ERROR, "tracking made no progress; giving up"))

    def _pending_slots(self, state: TrackerState, i: int) -> frozenset[str]:
        unresolved = state.deferred_slots - state.bindings.keys()

        if not unresolved:
            return frozenset()

        planned = state.steps[i].planned
        # Explicit requirement gaps can reference a slot before its curated consumer.
        used = (
            slots_of(planned.step) if planned.step else slots_of(Step("", requires=planned.facts))
        )

        return used & unresolved

    def _resolve_slots(
        self,
        state: TrackerState,
        i: int,
        pending: frozenset[str],
        observed: ObservedState,
        events: list[TrackerEvent],
    ) -> bool:
        planned = state.steps[i].planned
        request = SlotFillRequest(
            pending, dict(state.bindings), planned.intent, planned.step, observed
        )
        result = SlotFillResult()

        if self.resolve_slots is not None:
            try:
                with outside("clew.plugin.resolve_slots", clew_slots=",".join(sorted(pending))):
                    result = self.resolve_slots(request)
            except Exception:
                result = SlotFillResult(detail="The host could not resolve the requested values.")

        values = result.bindings

        if values.keys() - pending or any(
            not isinstance(value, str)
            or not value.strip()
            or value == WILDCARD
            or any(c in value for c in "<>\r\n")
            for value in values.values()
        ):
            result = SlotFillResult(detail="The host returned invalid slot bindings")

        for slot, value in result.bindings.items():
            state.bindings[slot] = value
            state_change(f"plan.binding.{slot}", None, value)

        remaining = pending - result.bindings.keys()

        if not remaining:
            self._clear_deferral(state, state.steps[i].key)
            events.append(
                _event(EventKind.GAP_FILLED, state, i, "Bound " + ", ".join(sorted(pending)))
            )

            return True

        if self._defer_gap(state, i, result.defer_until, observed_facts(observed), events):
            return False

        gap = GapRequest(
            i,
            frozenset(),
            planned.intent,
            observed.pins,
            slots=remaining,
            detail=result.detail,
        )
        self._block_gap(state, i, gap, events, f" ({result.detail})" if result.detail else "")

        return False

    def _choice(
        self, state: TrackerState, observed: ObservedState, events: list[TrackerEvent]
    ) -> ObservedState | None:
        """No template can run until its entire path has been validated with a real ID."""
        match = next(
            (p for s in state.steps if (p := s.planned.pending) and p.choice),
            None,
        )

        if not match or not match.choice or state.current != 0:
            events.extend(self.pause(state, "Invalid selection plan. Replan this request."))

            return None

        if observed.pins and any(
            t.planned.step and self.pin_conflicts(t.planned.step, observed) for t in state.steps
        ):
            events.extend(self.pause(state, "A pin blocks this selection. Unpin it to continue."))

            return None

        facts = frozenset({Fact.of("selected", **{match.choice: WILDCARD})})
        request = GapRequest(0, facts, match.text, observed.pins, choice=match.choice)
        resolved = self._choice_hook(request, observed) if self._choice_hook else None

        if isinstance(resolved, GapFillResult):
            after = self._observe(state, events)

            if after is None or self._defer_gap(
                state, 0, resolved.defer_until, observed_facts(observed) & observed_facts(after),
                events,
            ):
                return None

            resolved = None

        self._clear_deferral(state, state.steps[0].key)

        if resolved is None:
            state.status = PlanStatus.NEEDS_GAP
            events.append(_event(
                EventKind.NEEDS_GAP_FILL, state, 0, f"Choose a {match.choice}.",
                facts=facts, gap=request,
            ))

            return None

        state.steps = [
            replace(tracked, planned=bound)
            for tracked, bound in zip(state.steps, resolved.steps, strict=True)
        ]
        state.bindings.update(resolved.bindings)
        state_change("plan.choice", "unbound", match.choice)
        events.append(_event(
            EventKind.GAP_FILLED, state, 0, f"Verified the requested {match.choice} choice."
        ))

        return self._observe(state, events)

    def _deferred_step(
        self, state: TrackerState, i: int, observed: ObservedState, events: list[TrackerEvent]
    ) -> int | None:
        tracked = state.steps[i]
        planned = tracked.planned
        facts = observed_facts(observed)
        missing = state.deferred[tracked.key] - facts

        if planned.pending:
            # A delegated choice protects the entire route. No later step
            # may supply data before we have verified the chosen record.
            if missing:
                self._wait_for_gap(state, i, missing, events)

                return None

            return i

        step = _bind(planned.step, state.bindings) if planned.step else None
        wanted = (
            step.requires
            if step
            else frozenset(bind_fact(fact, state.bindings) for fact in planned.facts)
        )

        if not missing or (
            not self._pending_slots(state, i)
            and (
                not missing_facts(wanted, facts)
                or (
                    step is not None
                    and step.results_in
                    and not missing_facts(step.results_in, facts)
                )
            )
        ):
            return i

        # Work backwards from the readiness facts, then run the earliest ready producer.
        # Only move work that supplies a declared dependency of the deferred gap.
        needed = set(missing)
        producer = None

        for j in range(len(state.steps) - 1, i, -1):
            later = state.steps[j]
            template = later.planned.step

            if (
                later.done or template is None or template.wait_for_result
                or later.key in state.attempts
                or slots_of(template) - state.bindings.keys()
            ):
                continue

            candidate = _bind(template, state.bindings)

            if not (candidate.results_in & needed):
                continue

            requirements = missing_facts(candidate.requires, facts)

            if requirements:
                needed.update(requirements)
            elif not any(
                selected_ids(observed, kind) != ({value} if value is not None else set())
                for kind, value in later.planned.guard.items()
            ):
                producer = j

        if producer is not None:
            return producer

        self._wait_for_gap(state, i, missing, events)

        return None

    @staticmethod
    def _wait_for_gap(
        state: TrackerState, i: int, missing: frozenset[Fact], events: list[TrackerEvent]
    ) -> None:
        state.status = PlanStatus.WAITING
        text = f"{_at(state, i)} waits to retry its gap until " + ", ".join(
            sorted(map(str, missing))
        )
        events.append(_event(EventKind.WAITING, state, i, text, facts=missing))

    def _reuse(
        self, state: TrackerState, i: int, template: Step, attempt: _Attempt,
        observed: ObservedState, events: list[TrackerEvent],
    ) -> bool:
        """A verified receipt identifies an earlier write. A visible panel never does."""
        if not _same_inputs(template, state, attempt):
            return False

        receipt = (
            _receipts.lookup(self.driver, attempt["id"], template, state.bindings.items())
            if isinstance(self.driver, ResultProvider) else None
        )

        if receipt is not None:
            facts, outputs = receipt
            _accept_outputs(state, outputs)
        else:
            # Preserve ordinary re-observation for an interrupted, repeatable selection.
            # A protected action or generated ID always needs occurrence-specific proof.
            observed_change = attempt.get("manual") and attempt.get("awaiting_transition")

            if (
                (not template.repeatable and not observed_change)
                or template.output_slots or not template.results_in
            ):
                return False

            facts = _bind(template, state.bindings).results_in

            if not facts.issubset(observed_facts(observed)):
                return False

            outputs = {}

        state.issue = state.question = None
        state.status = PlanStatus.ACTIVE
        key = state.steps[i].key

        if template.repeatable and not template.output_slots:
            state.attempts.pop(key)
        else:
            state.attempts[key] = {**attempt, "issue": None, "manual": False}

        state_change(f"plan.attempt.{key}", "recorded", "verified")
        state.seen |= facts
        self._mark(state, i, StepProgress.VERIFIED)
        events.append(TrackerEvent(
            EventKind.SKIPPED, f"{_at(state, i)} reused a verified result", i,
            state.steps[i].planned.ref, facts=facts, reason="result_reused", outputs=outputs,
        ))

        return True

    def _confirm(
        self, state: TrackerState, i: int, template: Step, attempt: _Attempt,
        events: list[TrackerEvent], asked: Question | None = None,
    ) -> None:
        """Only the active question can authorize a second dispatch."""
        key = state.steps[i].key
        tip = None

        if attempt["issue"] is not None:
            kind = QuestionKind.CONFIRM_RETRY
            label = None
            text = (
                f"The app could not confirm the result of step {i + 1}. "
                "Trying again could duplicate its effects. Try again?"
            )
            issue = {**attempt["issue"], "step": i + 1, "yes_effect": "retry_once"}
        else:
            kind = QuestionKind.CONFIRM_REPEAT
            text = f"Step {i + 1} was already completed. Repeating it may duplicate its effects."
            label = None

            if template.repeat_message and _same_inputs(template, state, attempt):
                message = bind_text(template.repeat_message, attempt["inputs"].items())

                if not slots_of(Step("message", action=message)):
                    text, label = message, template.repeat_confirm

                    if template.repeat_confirm_tip:
                        bound_tip = bind_text(
                            template.repeat_confirm_tip, attempt["inputs"].items()
                        )

                        if not slots_of(Step("tip", action=bound_tip)):
                            tip = bound_tip

            issue = {
                "code": "repeat_confirmation_required", "step": i + 1,
                "ref": state.steps[i].planned.ref, "yes_effect": "repeat_once",
            }

        state.issue = {**issue, "next": "ask_user", "guidance": text}
        bindings = tuple(sorted(state.bindings.items()))

        if asked and asked.kind == kind and asked.key == key and asked.bindings == bindings:
            state.status, state.question = PlanStatus.ASKING, asked

            return

        question = Question(
            kind, i, key, text, question_id=uuid.uuid4().hex, confirm_label=label,
            bindings=bindings, confirm_tip=tip,
        )
        self._ask(state, i, question, events)

    def _already_done(
        self,
        state: TrackerState,
        i: int,
        step: Step,
        observed: ObservedState,
        *,
        infer_from_later: bool,
    ) -> str | None:
        facts = observed_facts(observed)

        if step.results_in:
            if not missing_facts(step.results_in, facts):
                return f"{_at(state, i)} is already done: " + ", ".join(
                    sorted(map(str, step.results_in))
                )

            return None

        if infer_from_later and (reason := self._passed(state, i, facts)):
            return reason

        shows = [
            c.widget
            for c in step.changes
            if c.kind in (WidgetChangeKind.SHOW, WidgetChangeKind.EXPAND)
        ]
        targets = [t.widget for t in (step.action_target, step.explanation_target) if t is not None]

        if shows and all(
            _open(w, observed.visible, observed.collapsed) for w in (*shows, *targets)
        ):
            return f"{_at(state, i)} is already done: " + ", ".join(shows) + " already open"

        return None

    def _wait_for_results(
        self, state: TrackerState, i: int, facts: frozenset[Fact], events: list[TrackerEvent]
    ) -> bool:
        return self._wait_for_facts(state, i, self._async_missing(state, i, facts), events)

    def _wait_for_facts(
        self, state: TrackerState, i: int, waiting: frozenset[Fact], events: list[TrackerEvent]
    ) -> bool:
        if not waiting:
            return False

        state.waiting_for = state.waiting_for | waiting
        state.status = PlanStatus.WAITING
        text = f"{_at(state, i)} waits for " + ", ".join(sorted(map(str, waiting)))
        events.append(_event(EventKind.WAITING, state, i, text, facts=waiting))

        return True

    def _async_missing(
        self, state: TrackerState, i: int, facts: frozenset[Fact]
    ) -> frozenset[Fact]:
        step = state.steps[i].planned.step

        if step is not None and step.wait_for_result:
            return missing_facts(_bind(step, state.bindings).results_in, facts)

        return frozenset(
            f for f in missing_facts(self._known_requires(state, i), facts)
            if f.name in self.config.async_facts
        )

    def _known_requires(self, state: TrackerState, i: int) -> frozenset[Fact]:
        planned = state.steps[i].planned
        facts = planned.step.requires if planned.step else planned.facts
        unresolved = dict.fromkeys(self._pending_slots(state, i), "")

        return frozenset(
            bind_fact(fact, state.bindings)
            for fact in facts
            if not unresolved or bind_fact(fact, unresolved) == fact
        )

    def _requirements(
        self,
        state: TrackerState,
        i: int,
        missing: frozenset[Fact],
        observed: ObservedState,
        events: list[TrackerEvent],
    ) -> ObservedState | None:
        """Re-satisfy missing requirements: curated fill steps first, else a gap request."""
        tracked = state.steps[i]
        broken = frozenset(f for f in missing if any(fact_satisfied(f, s) for s in state.seen))
        facts = observed_facts(observed)
        chain = None
        lib = self.lib.under(observed.pins) if self.lib is not None else None

        if lib is not None and not self._fill_failed(state, tracked.key, missing):
            chain = curated_fill(
                lib,
                missing,
                facts,
                _screen(observed),
                observed.pins,
                depth=self.config.max_fill_depth,
                content_facts=self.config.pin_content_facts,
                exclude=banned_keys(state.rejections, tracked.planned.intent),
            )

        if chain:
            if lib is None:
                raise RuntimeError("A fill chain was found without a step library.")

            inserted: list[TrackedStep] = []

            for scenario, step_id in chain:
                template = lib.steps[(scenario, step_id)]
                values = dict(state.bindings)

                for result in template.results_in:
                    for fact in missing:
                        values.update(_unify(result, fact))

                step = _bind(template, values)
                planned = PlannedStep(
                    StepKind.GUIDED,
                    StepRole.FILL,
                    tracked.planned.intent,
                    tracked.planned.intent_indices,
                    scenario=scenario,
                    step=step,
                    facts=step.results_in,
                    pins=observed.pins,
                    unit=f"step:{scenario}/{step_id}",
                )

                # A repair of an earlier write is a revisit, not a fresh occurrence.
                for prior in reversed(state.steps[:i]):
                    if prior.planned.ref == planned.ref and prior.key in state.attempts:
                        state.attempts[state.next_key] = state.attempts[prior.key]
                        state_change(f"plan.attempt.{state.next_key}", None, "repair")

                        break

                planned = replace(planned, occurrence_id=uuid.uuid4().hex)
                inserted.append(TrackedStep(planned, key=state.next_key, fill_for=tracked.key))
                state.next_key += 1

            state.steps[i:i] = inserted
            verb = "re-satisfy" if broken else "supply"
            refs = ", ".join(s.planned.ref for s in inserted)
            what = ", ".join(sorted(map(str, missing)))
            text = f"{verb} {what} for {_at(state, i + len(inserted))} with curated {refs}"
            events.append(_event(EventKind.RESATISFY, state, i, text, facts=missing))

            return observed

        request = GapRequest(i, missing, tracked.planned.intent, frozenset(observed.pins), broken)

        return self._request_gap(state, i, request, observed, events, gap_step=False)

    def _fill_failed(self, state: TrackerState, key: int, missing: frozenset[Fact]) -> bool:
        """A fill already ran for this step and didn't keep these facts true: don't loop."""
        return any(
            s.fill_for == key
            and s.done
            and any(fact_satisfied(m, r) for m in missing for r in s.planned.facts)
            for s in state.steps
        )

    def _passed(self, state: TrackerState, i: int, facts: frozenset[Fact]) -> str | None:
        """The user is past step ``i``: the next later step with *results in* has them all."""
        for later in state.steps[i + 1 :]:
            planned = later.planned

            if later.done or planned.step is None:
                continue

            if (slots_of(planned.step) & state.deferred_slots) - state.bindings.keys():
                return None

            results = _bind(planned.step, state.bindings).results_in

            if not results:
                continue

            if not missing_facts(results, facts):
                return f"{_at(state, i)} is not needed: {planned.ref} is already done"

            return None

        return None

    def _gap_step(
        self,
        state: TrackerState,
        i: int,
        observed: ObservedState,
        events: list[TrackerEvent],
        *,
        retrying: bool,
    ) -> ObservedState | None:
        planned = state.steps[i].planned
        facts = observed_facts(observed)
        wanted = frozenset(bind_fact(fact, state.bindings) for fact in planned.facts)
        reason = None

        if wanted and not missing_facts(wanted, facts):
            reason = f"{_at(state, i)} is already done: " + ", ".join(sorted(map(str, wanted)))
        elif planned.role is StepRole.REQUIREMENT and not retrying:
            reason = self._passed(state, i, facts)  # the step it was for is already done

        if reason:
            self._mark(state, i, StepProgress.VERIFIED)
            events.append(_event(EventKind.SKIPPED, state, i, reason, facts=wanted))

            return observed

        # A planner can emit an explicit prerequisite gap before the dependent step.
        # The host cannot manufacture an asynchronous job result.
        if planned.role is StepRole.REQUIREMENT and self._wait_for_results(state, i, facts, events):
            return None

        request = GapRequest(i, wanted, planned.intent, frozenset(observed.pins))

        return self._request_gap(state, i, request, observed, events, gap_step=True)

    def _request_gap(
        self,
        state: TrackerState,
        i: int,
        request: GapRequest,
        observed: ObservedState,
        events: list[TrackerEvent],
        *,
        gap_step: bool,
    ) -> ObservedState | None:
        note = ""
        result = self.gap_hook(request) if self.gap_hook is not None else False
        handled = result

        if isinstance(result, GapFillResult):
            handled = result.ok or bool(request.facts)

        if handled:
            after = self._observe(state, events)

            if after is None:
                return None

            facts = observed_facts(after)
            still = missing_facts(request.facts, facts)

            if not still:
                if gap_step:
                    self._mark(state, i, StepProgress.FILLED)

                text = f"{request} for {_at(state, i)}: verified"
                events.append(_event(EventKind.GAP_FILLED, state, i, text, facts=request.facts))
                state.seen = state.seen | facts

                return after

            if (
                isinstance(result, GapFillResult)
                and request.facts
                and self._defer_gap(
                    state, i, result.defer_until, facts & observed_facts(observed), events
                )
            ):
                # Continue on the next tick with a fresh observation.
                return None

            note = " (gap filler ran, not verified: " + ", ".join(sorted(map(str, still))) + ")"
            request = replace(request, facts=still)

        self._block_gap(state, i, request, events, note)

        return None

    def _defer_gap(
        self,
        state: TrackerState,
        i: int,
        readiness: frozenset[Fact],
        facts: frozenset[Fact],
        events: list[TrackerEvent],
    ) -> bool:
        if not readiness - facts or any(
            "<" in str(fact) or ">" in str(fact) or any(value == WILDCARD for _, value in fact.args)
            for fact in readiness
        ):
            return False

        key = state.steps[i].key
        state.deferred[key] = readiness
        state_change(f"plan.step[{key}].gap", "requested", "deferred")
        text = f"{_at(state, i)} deferred its gap until " + ", ".join(sorted(map(str, readiness)))
        events.append(_event(EventKind.GAP_DEFERRED, state, i, text, facts=readiness))

        return True

    def _block_gap(
        self,
        state: TrackerState,
        i: int,
        request: GapRequest,
        events: list[TrackerEvent],
        note: str,
    ) -> None:
        self._clear_deferral(state, state.steps[i].key)
        state.status = PlanStatus.NEEDS_GAP
        text = f"{_at(state, i)} needs a gap fill: {request}{note}"
        events.append(
            _event(EventKind.NEEDS_GAP_FILL, state, i, text, facts=request.facts, gap=request)
        )

    def _prefer(
        self, state: TrackerState, i: int, step: Step, observed: ObservedState
    ) -> tuple[Step, frozenset[str]]:
        """``step`` with the user's saved layout, and the widgets that layout decides.

        Each saved layout is used once per run, by its own step or by the first later step that
        runs. Pins and panels the user changed during this run are left alone.
        """
        if self.lib is None or not self.lib.step_layouts:
            return step, frozenset()

        self.look(state, observed)
        pinned = {pin.target.widget for pin in observed.pins}
        held = self.lib.layouts_at([s.planned for s in state.steps], i)
        saved = tuple(
            change for widget, (start, change) in held.items()
            if state.steps[start].key not in state.layout.applied
            and widget not in pinned and not state.layout.by_user(widget)
        )
        names = frozenset(change.widget for change in saved)
        authored = tuple(c for c in step.changes if c.widget not in names)

        return replace(step, changes=(*authored, *saved)), names

    def _look_after_failure(self, state: TrackerState, key: int) -> None:
        """A failed step may have changed some panels. What changes from here on is the user's."""
        try:
            with outside("clew.driver.observe"):
                state.layout.look(self.driver.observe(), key)
        except DriverError as error:
            annotate(clew_layout_error=str(error))

            return

        state.layout.automated = False

    def _make_way(
        self, state: TrackerState, i: int, preferred: frozenset[str], error: NoRoom
    ) -> bool:
        """Whether a saved layout can settle a lack of room, so the user need not be asked."""
        if self.lib is None:
            return False

        steps = [s.planned for s in state.steps]

        if preferred and (error.widgets or state.approved == state.steps[i].key):
            # The user's other panels come first: do this step without the saved layout.
            state.layout.applied.update(s.key for s in state.steps[: i + 1])

            return True

        if error.widgets or state.approved == state.steps[i].key:
            return False

        screen = state.layout.screen
        visible = screen.visible if screen is not None else frozenset()

        if not any(
            c.kind is WidgetChangeKind.SHOW and c.widget in visible | preferred
            for _, c in self.lib.layouts_at(steps, i).values()
        ):
            return False

        state.approved = state.steps[i].key  # a saved panel gives its place to the new one

        return True

    def _act(
        self,
        state: TrackerState,
        i: int,
        step: Step,
        observed: ObservedState,
        asked: Question | None,
        events: list[TrackerEvent],
        preferred: frozenset[str] = frozenset(),
    ) -> None:
        tracked = state.steps[i]
        screen = _screen(observed)
        drift = state.screen is not None and screen != state.screen
        self.look(state, observed)
        decision = self._decide(tracked.planned, step, observed, drift, preferred)
        approved = state.approved == tracked.key

        if decision.blocking:
            pins = _pins_text(decision.blocking)
            text = (
                f"{_at(state, i)} needs pinned {pins} changed "
                f"({'; '.join(decision.reasons)}). Unpin it, or do this step yourself?"
            )
            question = Question(
                QuestionKind.UNPIN, i, tracked.key, text, decision.blocking, decision.changes
            )
            self._ask(state, i, question, events)

            return

        # The user chose the saved changes, so they need no question.
        over = (
            sum(c.widget not in preferred for c in decision.changes) > self.config.ask_threshold
        )
        still_asked = (
            asked is not None and asked.kind is QuestionKind.RESUME and asked.key == tracked.key
        )

        if (over or still_asked) and not approved:
            listed = ", ".join(_change_text(c) for c in decision.changes)
            text = (
                f"Resume at {_at(state, i)}? It needs {len(decision.changes)} widget "
                f"change(s): {listed}."
            )
            question = Question(QuestionKind.RESUME, i, tracked.key, text, (), decision.changes)
            self._ask(state, i, question, events)

            return

        template = tracked.planned.step

        if template is None:
            raise RuntimeError("The step to run has no template.")

        attempt_id = uuid.uuid4().hex
        executed = replace(
            decision.step, attempt_id=attempt_id,
            changes=decision.changes,
            placements=self._placements(
                tracked.planned, decision.step,
                (*(c for c in step.changes if c.widget in preferred), *decision.changes),
            ),
            allow_moves=approved,
        )
        state.layout.automated = True
        inputs = {name: value for name, value in state.bindings.items()
                  if name not in template.output_slots}

        if self._reserve and not self._reserve(state, i, executed, inputs):
            return

        try:
            with outside("clew.driver.execute", clew_step_id=executed.id, clew_step_index=i):
                self.driver.execute(executed)
        except NoRoom as error:
            if self._make_way(state, i, preferred, error):
                events.extend(self.tick(state))

                return

            self._look_after_failure(state, tracked.key)

            if approved:
                state.status = PlanStatus.ERROR
                text = f"{_at(state, i)} failed even with a temporary move: {error}"
                events.append(_event(EventKind.ERROR, state, i, text, executed=executed))

                return

            moved = ", ".join(error.widgets)
            text = f"{_at(state, i)} has no room: {error}" + (
                f" Move {moved} temporarily?" if moved else " Move panels temporarily?"
            )
            self._ask(state, i, Question(QuestionKind.NO_ROOM, i, tracked.key, text), events)

            return
        except DriverError as error:
            self._look_after_failure(state, tracked.key)
            failed_attempt(state, i, executed, inputs, operation="execute")
            text = f"{_at(state, i)} failed: {error}"
            events.append(_event(EventKind.ERROR, state, i, text, executed=executed))

            return

        after = self._observe(state, events)

        if after is None:
            failed_attempt(state, i, executed, inputs, operation="observe")

            return

        after_facts = observed_facts(after)
        receipt = (
            _receipts.lookup(self.driver, attempt_id, template, inputs.items())
            if isinstance(self.driver, ResultProvider) else None
        )
        outputs: dict[str, str] = {}

        if receipt is not None:
            facts, outputs = receipt
            _accept_outputs(state, outputs)
            after_facts |= facts
            step = replace(step, results_in=frozenset(
                bind_fact(fact, state.bindings) for fact in template.results_in
            ))

        state.seen = state.seen | after_facts
        state.screen = _screen(after)
        state.layout.look(after, tracked.key)
        state.layout.automated = False
        not_reached = missing_facts(step.results_in, after_facts)
        later = frozenset(f for f in not_reached if f.name in self.config.async_facts)
        hard = not_reached - later

        if hard or (template.output_slots and receipt is None):
            failed_attempt(state, i, executed, inputs, missing=hard)
            text = f"{_at(state, i)} ran but did not reach " + ", ".join(
                sorted(map(str, hard)) or sorted(template.output_slots)
            )
            events.append(
                _event(EventKind.ERROR, state, i, text, executed=executed, facts=hard)
            )

            return

        if not template.repeatable or template.output_slots:
            state.attempts[tracked.key] = {"id": attempt_id, "inputs": inputs, "issue": None}
            state_change(f"plan.attempt.{tracked.key}", None, "confirmed")
        elif state.attempts.pop(tracked.key, None):
            state_change(f"plan.attempt.{tracked.key}", "uncertain", "resolved")

        state.waiting_for = state.waiting_for | later
        state.approved = None
        state.layout.applied.update(s.key for s in state.steps[: i + 1])
        progress = StepProgress.ADAPTED if decision.adapted else StepProgress.RAN
        self._mark(state, i, progress)

        if self._receipt:
            self._receipt(state, i, executed, outputs)

        if decision.adapted:
            text = f"{_at(state, i)} adapted to your screen: " + (
                ", ".join(_change_text(c) for c in decision.changes) or "no widget changes"
            )

            if decision.dropped:
                text += "; left out " + ", ".join(_change_text(c) for c in decision.dropped)
        else:
            text = f"{_at(state, i)}" + (
                ": " + ", ".join(_change_text(c) for c in decision.changes)
                if decision.changes
                else ""
            )

        if later:
            text += "; waiting for " + ", ".join(sorted(map(str, later)))

        kind = EventKind.ADAPTED if decision.adapted else EventKind.RAN
        events.append(
            _event(
                kind,
                state,
                i,
                text,
                executed=executed,
                changes=decision.changes,
                dropped=decision.dropped,
                facts=step.results_in,
                outputs=outputs,
            )
        )

    def _decide(
        self, planned: PlannedStep, step: Step, observed: ObservedState, drift: bool,
        preferred: frozenset[str] = frozenset(),
    ) -> _Decision:
        pins = tuple(sorted(observed.pins, key=lambda p: (str(p.target), p.scope)))
        screen = _screen(observed)
        step = _without_declined(step, observed)
        content_widgets = self.lib.content_widgets if self.lib is not None else {}
        content = [
            (pin, reason)
            for pin in pins
            if pin.scope is PinScope.ALL
            for reason in pin_violations(
                step, (), [pin], content_widgets, self.config.pin_content_facts
            )
        ]

        if content:
            return _blocked(step, (), content)

        own = _effective(step.changes, screen)
        after = screen.apply(step.changes)
        targets_open = all(
            _open(t.widget, after.visible, after.collapsed)
            for t in (step.action_target, step.explanation_target)
            if t is not None
        )
        closing = tuple(
            c for c in own if c.kind in (WidgetChangeKind.HIDE, WidgetChangeKind.COLLAPSE)
        )
        disruptive = any(c.widget not in preferred for c in closing)

        if (
            targets_open
            and not _layout_blocks(own, pins)
            and not (drift and disruptive)
        ):
            return _Decision(step, False, _plain(own))

        changes = (
            *self._essential(planned, step, screen),
            *_plain(c for c in closing if c.widget in preferred),
        )

        if blocks := _layout_blocks(changes, pins):
            return _blocked(step, changes, blocks)

        if changes == _plain(own):
            return _Decision(step, False, changes)

        kept = {(c.kind, c.widget) for c in changes}
        dropped = tuple(c for c in own if (c.kind, c.widget) not in kept)

        return _Decision(replace(step, changes=changes), True, changes, dropped)

    def _essential(
        self, planned: PlannedStep, step: Step, screen: Screen
    ) -> tuple[WidgetChange, ...]:
        """Only what's missing: show/expand the step's own widgets and its targets."""
        visible, collapsed = set(screen.visible), set(screen.collapsed)
        wanted = [
            c.widget
            for c in step.changes
            if c.kind in (WidgetChangeKind.SHOW, WidgetChangeKind.EXPAND)
        ]
        wanted += [t.widget for t in (step.action_target, step.explanation_target) if t is not None]
        needed = [w for w in dict.fromkeys(wanted) if not _open(w, visible, collapsed)]
        changes: list[WidgetChange] = []

        def place(widget: str, depth: int = 0) -> None:
            if widget in visible:
                changes.append(WidgetChange(WidgetChangeKind.EXPAND, widget))
                collapsed.discard(widget)

                return

            anchor = self._hint(widget, step, planned.scenario)

            if (
                anchor is not None and anchor in needed and depth < len(needed)
                and not _open(anchor, visible, collapsed)
            ):
                place(anchor, depth + 1)  # an anchor shown by this same step goes first

            changes.append(WidgetChange(WidgetChangeKind.SHOW, widget))
            visible.add(widget)

        for widget in needed:
            if not _open(widget, visible, collapsed):
                place(widget)

        return tuple(changes)

    def _preview(
        self, planned: PlannedStep, bindings: Mapping[str, str], observed: ObservedState,
        preferred: Collection[WidgetChange] = (),
    ) -> Step:
        """Prepare the visible parts of a step without applying its action or results."""
        if planned.step is None:
            return Step("gap", action=planned.intent)

        step = _bind(planned.step, bindings)
        pinned = {pin.target.widget for pin in observed.pins}
        saved = tuple(c for c in preferred if c.widget not in pinned)
        names = {c.widget for c in saved}
        step = replace(
            step, changes=(*(c for c in step.changes if c.widget not in names), *saved)
        )
        pins = tuple(sorted(observed.pins, key=lambda p: (str(p.target), p.scope)))
        changes = self._essential(planned, step, _screen(observed))

        if blocks := _layout_blocks(changes, pins):
            raise ValueError("Cannot show this view: " + ", ".join(reason for _, reason in blocks))

        return replace(
            step, changes=changes, placements=self._placements(planned, step, changes),
            requires=frozenset(), results_in=frozenset(), allow_moves=False,
        )

    def _preview_selection(
        self, planned: PlannedStep, bindings: Mapping[str, str], observed: ObservedState
    ) -> Step | None:
        """Prepare a completed selection so its result can be displayed in the current view."""
        if planned.step is None:
            return None

        step = _bind(planned.step, bindings)

        if (
            step.action_target is None or step.user_input or not step.results_in
            or not step.repeatable or step.output_slots
            or any(fact.name != "selected" for fact in step.results_in)
        ):
            return None

        facts = observed_facts(observed)

        if not missing_facts(step.results_in, facts) or missing_facts(step.requires, facts):
            return None

        if any(
            selected_ids(observed, kind) != ({value} if value is not None else set())
            for kind, value in planned.guard.items()
        ):
            return None

        selection = replace(step, changes=(), placements=(), allow_moves=False)

        return selection if not self.pin_conflicts(selection, observed) else None

    def pin_conflicts(self, step: Step, observed: ObservedState) -> list[str]:
        """Why ``step`` would now break a pin on the live UI (empty: it is fine to apply).

        For a host that applies a step later than it decided to (an animation), so a pin set
        in between is honoured.
        """
        pins = tuple(sorted(observed.pins, key=lambda p: (str(p.target), p.scope)))
        content_widgets = self.lib.content_widgets if self.lib is not None else {}
        reasons = [
            reason
            for pin in pins
            if pin.scope is PinScope.ALL
            for reason in pin_violations(
                step, (), [pin], content_widgets, self.config.pin_content_facts
            )
        ]
        reasons += [reason for _, reason in _layout_blocks(step.changes, pins)]

        return list(dict.fromkeys(reasons))

    def _placements(
        self, planned: PlannedStep, step: Step, changes: Iterable[WidgetChange]
    ) -> tuple[Placement, ...]:
        """Hints for every widget the step or its counted changes show (open or not)."""
        shown = [c for c in (*step.changes, *changes) if c.kind is WidgetChangeKind.SHOW]
        stated = {c.widget: c.next_to for c in shown if c.next_to}
        out = []

        for widget in dict.fromkeys(c.widget for c in shown):
            if anchor := stated.get(widget) or self._hint(widget, step, planned.scenario):
                out.append(Placement(widget, anchor))

        return tuple(out)

    def _hint(self, widget: str, step: Step, scenario: str | None) -> str | None:
        for change in step.changes:
            if change.widget == widget and change.next_to:
                return change.next_to

        return self._hints.get((scenario, widget)) or self._hints.get((None, widget))

    # ------------------------------------------------------------------ helpers

    def _ask(
        self, state: TrackerState, i: int, question: Question, events: list[TrackerEvent]
    ) -> None:
        state.status, state.question = PlanStatus.ASKING, question
        events.append(_event(EventKind.ASKED, state, i, question.text, q=question))

    def _finish(self, state: TrackerState, events: list[TrackerEvent]) -> None:
        if state.waiting_for:
            if state.status is not PlanStatus.WAITING:
                state.status = PlanStatus.WAITING
                text = "all steps done; waiting for " + ", ".join(
                    sorted(map(str, state.waiting_for))
                )
                events.append(TrackerEvent(EventKind.WAITING, text, facts=state.waiting_for))

            return

        state.status = PlanStatus.DONE
        counts: dict[str, int] = {}

        for s in state.steps:
            counts[s.progress.value] = counts.get(s.progress.value, 0) + 1

        detail = ", ".join(f"{n} {kind}" for kind, n in counts.items())
        events.append(TrackerEvent(EventKind.DONE, f"plan done ({detail})"))

    def _mark(self, state: TrackerState, i: int, progress: StepProgress) -> None:
        if progress is not StepProgress.PENDING:
            self._clear_deferral(state, state.steps[i].key)

        state_change(f"plan.step[{state.steps[i].key}].progress", state.steps[i].progress, progress)
        state.steps[i] = replace(state.steps[i], progress=progress)

        # A jump can skip an entire range without ever displaying those views.
        if self._on_progress and progress is not StepProgress.SKIPPED:
            self._on_progress(state.steps[i])

    def _observe(self, state: TrackerState, events: list[TrackerEvent]) -> ObservedState | None:
        try:
            with outside("clew.driver.observe"):
                observed = self.driver.observe()
                annotate(
                    clew_ui_visible=len(observed.visible),
                    clew_ui_collapsed=len(observed.collapsed),
                    clew_ui_pins=len(observed.pins),
                )

                return observed
        except DriverError as error:
            state.status = PlanStatus.ERROR
            current = state.current
            attempt = state.attempts.get(state.steps[current].key) if current is not None else None

            if attempt and attempt["issue"]:
                state.issue = attempt["issue"]
            else:
                state.issue = {
                    "code": "observation_failed", "dispatch": "not_attempted",
                    "next": "observe", "guidance": "Reconnect and read the screen again.",
                }

                if current is not None:
                    state.issue.update(step=current + 1, ref=state.steps[current].planned.ref)

            events.append(TrackerEvent(EventKind.ERROR, f"observe failed: {error}"))

            return None


# --------------------------------------------------------------------------- serialization


class _FactData(TypedDict):
    name: str
    args: list[list[str]]


class _ChangeData(TypedDict):
    kind: str
    widget: str
    next_to: str | None


class _PinData(TypedDict):
    target: list[str | None] | None
    scope: str


class _StepData(TypedDict):
    repeatable: NotRequired[bool]
    repeat_message: NotRequired[str | None]
    repeat_confirm: NotRequired[str | None]
    repeat_confirm_tip: NotRequired[str | None]
    output_slots: NotRequired[list[str]]
    phrases: NotRequired[list[str]]
    user_input: bool
    wait_for_result: NotRequired[bool]
    id: str
    requires: list[_FactData]
    results_in: list[_FactData]
    action: str | None
    look: str | None
    action_target: list[str | None] | None
    explanation_target: list[str | None] | None
    action_tip: str | None
    explanation_tip: str | None
    changes: list[_ChangeData]
    slots: list[str]


class _PendingPhrase(TypedDict):
    ref: str
    text: str
    phrase: str
    values: dict[str, str]
    choice: str | None


class _TrackedData(TypedDict):
    occurrence_id: NotRequired[str]
    pending: NotRequired[_PendingPhrase | None]
    guard: NotRequired[dict[str, str | None]]
    answer: NotRequired[str | None]
    progress: str
    key: int
    fill_for: int | None
    kind: str
    role: str
    intent: str
    intent_indices: list[int]
    scenario: str | None
    step: _StepData | None
    facts: list[_FactData]
    pins: list[_PinData]
    unit: str | None
    scores: dict[str, float]


class _QuestionData(TypedDict):
    question_id: NotRequired[str | None]
    confirm_label: NotRequired[str | None]
    confirm_tip: NotRequired[str | None]
    bindings: NotRequired[dict[str, str]]
    kind: str
    step: int
    key: int
    text: str
    pins: list[_PinData]
    changes: list[_ChangeData]


class _RejectionData(TypedDict):
    ref: str
    intents: list[str]


class _ScreenData(TypedDict):
    visible: list[str]
    collapsed: list[str]


class _TrackerData(TypedDict):
    revision: NotRequired[int]  # noqa: DC06 - optional in earlier saved states
    attempts: NotRequired[dict[str, _Attempt]]
    issue: NotRequired[dict[str, object] | None]
    version: int
    intents: list[str]
    steps: list[_TrackedData]
    bindings: dict[str, str]
    status: str
    question: _QuestionData | None
    waiting_for: list[_FactData]
    screen: _ScreenData | None
    seen: list[_FactData]
    approved: int | None
    next_key: int
    rejections: NotRequired[list[_RejectionData]]
    deferred: NotRequired[dict[str, list[_FactData]]]
    deferred_slots: NotRequired[list[str]]
    require_user_input: NotRequired[bool]
    layout: NotRequired[LayoutNotesData]


# --------------------------------------------------------------------------- functions


def _open_question(state: TrackerState) -> Question:
    """Return the question or resume offer that is waiting for an answer."""
    question = state.question

    if question is None or state.status not in (PlanStatus.ASKING, PlanStatus.OFFERED):
        raise ValueError("no open question to answer")

    return question


def _unverified_gap_question(state: TrackerState) -> Question:
    """Return the open unverified-gap question."""
    question = state.question

    if question is None or question.kind is not QuestionKind.GAP_UNVERIFIED:
        raise ValueError("no unverified gap to skip")

    return question


def failed_attempt(
    state: TrackerState, i: int, executed: Step, inputs: dict[str, str],
    *, operation: str | None = None, missing: frozenset[Fact] = frozenset(),
) -> None:
    """Remember a dispatch even if the driver could not report its outcome."""
    tracked = state.steps[i]
    issue: dict[str, object] = {
        "code": "outcome_unknown" if operation else "result_unverified",
        "dispatch": "attempted", "next": "recheck",
        "guidance": "Check the result before retrying. This action may have taken effect.",
        "ref": tracked.planned.ref, "step": i + 1,
    }

    if operation:
        issue["failed_operation"] = operation
    else:
        issue["missing_facts"] = sorted(map(str, missing))

        if tracked.planned.step and tracked.planned.step.output_slots:
            issue["missing_outputs"] = sorted(tracked.planned.step.output_slots)

    if executed.action or executed.action_target:
        if executed.attempt_id is None:
            raise RuntimeError("An executed action has no attempt ID.")

        state.attempts[tracked.key] = {"id": executed.attempt_id, "inputs": inputs, "issue": issue}
        state_change(f"plan.attempt.{tracked.key}", None, "uncertain")
    else:
        # A look-only operation can be retried without permission to repeat an action.
        issue.update(next="observe", guidance="Check the view before continuing.")

    state.status, state.issue = PlanStatus.ERROR, issue


def _same_inputs(step: Step, state: TrackerState, attempt: _Attempt) -> bool:
    """A changed action or an unresolved input cannot authorize reuse."""
    return all(
        k in attempt["inputs"] and state.bindings.get(k) == attempt["inputs"][k]
        for k in slots_of(step) - step.output_slots
    )


def _accept_outputs(state: TrackerState, outputs: Mapping[str, str]) -> None:
    """Only declared, host-verified outputs may become downstream bindings."""
    for name, value in outputs.items():
        previous = state.bindings.get(name)
        state.bindings[name] = value
        state_change(f"plan.output.{name}", previous, value)


def _screen(state: ObservedState) -> Screen:
    return Screen(frozenset(state.visible), frozenset(state.collapsed))


def _open(widget: str, visible: Iterable[str], collapsed: Iterable[str]) -> bool:
    return widget in visible and widget not in collapsed


def _effective(changes: Iterable[WidgetChange], screen: Screen) -> tuple[WidgetChange, ...]:
    """The changes that actually alter ``screen`` (applied in order)."""
    out = []

    for change in changes:
        after = screen.apply([change])

        if after != screen:
            out.append(change)

        screen = after

    return tuple(out)


def _without_declined(step: Step, observed: ObservedState) -> Step:
    """Drop optional hide / collapse changes of widgets the user keeps open (never targets)."""
    if not observed.kept_open:
        return step

    targets = {t.widget for t in (step.action_target, step.explanation_target) if t is not None}
    kept = tuple(
        c
        for c in step.changes
        if not (
            c.kind in (WidgetChangeKind.HIDE, WidgetChangeKind.COLLAPSE)
            and c.widget in observed.kept_open
            and c.widget not in targets
        )
    )

    return step if kept == step.changes else replace(step, changes=kept)


def _plain(changes: Iterable[WidgetChange]) -> tuple[WidgetChange, ...]:
    """The changes without their placement hints (hints are host information, not changes)."""
    return tuple(WidgetChange(c.kind, c.widget) for c in changes)


def _layout_blocks(changes: Iterable[WidgetChange], pins: Iterable[Pin]) -> list[tuple[Pin, str]]:
    """Layout violations (any pin scope): changing a pinned widget."""
    out = []

    for pin in pins:
        widget = pin.target.widget

        for change in changes:
            if change.widget == widget:
                out.append((pin, f"{change.kind.value} {widget}"))

    return out


def _blocked(
    step: Step, changes: tuple[WidgetChange, ...], blocks: list[tuple[Pin, str]]
) -> _Decision:
    pins = tuple(dict.fromkeys(pin for pin, _ in blocks))
    reasons = tuple(dict.fromkeys(reason for _, reason in blocks))

    return _Decision(step, False, changes, blocking=pins, reasons=reasons)


def _bind(step: Step, values: Mapping[str, str]) -> Step:
    """Bind the slots that have values; leave the others as placeholders."""
    if step.output_slots:
        # A new dispatch must never be told that a previous job ID is its own output.
        values = {k: v for k, v in values.items() if k not in step.output_slots}

    used = slots_of(step)

    if not used or not (used & values.keys()):
        return step

    return bind_step(step, {**{s: f"<{s}>" for s in used}, **values})


def _unify(pattern: Fact, concrete: Fact) -> dict[str, str]:
    """Slot values that make ``pattern`` (a template's result) equal to ``concrete``."""
    if not fact_satisfied(concrete, pattern):
        return {}

    return {
        value[1:-1]: known
        for (_, value), (_, known) in zip(pattern.args, concrete.args, strict=True)
        if is_slot(value) and not is_slot(known) and known != WILDCARD
    }


def _at(state: TrackerState, i: int) -> str:
    return f"step {i + 1} ({state.steps[i].planned.ref})"


def _change_text(change: WidgetChange) -> str:
    text = f"{change.kind.value} {change.widget}"

    return text + (f" next to {change.next_to}" if change.next_to else "")


def _pins_text(pins: Iterable[Pin]) -> str:
    return ", ".join(
        str(p.target) + ("" if p.scope is PinScope.ALL else f" ({p.scope.value})") for p in pins
    )


def _event(
    kind: EventKind,
    state: TrackerState,
    i: int,
    message: str,
    *,
    executed: Step | None = None,
    changes: tuple[WidgetChange, ...] = (),
    dropped: tuple[WidgetChange, ...] = (),
    facts: frozenset[Fact] = frozenset(),
    q: Question | None = None,
    gap: GapRequest | None = None,
    outputs: Mapping[str, str] | None = None,
) -> TrackerEvent:
    return TrackerEvent(
        kind,
        message,
        i,
        state.steps[i].planned.ref,
        executed,
        changes,
        dropped,
        frozenset(facts),
        q,
        gap,
        outputs=outputs or {},
    )


def _screen_to(screen: Screen | None) -> _ScreenData | None:
    if not screen:
        return None

    return {"visible": sorted(screen.visible), "collapsed": sorted(screen.collapsed)}


def _facts_to(facts: Iterable[Fact]) -> list[_FactData]:
    return [{"name": f.name, "args": [list(a) for a in f.args]} for f in sorted(facts)]


def _facts_from(data: Iterable[_FactData]) -> frozenset[Fact]:
    return frozenset(Fact(d["name"], tuple((k, v) for k, v in d["args"])) for d in data)


def _target_to(target: Target | None) -> list[str | None] | None:
    return None if target is None else [target.widget, target.element, target.source]


def _target_from(data: list[str | None] | None) -> Target | None:
    if data is None:  # colint: ignore[API-006] - empty is not None
        return None

    widget, element, *source = data

    if widget is None:
        raise ValueError("A saved target has no widget.")

    return Target(widget, element, source[0] if source else None)


def _change_to(change: WidgetChange) -> _ChangeData:
    return {"kind": change.kind.value, "widget": change.widget, "next_to": change.next_to}


def _change_from(data: _ChangeData) -> WidgetChange:
    return WidgetChange(WidgetChangeKind(data["kind"]), data["widget"], data["next_to"])


def _pins_to(pins: Iterable[Pin]) -> list[_PinData]:
    ordered = sorted(pins, key=lambda p: (str(p.target), p.scope))

    return [{"target": _target_to(p.target), "scope": p.scope.value} for p in ordered]


def _saved_pin(data: _PinData) -> Pin:
    """Restore one saved pin, which must name a target."""
    if (target := _target_from(data["target"])) is None:
        raise ValueError("A saved pin has no target.")

    return Pin(target, PinScope(data["scope"]))


def _pins_from(data: Iterable[_PinData]) -> tuple[Pin, ...]:
    return tuple(_saved_pin(d) for d in data)


def _step_to(step: Step) -> _StepData:
    return {
        "phrases": list(step.phrases),
        "id": step.id,
        "requires": _facts_to(step.requires),
        "results_in": _facts_to(step.results_in),
        "repeatable": step.repeatable,
        "repeat_message": step.repeat_message,
        "repeat_confirm": step.repeat_confirm,
        "repeat_confirm_tip": step.repeat_confirm_tip,
        "output_slots": sorted(step.output_slots),
        "action": step.action,
        "look": step.look,
        "action_target": _target_to(step.action_target),
        "explanation_target": _target_to(step.explanation_target),
        "user_input": step.user_input,
        "wait_for_result": step.wait_for_result,
        "action_tip": step.action_tip,
        "explanation_tip": step.explanation_tip,
        "changes": [_change_to(c) for c in step.changes],
        "slots": sorted(step.slots),
    }


def _step_from(data: _StepData) -> Step:
    return Step(
        data["id"],
        requires=_facts_from(data["requires"]),
        results_in=_facts_from(data["results_in"]),
        repeatable=data.get("repeatable", True),
        repeat_message=data.get("repeat_message"),
        repeat_confirm=data.get("repeat_confirm"),
        repeat_confirm_tip=data.get("repeat_confirm_tip"),
        output_slots=frozenset(data.get("output_slots", ())),
        action=data["action"],
        look=data["look"],
        action_target=_target_from(data["action_target"]),
        explanation_target=_target_from(data["explanation_target"]),
        user_input=data.get("user_input", False),
        wait_for_result=data.get("wait_for_result", False),
        action_tip=data["action_tip"],
        explanation_tip=data["explanation_tip"],
        changes=tuple(_change_from(c) for c in data["changes"]),
        slots=frozenset(data["slots"]),
        phrases=tuple(data.get("phrases", ())),
    )


def _tracked_to(tracked: TrackedStep) -> _TrackedData:
    p = tracked.planned
    pending = p.pending

    return {
        "occurrence_id": p.occurrence_id,
        "pending": None if pending is None else {
            "ref": pending.ref, "text": pending.text, "phrase": pending.phrase,
            "values": dict(pending.values), "choice": pending.choice,
        },
        "progress": tracked.progress.value,
        "key": tracked.key,
        "fill_for": tracked.fill_for,
        "kind": p.kind.value,
        "role": p.role.value,
        "intent": p.intent,
        "intent_indices": list(p.intent_indices),
        "scenario": p.scenario,
        "step": None if p.step is None else _step_to(p.step),
        "facts": _facts_to(p.facts),
        "pins": _pins_to(p.pins),
        "unit": p.unit,
        "scores": dict(p.scores),
        "guard": dict(p.guard),
        "answer": p.answer,
    }


def _tracked_from(data: _TrackedData) -> TrackedStep:
    pending = data.get("pending")
    planned = PlannedStep(
        StepKind(data["kind"]),
        StepRole(data["role"]),
        data["intent"],
        tuple(data["intent_indices"]),
        scenario=data["scenario"],
        step=None if data["step"] is None else _step_from(data["step"]),
        facts=_facts_from(data["facts"]),
        pins=frozenset(_pins_from(data["pins"])),
        unit=data["unit"],
        scores=dict(data["scores"]),
        guard=dict(data.get("guard", {})),
        occurrence_id=data.get("occurrence_id", ""),
        pending=PhraseMatch(**pending) if pending else None,
        answer=data.get("answer"),
    )

    return TrackedStep(planned, StepProgress(data["progress"]), data["key"], data["fill_for"])


def _question_to(question: Question | None) -> _QuestionData | None:
    if not question:
        return None

    return {
        "question_id": question.question_id,
        "confirm_label": question.confirm_label,
        "confirm_tip": question.confirm_tip,
        "bindings": dict(question.bindings),
        "kind": question.kind.value,
        "step": question.step,
        "key": question.key,
        "text": question.text,
        "pins": _pins_to(question.pins),
        "changes": [_change_to(c) for c in question.changes],
    }


def _question_from(data: _QuestionData | None) -> Question | None:
    if not data:
        return None

    return Question(
        QuestionKind(data["kind"]),
        data["step"],
        data["key"],
        data["text"],
        _pins_from(data["pins"]),
        tuple(_change_from(c) for c in data["changes"]),
        data.get("question_id"),
        data.get("confirm_label"),
        tuple(sorted(data.get("bindings", {}).items())),
        data.get("confirm_tip"),
    )
