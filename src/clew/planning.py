"""Turn intent steps into a ``Plan`` of curated scenario steps and gaps (PLAN.md C4).

Pipeline (AGENTS.md "Runtime pipeline")::

    intents (Itemizer.itemize) -> retrieve (scenario / chunk / step) -> reject weak raw matches
      -> per beam state: requirement check (+ curated fills), pin filter, factor scores, fusion,
         optional AI judge when close -> whole-path beam search -> Plan (+ ranking trace)

A *segment* covers one or more consecutive intent steps with one indexed unit:

- a single step, a chunk or a whole scenario matched as a whole against one intent step, or
- a chunk or scenario whose steps match several consecutive intent steps in order (each
  intent step aligned to one of its steps). This is how "prefer the longest good match" works:
  such segments earn ``span_bonus`` and full followed-before credit for their inner steps.

A path's score is the sum over its segments of ``fused score x intent steps covered``, so
every complete path is scored over the same intent steps. Covering an intent step with a gap
scores ``gap_score``.

Pins are hard constraints: a segment with a step that would change a pinned widget is
dropped (C3 adapts steps instead). Missing requirements are first supplied by curated steps
whose *results in* provides them (``fill`` steps), and only otherwise become a ``gap`` step
holding the facts the host's ``GapFiller`` must make true.
"""

from __future__ import annotations

import enum
import json
import re
import time
import warnings
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property, partial
from pathlib import Path
from typing import NotRequired, TypedDict, cast, get_args

import numpy as np
import numpy.typing as npt

from clew._commands import CommandIndex
from clew._korean import is_korean
from clew._nearest import Nearest
from clew._phrase_text import withdrawn
from clew._request_issues import TargetCheck, failed_check
from clew._route_issues import target_details
from clew.binding import bind_step, slots_of
from clew.config import EXPERIMENTAL_CATEGORIES, Matching, RankingConfig, RankingConfigData
from clew.handoff import outside
from clew.index import Embedder, ExampleVectors, SearchIndex
from clew.libraries import load_libraries
from clew.model import (
    WILDCARD,
    Fact,
    ObservedState,
    Pin,
    Scenario,
    Screen,
    Step,
    Target,
    WidgetChange,
)
from clew.phrases import (
    Inspection,
    PhraseIndex,
    PhraseMatch,
    PhraseResolution,
    PhraseResolver,
    ShortSelection,
    has_named_owner,
    phrase_components,
    ranked_selection,
    selected_ids,
    selection_kind,
    selection_only,
    split_clauses,
)
from clew.plugins import (
    BatchJudge,
    Feedback,
    GuidedItemizer,
    GuidedJudge,
    Itemizer,
    Judge,
    JudgeBatch,
    JudgeQuestion,
)
from clew.priority import apply_priorities
from clew.ranking import (
    Library,
    StepKey,
    curated_fill,
    fuse,
    is_slot,
    missing_facts,
    observed_facts,
    pin_violations,
    screen_changes,
)
from clew.step_layouts import StepLayout, step_fingerprint
from clew.telemetry import annotate, traced
from clew.telemetry import span as otel_span
from clew.typed import contradicts, fixed_names, typed_names
from clew.visibility import Feature, visible_to
from clew.vocabulary import Vocabulary

__all__ = [
    "TRACE_VERSION",
    "PinBlock",
    "Plan",
    "PlannedStep",
    "Planner",
    "RankingTrace",
    "Rejection",
    "RevisionNeedsGuidance",
    "StepKind",
    "StepRole",
    "TraceCandidate",
    "TraceChosen",
    "TraceExpansion",
    "TraceIndex",
    "TraceMeaning",
    "TraceNorm",
    "TracePin",
    "TraceRaw",
    "TraceRetrieval",
    "TraceRetrievalHit",
    "TraceSegment",
    "TraceState",
    "banned_keys",
    "plan",
]

TRACE_VERSION = 1

_PRIORITY_BONUS = 0.005
"""Added for the highest priority in the library. It settles near ties and no more: 0.01 already
moved a request to the wrong scenario. It is fixed here since users can edit the ranking config."""

_HANDOFF_REASONS = {
    "unverified_request": "ClewKit could not match the complete wording to one safe plan.",
    "unverified_target": "The app could not confirm the exact record or restriction.",
    "unverified_route": "ClewKit could not verify all the steps against the current screen.",
    "blocked_by_pin": "A step would change a pinned control. Respect the pin.",
    "no_match": "No complete guided plan was found.",
}

_JudgeKey = tuple[int, tuple[tuple[str, int], ...]]
_Template = tuple[int, tuple[Step, ...]]


class StepKind(enum.StrEnum):
    """Whether clewkit drives a step or the host's AI fills it."""
    GUIDED = "guided"
    """A concrete curated scenario step: clewkit drives it."""
    GAP = "gap"
    """Free AI (the host's ``GapFiller``) makes ``facts`` true for ``intent`` under ``pins``."""


class StepRole(enum.StrEnum):
    """Why a step is in a plan."""
    MATCH = "match"
    """Guided: the step matched an intent step."""
    CONTEXT = "context"
    """Guided: an unmatched step inside a matched chunk or scenario."""
    FILL = "fill"
    """Guided: a curated step inserted because its *results in* supplies a missing requirement."""
    REQUIREMENT = "requirement"
    """Gap: a requirement of the next guided step that no curated step supplies."""
    INTENT = "intent"
    """Gap: intent steps with no usable match. ``facts`` is empty: only the intent is known."""


@dataclass(frozen=True)
class PlannedStep:
    """One step of a ``Plan``. Guided steps carry their scenario step; gaps carry facts."""

    kind: StepKind
    role: StepRole
    intent: str
    """The intent step(s) this serves (joined with ``" then "`` for merged gaps)."""
    intent_indices: tuple[int, ...]
    scenario: str | None = None
    step: Step | None = None
    facts: frozenset[Fact] = frozenset()
    """Gap: facts to make true. Guided: the step's *results in*."""
    pins: frozenset[Pin] = frozenset()
    unit: str | None = None
    """Index doc id of the matched unit, e.g. ``chunk:review_version#watch-version``."""
    scores: Mapping[str, float] = field(default_factory=dict)
    """Guided: the segment's normalized factor scores and ``fused`` score."""
    answer: str | None = None
    """Host key for the requested value, read only after this look step succeeds."""
    guard: Mapping[str, str | None] = field(default_factory=dict)
    """Selections that must still match at execution, including after a screen change."""
    occurrence_id: str = field(default='', kw_only=True, compare=False)
    pending: PhraseMatch | None = None
    """A reviewed template. Recheck the whole sequence after obtaining the delegated ID."""

    @property
    def step_id(self) -> str | None:
        """The scenario step's ID, or None for a gap."""
        return self.step.id if self.step is not None else None

    @property
    def ref(self) -> str:
        """``scenario/step-id`` for guided steps, ``GAP`` for gaps."""
        if self.step is None:
            return "GAP"

        return f"{self.scenario}/{self.step.id}"


class TraceRaw(TypedDict):
    """Unnormalized factor values of a traced candidate."""
    keyword: list[float]
    coverage: list[float]
    meaning: list[float] | None
    ui_changes: int  # noqa: DC06 - key of a JSON record, read by name from stored data
    ui_steps: int  # noqa: DC06 - key of a JSON record, read by name from stored data
    followed: list[float]


class TraceNorm(TypedDict, total=False):
    """Normalized factor values of a traced candidate."""
    ui_preference: float  # noqa: DC06 - accessed by category name
    ui_disruption: float  # noqa: DC06 - accessed by category name
    selection_continuity: float  # noqa: DC06 - accessed by category name
    prerequisite_readiness: float  # noqa: DC06 - accessed by category name
    chunk_continuity: float  # noqa: DC06 - accessed by category name
    keyword: float
    ui: float  # noqa: DC06 - key of a JSON record, read by name from stored data
    followed: float
    meaning: NotRequired[float]
    keyword_per_intent: list[float]  # noqa: DC06 - key of a JSON record, read by name from stored data
    meaning_per_intent: list[float] | None  # noqa: DC06 - key of a JSON record, read by name from stored data


class TraceCandidate(TypedDict, total=False):
    """One candidate in a ranking trace."""
    unit: str
    level: str
    scenario: str
    step_ids: list[str]
    start: int
    span: int
    match_docs: list[str]
    status: str
    template_group: int  # noqa: DC06 - template identifier stored in candidate JSON
    raw: TraceRaw  # noqa: DC06 - key of a JSON record, read by name from stored data
    pin_reasons: list[str]  # noqa: DC06 - key of a JSON record, read by name from stored data
    norm: TraceNorm
    ranks: dict[str, int]
    base: float
    adjust: dict[str, float]
    judge_rank: int | None
    fused: float
    fills: list[str]
    requirement_gaps: list[str]  # noqa: DC06 - key of a JSON record, read by name from stored data
    path: list[str]


class TraceExpansion(TypedDict):
    """The candidates tried when extending one partial plan."""
    position: int
    parent: list[str]
    parent_score: float  # noqa: DC06 - key of a JSON record, read by name from stored data
    candidates: list[TraceCandidate]


class TraceRetrievalHit(TypedDict):
    """One retrieved document and its scores."""
    doc: str
    keyword: float
    coverage: float
    meaning: float | None
    accepted: bool


class TraceRetrieval(TypedDict):
    """What retrieval found for one intent step."""
    intent: str
    best_keyword: float  # noqa: DC06 - key of a JSON record, read by name from stored data
    accepted: int
    top: list[TraceRetrievalHit]


class TracePin(TypedDict):
    """A pin as written in a trace."""
    target: str
    scope: str


class TraceState(TypedDict):
    """The observed UI state as written in a trace."""
    visible: list[str]
    collapsed: list[str]
    facts: list[str]
    pins: list[TracePin]


class TraceIndex(TypedDict):
    """Which search index a trace was made with."""
    format_version: int | None  # noqa: DC06 - key of a JSON record, read by name from stored data
    model: str | None


class TraceMeaning(TypedDict):
    """Whether meaning matching was on, with a note about it."""
    enabled: bool  # noqa: DC06 - key of a JSON record, read by name from stored data
    note: str | None


class TraceSegment(TypedDict):
    """One unit of the chosen path."""
    unit: str
    start: int
    span: int
    fused: float


class TraceChosen(TypedDict):
    """The path the planner chose and its score."""
    path: list[str]
    score: float
    segments: list[TraceSegment]


class _TraceRequired(TypedDict):
    version: int
    intents: list[str]
    expansions: list[TraceExpansion]  # noqa: DC06 - key of a JSON record, read by name from stored data
    retrieval: list[TraceRetrieval]  # noqa: DC06 - key of a JSON record, read by name from stored data


class RankingTrace(_TraceRequired, total=False):
    """A JSON-serializable record of how a plan was ranked."""
    ui_preferences: list[str]
    config: RankingConfigData
    index: TraceIndex
    state: TraceState
    timing: dict[str, float]
    meaning: TraceMeaning
    chosen: TraceChosen
    judge_calls: int


@dataclass(frozen=True)
class Rejection:
    """A curated step the user rejected, for this request only.

    ``intents`` are the intent steps it may no longer serve. Empty means every intent of the
    request. A rejection is never saved; it lives on the ``Plan`` that carries it.
    """

    ref: str
    """``scenario/step-id``."""
    intents: tuple[str, ...] = ()


class RevisionNeedsGuidance(ValueError):
    """The host needs to clarify the replacement intents before a revision can be proposed."""


@dataclass(frozen=True)
class PinBlock:
    """The actual lock that stopped a specific action or layout change."""

    pin: Pin
    target: Target
    ref: str

    def evidence(self) -> dict[str, object]:
        """Describe the block as JSON-compatible data."""
        return {"pin": self.pin.to_json(), "target": target_details(self.target), "ref": self.ref}


@dataclass(frozen=True)
class Plan:
    """The planned steps for one request, with what is needed to review or retry them."""
    plan_id: str = field(default='', kw_only=True, compare=False)
    intents: tuple[str, ...]
    steps: tuple[PlannedStep, ...]
    score: float
    """Mean fused score per intent step of the chosen path."""
    bindings: Mapping[str, str] = field(default_factory=dict, kw_only=True, hash=False)
    """Slot values already verified and bound by the local phrase resolver."""
    deferred_slots: frozenset[str] = field(default=frozenset(), kw_only=True)
    """Slots to resolve at runtime, unless the caller supplies concrete values."""
    typed_values: Mapping[str, str] = field(default_factory=dict, kw_only=True, hash=False)
    """Slot values read from the user's words by ranked search. They can change in review."""
    unsafe_samples: frozenset[str] = field(default=frozenset(), kw_only=True)
    """Slots whose sample value would go against a name the user typed. Ask instead."""
    target_check: TargetCheck | None = field(default=None, kw_only=True, repr=False)
    """Evidence for a refused record check. These values are never executable bindings."""
    trace: RankingTrace | None = None
    """Ranking trace (JSON-serializable) when planned with ``trace=True``."""
    request: str = ""
    """The user's request, when planned with ``plan_request`` (needed to re-itemize a retry)."""
    rejections: tuple[Rejection, ...] = ()
    """Steps the user rejected so far for this request; every retry keeps them banned."""
    ui_preferences: tuple[str, ...] = ()
    """Host-defined surface names in order of preference."""
    matching: Matching = field(default="classic", kw_only=True)
    """How this particular planning call matched the request."""
    batch_called: bool = field(default=False, kw_only=True)
    """Whether this planning call asked the batch judge, including a declined answer."""
    requires_review: bool = field(default=False, kw_only=True)
    """An approximate interpretation must be approved before it can run."""
    cancelled: bool = field(default=False, kw_only=True)
    """An explicit withdrawal has no steps to run or send to the host."""
    handoff_reason: str | None = field(default=None, kw_only=True)
    """Why the complete local request failed verification, when known."""
    _pin_block: PinBlock | None = field(default=None, kw_only=True, repr=False)

    @property
    def handoff(self) -> dict[str, object] | None:
        """Return the whole request for the host only when no guided intent matched."""
        # The plan owns the decision to hand off the whole request.
        if self.cancelled or any(s.step is not None for s in self.steps):  # colint: ignore[API-001]
            return None

        reason = self.handoff_reason or "no_match"
        pins = {(str(p.target), p.scope.value) for s in self.steps for p in s.pins}

        return {
            "request": self.request or " then ".join(self.intents),
            **(self.target_check.evidence() if self.target_check and reason == "unverified_target"
               else {}),
            "reason": reason,
            "detail": _HANDOFF_REASONS[reason],
            "pins": [{"target": t, "scope": scope} for t, scope in sorted(pins)],
            **(self._pin_block.evidence()
               if self._pin_block and reason == "blocked_by_pin" else {}),
        }

    @property
    def path(self) -> list[str]:
        """Step refs in order: ``scenario/step-id`` or ``GAP``."""
        return [step.ref for step in self.steps]

    @property
    def gaps(self) -> list[PlannedStep]:
        """The steps the host's gap filler must do."""
        return [step for step in self.steps if step.kind is StepKind.GAP]

    @property
    def pending_values(self) -> dict[str, str]:
        """User-supplied IDs that still need a parent before they can be checked."""
        return {k: v for s in self.steps if s.pending for k, v in s.pending.values.items()}

    def trace_json(self, indent: int | None = None) -> str:  # noqa: DC04 - trace output for planned C7 cache
        """Return the ranking trace as JSON. Raises ``ValueError`` if there is none."""
        if self.trace is None:
            raise ValueError("plan was made without trace=True")

        return json.dumps(self.trace, indent=indent)


# --------------------------------------------------------------------------- internals


@dataclass(frozen=True)
class _Spec:
    """A state-independent candidate segment: a unit covering intents start..start+span-1."""

    doc: str
    level: str
    scenario: str
    step_ids: tuple[str, ...]
    start: int
    span: int
    aligned: Mapping[int, int] | None
    """Step position in the unit -> intent index; None = the whole unit matched one intent."""
    match_docs: tuple[str, ...]
    kw_raw: tuple[float, ...]
    coverage: tuple[float, ...]
    kw_norm: tuple[float, ...]
    sem_raw: tuple[float, ...] | None
    sem_norm: tuple[float, ...] | None
    strength: float

    def template_key(self, library: Library) -> tuple[int, tuple[Step, ...]]:
        return self.span, library.template(self.scenario, self.step_ids)


@dataclass(frozen=True)
class _Lock:
    """An accepted part of an earlier plan: wherever these intents appear, use this unit."""

    intents: tuple[str, ...]
    doc: str
    span: int
    retained: tuple[PlannedStep, ...] = ()


@dataclass(frozen=True)
class _Item:
    role: StepRole
    intent: int
    step: StepKey | None = None
    facts: frozenset[Fact] = frozenset()


@dataclass(frozen=True)
class _Segment:
    start: int
    span: int
    fused: float
    items: tuple[_Item, ...]
    spec: _Spec | None = None
    factors: Mapping[str, float] = field(default_factory=dict)
    block: PinBlock | None = None


@dataclass(frozen=True)
class _Beam:
    score: float
    covered: int
    facts: frozenset[Fact]
    screen: Screen
    prev: StepKey | None
    segments: tuple[_Segment, ...] = ()

    @property
    def done(self) -> frozenset[StepKey]:
        return frozenset(i.step for seg in self.segments for i in seg.items if i.step)

    def refs(self) -> list[str]:
        return [
            f"{item.step[0]}/{item.step[1]}" if item.step else "GAP"
            for seg in self.segments
            for item in seg.items
        ]


@dataclass
class _ExtraScores:
    """Accumulate only opted-in measurements during the existing candidate simulation."""

    config: RankingConfig
    cost: float = 0.0
    switches: int = 0
    required: int = 0
    ready: int = 0
    consecutive: int = 0
    selections: dict[str, str] | None = None

    def observe(self, step: Step, changes: Sequence[WidgetChange]) -> None:
        if "ui_disruption" in self.config.categories:
            for change in changes:
                self.cost += getattr(self.config, f"ui_{change.kind.value}_cost")

        if self.selections is not None:
            for kind, value in _selections(step.results_in).items():
                if kind in self.selections and self.selections[kind] != value:
                    self.switches += 1

                self.selections[kind] = value

    def scores(self, steps: int) -> dict[str, float]:
        values = {}

        for name in self.config.categories:
            if name == "ui_disruption":
                values[name] = 1 / (1 + self.cost / max(1, steps) / self.config.ui_scale)
            elif name == "selection_continuity":
                values[name] = 1 / (1 + self.switches / max(1, steps))
            elif name == "prerequisite_readiness":
                values[name] = self.ready / self.required if self.required else 1.0
            elif name == "chunk_continuity":
                values[name] = self.consecutive / max(1, steps)

        return values


@dataclass
class _Evaluation:
    spec: _Spec
    items: tuple[_Item, ...] = ()
    facts: frozenset[Fact] = frozenset()
    screen: Screen = field(default_factory=Screen)
    prev: StepKey | None = None
    changes: int = 0
    extra: _ExtraScores | None = None
    steps: int = 0
    fills: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    transitions: list[float] = field(default_factory=list)
    repeats: int = 0
    pinned: list[str] = field(default_factory=list)
    block: PinBlock | None = None
    goal_mismatch: bool = False
    values: dict[str, float] = field(default_factory=dict)
    ranks: dict[str, int] = field(default_factory=dict)
    base: float = 0.0
    adjust: dict[str, float] = field(default_factory=dict)
    judge_rank: int | None = None
    fused: float = 0.0


class Planner:
    """Plans requests against one library + index + config. Reuse it across requests.

    Every AI job is optional and separately replaceable: ``itemizer`` splits requests
    (``plan_request``) and ``judge`` breaks close ties (only when the top candidates are within
    ``judge_margin``). One object may be passed as both. With no judge, ties are settled by the
    local ranking.
    ``ui_surfaces`` maps authored widget IDs to the host's surface names for UI preferences.
    ``user_scenarios`` names the scenarios from the user's folder, which have a fixed priority.
    ``priorities`` can raise shipped scenarios or steps above them (see ``clew.priority``).
    """

    def __init__(
        self,
        library: Mapping[str, Scenario],
        index: SearchIndex,
        config: RankingConfig | None = None,
        *,
        itemizer: Itemizer | None = None,
        judge: Judge | None = None,
        batch_judge: BatchJudge | None = None,
        resolve_phrase: PhraseResolver | None = None,
        text_slots: Iterable[str] = (),
        ui_surfaces: Mapping[str, str] | None = None,
        user_scenarios: Iterable[str] = (),
        priorities: Mapping[str, int] | None = None,
    ) -> None:
        """Keep the library, index and plugins to plan with. The class docstring explains them."""
        self.config = config if config is not None else RankingConfig()
        self.index = index
        self.itemizer = itemizer
        self.judge = judge
        self.batch_judge = batch_judge

        if self.batch_judge is None and isinstance(self.judge, BatchJudge):
            self.batch_judge = self.judge

        self._sources = library, frozenset(user_scenarios), dict(priorities or {})
        self._settled = apply_priorities(*self._sources)
        self.lib = Library(
            self._settled.scenarios,
            preferred_widgets=self._settled.widgets,
            # Not a lambda: a planner is pickled when work is spread over processes.
            without_preferred=partial(_without_preferred, self._sources),
        )
        searchable = visible_to(library, Feature.SEARCH)
        self._search_steps = {
            key: step for key, step in self.lib.steps.items() if key[0] in searchable
        }
        self.ui_surfaces = dict(ui_surfaces or {})
        self._experimental = not set(EXPERIMENTAL_CATEGORIES).isdisjoint(self.config.categories)
        self._chunk_pairs = {
            ((name, left), (name, right))
            for name, scenario in library.items()
            for chunk in scenario.chunks
            for left, right in zip(chunk.step_ids, chunk.step_ids[1:], strict=False)
        } if "chunk_continuity" in self.config.categories else set()
        self.resolve_phrase = resolve_phrase
        self.text_slots = frozenset(text_slots)
        self._phrases = (
            self._phrase_index
            if any(step.phrases or step.examples for step in self._search_steps.values())
            else None
        )

        if problems := index.verify(library):
            warnings.warn(
                "clew: index is out of sync with the library: " + "; ".join(problems),
                RuntimeWarning,
                stacklevel=2,
            )

        # Docs whose steps all exist in the library, and the step doc of each step.
        self._usable = np.array(
            [
                doc.scenario in searchable
                and all((doc.scenario, s) in self.lib.steps for s in doc.step_ids)
                for doc in index.docs
            ],
            dtype=bool,
        )
        self._level = np.array([doc.level for doc in index.docs])
        self._step_doc = {
            (doc.scenario, doc.step_ids[0]): i
            for i, doc in enumerate(index.docs)
            if doc.level == "step" and self._usable[i]
        }

    @cached_property
    def _phrase_index(self) -> PhraseIndex:
        """A lone authored action can name its owner even without alternate phrases."""
        return CommandIndex(self._search_steps, self.text_slots, self._nearest)

    @cached_property
    def _nearest(self) -> Callable[[str], tuple[PhraseMatch, ...] | None] | None:
        """Korean matching by similar wording. A list of refused requests turns it on.

        The optional model loads on the first request that needs it.
        """
        if not self.config.refused_requests:
            return None

        name, vectors = self.config.example_model, None

        if name:
            vectors = self.index.examples

            if vectors is None or vectors.embedder.model_name != name:
                vectors = ExampleVectors(Embedder(name, cache_dir=self.config.model_cache_dir))

        return Nearest(
            self._search_steps, self.lib.scenarios, self.text_slots, self.config, vectors
        ).match

    @classmethod
    def from_paths(
        cls,
        *paths: Path | str,
        config: RankingConfig | None = None,
        vocabulary: Vocabulary | None = None,
        itemizer: Itemizer | None = None,
        judge: Judge | None = None,
        batch_judge: BatchJudge | None = None,
        resolve_phrase: PhraseResolver | None = None,
        text_slots: Iterable[str] = (),
        ui_surfaces: Mapping[str, str] | None = None,
        user_folder: Path | str | None = None,
        priorities: Mapping[str, int] | None = None,
    ) -> Planner:
        """A planner over any mix of scenario folders and prebuilt indexes (see ``load_libraries``).

        A folder with no index is indexed in memory, so users can add scenarios with no build step.
        ``user_folder`` holds the user's own scenarios and may be missing. They win over shipped
        copies unless ``priorities`` gives the shipped one more than ``clew.USER_PRIORITY``.
        """
        config = config if config is not None else RankingConfig()
        libraries = load_libraries(
            *paths,
            user_folder=user_folder,
            vocabulary=vocabulary,
            use_meaning=config.use_meaning,
            model_cache_dir=config.model_cache_dir,
            model_path=config.model_path,
        )

        if libraries.index is None:
            if libraries.scenarios:
                raise ValueError("no scenarios are visible to search in the given paths")

            raise ValueError("no scenarios found in the given paths")

        return cls(
            libraries.scenarios,
            libraries.index,
            config,
            itemizer=itemizer,
            judge=judge,
            batch_judge=batch_judge,
            resolve_phrase=resolve_phrase,
            text_slots=text_slots,
            ui_surfaces=ui_surfaces,
            user_scenarios=libraries.user_scenarios,
            priorities=priorities,
        )

    # ------------------------------------------------------------------ public

    def copies(self, ref: str) -> set[str]:
        """``scenario/step`` of the steps that do the same as this one, itself included."""
        scenario, _, step = ref.rpartition("/")

        return {"/".join(key) for key in self._settled.copies.get((scenario, step), ())} | {ref}

    def accepts_layout(self, ref: str) -> bool:
        """False if the host ranked this step above the user's own scenarios."""
        scenario, _, step = ref.rpartition("/")

        return (scenario, step) not in self._settled.fixed

    def use_layouts(self, layouts: Iterable[tuple[str, StepLayout]]) -> None:
        """Apply saved (step reference, layout) pairs without changing the planned steps."""
        active: dict[StepKey, StepLayout] = {}
        outdated = set()

        for saved_ref, layout in layouts:
            for ref in sorted(self.copies(saved_ref), key=lambda ref: ref == saved_ref):
                scenario, _, step_id = ref.rpartition("/")
                step = self.lib.steps.get((scenario, step_id))

                if step is None or not self.accepts_layout(ref):
                    continue

                if layout.saved_for == step_fingerprint(step):
                    active[scenario, step_id] = layout
                else:
                    outdated.add(ref)

        self.lib.step_layouts = active
        self.lib.outdated_layouts = frozenset(outdated)

    def with_config(self, config: RankingConfig) -> Planner:
        """The same planner with other ranking settings. Priorities stay as the host set them."""
        library, user_scenarios, priorities = self._sources

        return Planner(
            library, self.index, config, itemizer=self.itemizer, judge=self.judge,
            batch_judge=self.batch_judge, resolve_phrase=self.resolve_phrase,
            text_slots=self.text_slots, ui_surfaces=self.ui_surfaces,
            user_scenarios=user_scenarios, priorities=priorities,
        )

    def check_matching(self, matching: Matching) -> None:
        """Check a session default or a one-call override before changing any state."""
        if matching not in get_args(Matching):
            raise ValueError("matching must be classic, batched or ai")

        if matching != "classic":
            self._require_batch_judging()

    def _require_batch_judging(self) -> None:
        """Refuse batched or ai matching when there is no batch judge or judging is off."""
        if self.batch_judge is None:
            raise ValueError("This host needs a BatchJudge for batched or ai matching")

        if (
            self.config.max_judge_calls < 1 or self.config.weights.judge <= 0
            or self.config.judge_top_k < 1
        ):
            raise ValueError("Judging is disabled by the ranking configuration")

    def _ask_batch(self, batch: JudgeBatch) -> tuple[int, ...] | None:
        """Validate all answers before using even one. There is no retry or partial approval."""
        if not (self.batch_judge is not None and batch.questions):
            raise RuntimeError("Batch judging needs a batch judge and at least one question.")

        try:
            with outside(
                "clew.plugin.judge_batch",
                clew_question_count=len(batch.questions),
                clew_candidate_count=sum(len(q.candidates) for q in batch.questions),
            ):
                response = self.batch_judge.judge_batch(batch)

                return _checked_answers(batch, response)
        except Exception:
            # The plugin span records the exception. Never try a second provider on failure.
            annotate(clew_batch_result="failed")

            return None

    def _phrase_options(
        self, intents: tuple[str, ...], state: ObservedState, preferences: tuple[str, ...],
        *, banned: frozenset[str] = frozenset(),
    ) -> tuple[tuple[PhraseMatch, ...], ...]:
        groups = self._phrase_index.alternatives(
            intents, self.config.judge_top_k, lambda text: self._rank_steps(text, state),
            banned=banned,
        )

        if not preferences or not self.ui_surfaces or not self.config.weights.ui_preference:
            return groups

        scores = _surface_scores(preferences)

        def preferred(group: tuple[PhraseMatch, ...]) -> tuple[PhraseMatch, ...]:
            if len(group) < 2 or any(m.approximate for m in group):
                return group

            # A display preference may decide between exact actions, never qualify a guess.
            values = []

            for match in group:
                scenario, _, name = match.ref.rpartition("/")
                step = self.lib.steps[scenario, name]
                values.append(_step_preference(step, self.ui_surfaces, scores))

            best = max(values)

            return tuple(m for m, v in zip(group, values, strict=True) if v == best)

        return tuple(map(preferred, groups))

    def _judge_phrases(
        self, request: str, groups: tuple[tuple[PhraseMatch, ...], ...],
        feedback: Feedback | None = None,
    ) -> tuple[PhraseMatch, ...]:
        def candidate(match: PhraseMatch) -> tuple[Step, ...]:
            steps = []

            for part in phrase_components(match):
                scenario, _, step = part.ref.rpartition("/")
                steps.append(self.lib.steps[scenario, step])

            return tuple(steps)

        questions = tuple(
            JudgeQuestion(
                group[0].text,
                tuple(map(candidate, group)),
                tuple(
                    m.text if m.choice or m.qualifier else " then ".join(
                        p.phrase for p in phrase_components(m)
                    )
                    for m in group
                ),
            )
            for group in groups
        )
        answers = self._ask_batch(JudgeBatch(request, questions, feedback))

        if answers is None:
            return ()

        return tuple(group[i] for group, i in zip(groups, answers, strict=True))

    def _batch_phrases(
        self, request: str, state: ObservedState, trace: bool, matching: Matching,
        matches: tuple[PhraseMatch, ...] | None, preferences: tuple[str, ...],
        *, intents: tuple[str, ...] = (), feedback: Feedback | None = None,
        banned: frozenset[str] = frozenset(),
    ) -> Plan:
        """Verify a complete route once and ask only questions that remain open."""
        groups: tuple[tuple[PhraseMatch, ...], ...]

        if matches and not any(p.ref in banned for m in matches for p in phrase_components(m)):
            groups = tuple((m,) for m in matches)
        else:
            groups = self._phrase_options(
                intents or split_clauses(request), state, preferences, banned=banned,
            )

        check_all = matching == "ai" or bool(feedback and feedback.note)
        pending = [
            i for i, g in enumerate(groups) if check_all or len(g) > 1 or g[0].approximate
        ]
        local = None

        if all(len(g) == 1 for g in groups):
            # Reject invalid IDs and blocked steps before sending even a forced AI check.
            local = self._local(tuple(g[0] for g in groups), state, request, trace, intents)

            if local.gaps or not pending:
                return replace(local, matching=matching)

        choices = self._judge_phrases(request, tuple(groups[i] for i in pending), feedback)

        if local and choices:
            result = local
        else:
            chosen = dict(zip(pending, choices, strict=True)) if choices else {}
            route = tuple(chosen.get(i, g[0]) for i, g in enumerate(groups)) if choices else ()
            result = self._local(route, state, request, trace, intents)

        if result.trace is not None:
            result.trace["judge_calls"] = 1

        return replace(result, matching=matching, batch_called=True)

    @traced("clew.planner.phrase_search")
    def _rank_steps(self, text: str, state: ObservedState) -> tuple[str, ...]:
        """Use the normal retrieval thresholds and shortlist. Never run the judge or a model."""
        run = _Run(self, (text,), state, None, False)
        # Retrieval merges duplicates. A one-step scenario can win over the
        # same individual step, but a longer scenario cannot authorize a clause.
        refs = tuple(
            f"{s.scenario}/{s.step_ids[0]}" for s in run.specs[0] if len(s.step_ids) == 1
        )
        annotate(clew_candidates=len(refs))

        return refs

    @traced("clew.planner.request")
    def plan_request(
        self,
        request: str,
        state: ObservedState,
        *,
        trace: bool = False,
        ui_preferences: Sequence[str] | None = None,
        matching: Matching = "classic",
    ) -> Plan:
        """Try an entire authored request locally before calling an optional itemizer.

        An ambiguous match or a failed lookup in the current selection becomes
        one gap. An unrelated request can still go to the optional itemizer.
        A splitter cannot supply permission for an unverified host action.
        In classic mode, UI preferences use ranked search to compare alternative surfaces.
        Batch matching keeps the host's phrase and record checks with any UI preference.
        """
        self.check_matching(matching)
        annotate(clew_request=request, clew_matching=matching)

        if withdrawn(request):
            annotate(clew_cancelled=True)

            return Plan(
                (), (), 0.0, request=request, cancelled=True, matching=matching,
                ui_preferences=_preferences(ui_preferences),
                trace=self._empty_trace(()) if trace else None,
            )

        # A similarity score or an itemizer can lose the named owner. Only
        # complete phrases with checked records can authorize that request.
        owned = has_named_owner(request)
        phrases = self._phrase_index if owned else self._phrases
        checked = phrases if isinstance(phrases, CommandIndex) else None

        if phrases is not None and (
            owned or checked or matching != "classic" or not ui_preferences
        ):
            matches = phrases.match(
                request, state=state, rank=lambda text: self._rank_steps(text, state)
            )

            if owned and not matches:
                return replace(
                    self._local((), state, request, trace), matching=matching,
                    ui_preferences=_preferences(ui_preferences),
                )

            if matching != "classic":
                preferences = _preferences(ui_preferences)
                result = self._batch_phrases(request, state, trace, matching, matches, preferences)

                if preferences and result.trace is not None:
                    result.trace["ui_preferences"] = list(preferences)

                return replace(result, ui_preferences=preferences) if preferences else result

            if checked and ui_preferences and matches == ():
                options = self._phrase_options(
                    split_clauses(request), state, _preferences(ui_preferences),
                )

                if all(len(g) == 1 and not g[0].approximate for g in options):
                    matches = tuple(g[0] for g in options)

            if checked and matches is None and (unbound := checked.missing_selection(request)):
                return self._review_route(unbound, state, request, trace, ui_preferences)

            if checked and matches is None and (inspection := checked.named_read(request)):
                selection, read = inspection

                if self._needs_context((selection,), state):
                    start = self._review_route((selection,), state, request, trace, ui_preferences)

                    if not start.gaps:
                        gap = PlannedStep(
                            StepKind.GAP, StepRole.INTENT, read, (1,), pins=state.pins,
                        )

                        return replace(
                            start, intents=(selection.text, read), steps=(*start.steps, gap),
                        )

            if (
                checked and matches is None and self.itemizer is not None
                and (
                    all(_has_lines(step, request) for step in self._search_steps.values())
                    or checked.overlaps(request)
                )
            ):
                # An itemizer can drop a condition, scope or negation. A nearby
                # step must still explain the user's complete original words.
                # If every step requires this check, splitting can never add
                # an eligible step, even for completely unfamiliar wording.
                annotate(clew_unverified_request=True)

                return replace(
                    self._local((), state, request, trace),
                    ui_preferences=_preferences(ui_preferences),
                )

            if matches is not None or self.itemizer is None:
                local = self._local(matches or (), state, request, trace)

                if local.target_check and local.target_check.choice_required:
                    return replace(local, ui_preferences=_preferences(ui_preferences))

                if (
                    checked and matches and local.gaps and not owned
                    and self._needs_context(matches, state)
                ):
                    return self._review_route(matches, state, request, trace, ui_preferences)

                if (
                    not local.gaps
                    or not matches
                    or owned
                    or checked
                    or any(m.choice or isinstance(m, ShortSelection) for m in matches)
                    or self.itemizer is None
                    or phrases.in_scope(matches[0], state)
                ):
                    if ui_preferences:
                        return replace(local, ui_preferences=_preferences(ui_preferences))

                    return local
                # There is no parent selection yet. Let the configured
                # itemizer plan the missing context from the whole request.

        if matching != "classic":
            clauses = split_clauses(request)

            if not clauses:
                return replace(self._local((), state, request, trace), matching=matching)

            intents: Sequence[str] = clauses
        elif self.itemizer is None:
            if not ui_preferences:
                raise ValueError(
                    "plan_request needs an itemizer to split the request"
                )

            intents = (request,)
        else:
            with outside("clew.plugin.itemizer", clew_request=request):
                intents = self.itemizer.itemize(request)
                annotate(clew_intent_count=len(intents))

        result = self.plan(
            intents, state, trace=trace,
            ui_preferences=ui_preferences, matching=matching, request=request,
        )

        if checked and any(s.step and _has_lines(s.step, request) for s in result.steps):
            annotate(clew_unverified_request=True)

            return replace(
                self._local((), state, request, trace), ui_preferences=_preferences(ui_preferences),
            )

        return replace(result, request=request)

    def _needs_context(self, matches: tuple[PhraseMatch, ...], state: ObservedState) -> bool:
        """Distinguish a missing prerequisite from a failed lookup in a known parent."""
        if any(
            m.qualifier or m.choice or isinstance(m, (Inspection, ShortSelection)) for m in matches
        ):
            return False

        keys: list[StepKey] = []

        for match in matches:
            owner, _, name = match.ref.rpartition("/")
            keys.append((owner, name))

        steps = [self.lib.steps[key] for key in keys]
        first = steps[0]
        parent = selection_kind(first.requires)

        if parent and not selected_ids(state, parent):
            # Until a parent is selected, offer only a chain of selections.
            # In particular, never change data on an unverified record.
            return all(
                not match.approximate and not step.user_input and step.action_target is not None
                and len(step.results_in) == 1 and selection_kind(step.results_in) is not None
                and (not match.values or set(match.values) == {selection_kind(step.results_in)})
                for match, step in zip(matches, steps, strict=True)
            )

        if len(steps) != 2 or self.lib.followed(keys[0], keys[1]) != 1:
            return False

        last = steps[-1]

        # A result such as a completed job cannot yet be observed when
        # approving its submission. Keep the read behind the declared wait.
        return bool(
            not matches[0].approximate and not any(m.values for m in matches)
            and first.action and not first.results_in and not first.user_input
            and last.look and not last.action and not last.results_in
            and last.requires and not selection_kind(last.requires)
            and missing_facts(last.requires, observed_facts(state))
            and self._local(matches[:1], state, matches[0].text, False).path == [matches[0].ref]
        )

    def _review_route(
        self, matches: tuple[PhraseMatch, ...], state: ObservedState, request: str,
        trace: bool, ui_preferences: Sequence[str] | None,
    ) -> Plan:
        """Fill requirements for these exact steps. Never substitute a nearby scenario."""
        if any(
            m.choice or m.qualifier or isinstance(m, (Inspection, ShortSelection))
            or tuple(m.ref.rsplit("/", 1)) not in self._step_doc for m in matches
        ):
            return self._local((), state, request, trace)

        plan = self._plan(
            tuple(m.text for m in matches), state, trace=trace, request=request,
            ui_preferences=ui_preferences, requested=matches,
        )

        # A review cannot stand in for the missing parent. Require an actual
        # curated prerequisite before offering to select one of its records.
        if (
            not plan.steps or plan.steps[0].kind == StepKind.GAP
            or [s.ref for s in plan.steps if s.role == StepRole.MATCH] != [m.ref for m in matches]
        ):
            return self._local((), state, request, trace)

        bindings: dict[str, str] = {}

        for match in matches:
            for key, value in match.values.items():
                if bindings.setdefault(key, value) != value:
                    return self._local((), state, request, trace)

        return replace(plan, request=request, requires_review=True, bindings=bindings)

    def plan(
        self,
        intents: Sequence[str],
        state: ObservedState,
        *,
        trace: bool = False,
        previous: StepKey | None = None,
        rejections: Sequence[Rejection] = (),
        feedback: Feedback | None = None,
        ran: Iterable[str] = (),
        ui_preferences: Sequence[str] | None = None,
        matching: Matching = "classic",
        request: str = "",
    ) -> Plan:
        """Plan intent steps from the given observed state.

        ``ran`` are refs (``scenario/step-id``) of steps that already ran in this plan: one is
        not matched to a new intent again (that would do the work twice).

        ``rejections`` ban steps (see ``Rejection``). ``feedback`` goes to a ``GuidedJudge``.

        ``ui_preferences`` ranks relevant routes using their action and look targets.
        """
        return self._plan(
            intents, state, trace=trace, previous=previous, rejections=rejections,
            feedback=feedback, ran=ran, ui_preferences=ui_preferences, matching=matching,
            request=request,
        )

    @traced("clew.planner.plan")
    def _plan(
        self,
        intents: Sequence[str],
        state: ObservedState,
        *,
        trace: bool = False,
        query_vectors: npt.NDArray[np.float32] | None = None,
        previous: StepKey | None = None,
        rejections: Sequence[Rejection] = (),
        feedback: Feedback | None = None,
        locks: Sequence[_Lock] = (),
        ran: Iterable[str] = (),
        ui_preferences: Sequence[str] | None = None,
        matching: Matching = "classic",
        request: str = "",
        keep_authored_intents: bool = False,
        requested: tuple[PhraseMatch, ...] = (),
    ) -> Plan:
        """``plan`` plus what only clewkit supplies.

        ``locks`` are the accepted parts of an earlier plan (see ``replan``). ``query_vectors``
        (unit vectors, one row per intent) skips query embedding when the caller cached them.
        Without them, the index's embedder is used if available.
        """
        self.check_matching(matching)
        intents = tuple(intents)
        preferences = _preferences(ui_preferences)
        annotate(clew_intent_count=len(intents), clew_intents=" | ".join(intents))

        if preferences:
            annotate(clew_ui_preferences=" | ".join(preferences))

        index = self._phrases

        if isinstance(index, CommandIndex) and not locks:
            # Check the original text first. A caller's split may have already
            # lost the restriction, leaving a perfectly good but wrong match.
            source = split_clauses(request) if request else ()
            original_scoped = any(map(index.qualified, source))

            if original_scoped or any(map(index.qualified, intents)):
                parts = source if original_scoped else intents
                original = request or " then ".join(parts)
                scoped = index.match(
                    " then ".join(parts), state=state,
                    rank=lambda text: self._rank_steps(text, state),
                )
                blocked = set(ran) | {ban.ref for ban in rejections}

                if (
                    not scoped or len(scoped) != len(parts) or not any(m.qualifier for m in scoped)
                    or any(p.ref in blocked for m in scoped for p in phrase_components(m))
                ):
                    result = self._local((), state, original, trace, parts)
                elif matching == "classic":
                    result = self._local(scoped, state, original, trace, parts)
                else:
                    result = self._batch_phrases(
                        original, state, trace, matching, scoped, preferences,
                        intents=parts, feedback=feedback,
                    )

                return replace(
                    result, rejections=tuple(rejections), ui_preferences=preferences,
                    matching=matching,
                )

        config = self.config
        timing: dict[str, float] = {"query_embedding_ms": 0.0}
        meaning_note = None
        use_meaning = (
            "meaning" in config.categories and config.use_meaning and config.weights.meaning > 0
        )

        if not intents:
            result = Plan(intents, (), 0.0, self._empty_trace(intents) if trace else None)

            return replace(result, ui_preferences=preferences, matching=matching)

        # Kept explicit: array truthiness is ambiguous or content-based
        if use_meaning and query_vectors is None:  # colint: ignore[API-006]
            if self.index.embeddings is None:
                use_meaning, meaning_note = False, "index has no embeddings"
            else:
                t0 = time.perf_counter()

                with otel_span("clew.index.embed_queries", clew_query_count=len(intents)):
                    query_vectors = self.index.embed_queries(intents)

                timing["query_embedding_ms"] = (time.perf_counter() - t0) * 1000

                # Kept explicit: array truthiness is ambiguous or content-based
                if query_vectors is None:  # colint: ignore[API-006]
                    use_meaning, meaning_note = False, "embedding model unavailable"
        elif use_meaning and self.index.embeddings is None:
            use_meaning, meaning_note = False, "index has no embeddings"

        if not use_meaning:
            query_vectors = None
            meaning_note = meaning_note or "disabled by config"

        t0 = time.perf_counter()
        run = _Run(
            self, intents, state, query_vectors, trace, rejections, feedback, locks, ran,
            ui_preferences=preferences, keep_authored_intents=keep_authored_intents,
            requested=requested,
        )

        if matching == "classic":
            result = run.search(previous)

            if len(intents) == 1 and not locks and not rejections and not feedback:
                result = self._check_selection(result, state, request or intents[0])
        else:
            result = run.batch_search(previous, matching, request or " then ".join(intents))

        result = replace(result, rejections=tuple(rejections), ui_preferences=preferences)
        timing["ranking_ms"] = (time.perf_counter() - t0) * 1000
        annotate(clew_plan_steps=len(result.steps), clew_plan_gaps=len(result.gaps))

        if result.trace is not None:
            result.trace["timing"] = timing
            result.trace["meaning"] = {"enabled": use_meaning, "note": meaning_note}

        return result

    def _check_selection(self, plan: Plan, state: ObservedState, request: str) -> Plan:
        """Recover a literal name only after ranking has chosen a single selection."""
        if len(plan.steps) != 1 or plan.typed_values or plan.bindings or plan.unsafe_samples:
            return plan

        planned = plan.steps[0]
        step = planned.step

        if step is None or step.user_input or not (kind := selection_kind(step.results_in)):
            return plan

        if (
            kind in self.text_slots or slots_of(step) != {kind}
            or step.results_in != {Fact.of("selected", **{kind: f"<{kind}>"})}
        ):
            return plan

        match = ranked_selection(planned.ref, step, kind, request)

        if match is None:
            return plan

        if match.values and self.resolve_phrase:
            route = _PhraseRoute(self, state)

            if route.add(0, match, self.resolve_phrase, final=True) and len(route.steps) == 1:
                checked = route.steps[0]
                bound = replace(
                    planned, step=checked.step, facts=checked.facts, guard=checked.guard
                )

                return replace(plan, steps=(bound,), bindings=route.bindings)

            if route.target_check and route.target_check.choice_required:
                gap = PlannedStep(
                    StepKind.GAP, StepRole.INTENT, request, (0,), pins=state.pins,
                )

                return replace(
                    plan, steps=(gap,), handoff_reason=route.failure,
                    target_check=route.target_check, score=self.config.gap_score,
                )

        return replace(plan, unsafe_samples=frozenset({kind}))

    @traced("clew.planner.replan")
    def replan(
        self,
        plan: Plan,
        rejected: Iterable[int],
        state: ObservedState,
        *,
        note: str = "",
        trace: bool = False,
        ran: Iterable[str] = (),
        revised_intents: Sequence[str] | None = None,
        require_guidance: bool = False,
        ui_preferences: Sequence[str] | None = None,
        completed: frozenset[int] = frozenset(),
        matching: Matching = "classic",
        fresh: bool = False,
    ) -> Plan:
        """Another try at ``plan`` after the user marked steps bad.

        ``rejected`` are indexes into ``plan.steps``. Parts of the plan the user did not reject
        stay as they are. Each rejected curated step is banned for the intents it served in this
        request (the ban rides on the returned plan, so repeated retries add up) and its place is
        planned again. A rejected free-AI gap is simply planned again. ``note`` is the user's
        free text: a ``GuidedItemizer`` may split the request differently with it, and a
        ``GuidedJudge`` may use it to break ties. Without those, only the bans apply.
        ``revised_intents`` overrides the guided split with the host's complete interpretation.
        With ``require_guidance``, raise if the note needs interpretation or this route cannot
        retain the accepted steps.
        A replacement ``ui_preferences`` list reopens unfinished steps for route selection.
        With ``fresh``, use the earlier plan for interpreting the correction and
        then plan from live state without the earlier plan's locks or bans.
        ``completed`` identifies processed steps whose unchanged intents can carry into a revision.
        """
        self.check_matching(matching)
        bad = sorted(set(rejected))

        if bad and not 0 <= bad[0] <= bad[-1] < len(plan.steps):
            raise IndexError(f"plan has {len(plan.steps)} steps; cannot reject step index {bad}")

        retargeted = False

        # Kept explicit: empty is not None
        if (
            not fresh and matching == "classic" and ui_preferences is None  # colint: ignore[API-006]  # noqa: E501
        ):
            correction = revised_intents

            if correction is None:
                correction = self._owner_correction(plan, note, bad)

            if correction is not None:
                affected = self._retargeted_steps(plan, correction, bad)

                if affected is not None:
                    revised_intents, bad, retargeted = correction, affected, True

        bans = list(plan.rejections)
        described: list[str] = []

        for i in bad:
            planned = plan.steps[i]
            described.append(_describe(planned))

            if planned.step is not None:
                served = dict.fromkeys(plan.intents[k] for k in planned.intent_indices)
                scenario, _, step_id = planned.ref.rpartition("/")
                key = scenario, step_id

                # A copy would bring the same step straight back.
                for copy in sorted(self._settled.copies.get(key, {key})):
                    bans.append(Rejection("/".join(copy), tuple(served)))

        ran = frozenset(ran)
        unlocked = set(bad)
        preferences = (
            plan.ui_preferences if ui_preferences is None else _preferences(ui_preferences)
        )
        preferences_changed = preferences != plan.ui_preferences

        if not fresh and preferences_changed and any(s.pending for s in plan.steps):
            raise RevisionNeedsGuidance("Resolve the choice before changing the plan's UI.")

        if preferences_changed:
            unlocked.update(i for i, step in enumerate(plan.steps) if step.ref not in ran)

        accepted = [
            step for i, step in enumerate(plan.steps) if i not in unlocked and step.step is not None
        ]
        feedback = Feedback(note, tuple(described), tuple(map(_describe, accepted)))
        annotate(clew_rejected=len(bad), clew_note=note)

        if (
            plan.requires_review and bad and matching == "classic" and not fresh
            # Kept explicit: empty is not None
            and not note.strip() and revised_intents is None  # colint: ignore[API-006]
            and not preferences_changed
        ):
            # A tick rejects one proposed step. Splitting the original text
            # again can merge its intents and lose an accepted prerequisite.
            return self._revise_phrases(
                plan, state, plan.intents, unlocked, tuple(bans), trace, completed,
                matching, feedback, preferences,
            )

        intents = plan.intents

        if revised_intents is not None:  # colint: ignore[API-006] - empty is not None
            if isinstance(revised_intents, str) or any(
                not isinstance(text, str) or not text.strip() for text in revised_intents
            ):
                raise ValueError("revised_intents must be a list of non-empty strings")

            intents = tuple(text.strip() for text in revised_intents)
        elif (
            matching == "classic" and (note or described) and plan.request
            and isinstance(self.itemizer, GuidedItemizer)
            and not any(map(has_named_owner, plan.intents))
            and not (
                isinstance(self._phrases, CommandIndex)
                and any(map(self._phrases.qualified, plan.intents))
            )
        ):
            try:
                with outside("clew.plugin.itemizer_guided", clew_request=plan.request):
                    intents = tuple(self.itemizer.itemize_guided(plan.request, intents, feedback))
            except Exception as error:
                if not require_guidance:
                    raise

                raise RevisionNeedsGuidance(
                    "ClewKit could not interpret the correction."
                ) from error

        if fresh:
            # A correction to a denied plan can also be a complete new task.
            direct_request = (
                note.strip() if revised_intents is None and intents == plan.intents else ""
            )
            request = direct_request or " then ".join(intents)
            result = self.plan_request(
                request, state, trace=trace, ui_preferences=preferences, matching=matching,
            )

            if direct_request and require_guidance and (not result.steps or result.gaps):
                raise RevisionNeedsGuidance("Describe the complete task for the new plan.")

            return result

        if (
            require_guidance
            and note.strip()
            and revised_intents is None  # colint: ignore[API-006] - empty is not None
            and ui_preferences is None  # colint: ignore[API-006] - empty is not None
            and intents == plan.intents
            and (matching == "classic" or not bad)
        ):
            raise RevisionNeedsGuidance("ClewKit needs more detail to apply the correction.")

        phrase_plan = any("phrase" in s.scores for s in plan.steps)
        retry_gap = matching != "classic" and all(s.step is None for s in plan.steps)
        # A presentation preference is never permission to discard the owner.
        owned = any(map(has_named_owner, intents)) or (
            isinstance(self._phrases, CommandIndex) and any(map(self._phrases.qualified, intents))
        )

        if owned or (
            self._phrases is not None and (phrase_plan or retry_gap)
            and (not preferences_changed or matching != "classic")
        ):
            if retry_gap and revised_intents is None:  # colint: ignore[API-006] - empty is not None
                intents = split_clauses(plan.request)

            result = self._revise_phrases(
                plan, state, intents, set(bad) if owned else unlocked, tuple(bans),
                trace, completed, matching, feedback, preferences,
                retargeted=retargeted,
            )

            return replace(result, ui_preferences=preferences)

        if new_text := tuple(dict.fromkeys(text for text in intents if text not in plan.intents)):
            bans = [
                replace(ban, intents=tuple(dict.fromkeys((*ban.intents, *new_text))))
                if ban.intents else ban
                for ban in bans
            ]

        lock_plan = self._with_step_units(plan) if phrase_plan else plan

        result = self._plan(
            intents,
            state,
            trace=trace,
            rejections=tuple(bans),
            feedback=feedback,
            locks=_locks(lock_plan, unlocked),
            ran=ran,
            ui_preferences=preferences,
            matching=matching,
            request=plan.request,
            keep_authored_intents=intents != plan.intents and (
                all(step.role is StepRole.INTENT for step in plan.steps)
                or (not preferences_changed and any(
                    plan.steps[i].role is StepRole.INTENT for i in bad
                ))
            ),
        )

        if matching != "classic" and any(g.role == StepRole.INTENT for g in result.gaps):
            raise RevisionNeedsGuidance("The judge could not verify a complete revision.")

        if intents != plan.intents or require_guidance:
            # The splitter can reword intents, which may invalidate the planner's text-based locks.
            # Check the actual route before accepting a revision.
            revised = iter(result.path)

            for i, step in enumerate(plan.steps):
                if (
                    i not in unlocked and step.step is not None and step.ref not in ran
                    and step.ref not in revised
                ):
                    raise RevisionNeedsGuidance(
                        f"ClewKit could not keep accepted step {i + 1} ({step.ref}) in order."
                    )

        return replace(
            result,
            request=plan.request,
            rejections=tuple(bans),
            bindings={
                k: v for k, v in plan.bindings.items() if result.typed_values.get(k, v) == v
            },
            deferred_slots=plan.deferred_slots,
        )

    def _with_step_units(self, plan: Plan) -> Plan:
        """Give each curated step its own document as its unit.

        A verified prerequisite shares its owner's unit. A separate document lets a
        completed step be retained when its owner changes.
        """
        return replace(plan, steps=tuple(map(self._with_step_unit, plan.steps)))

    def _with_step_unit(self, step: PlannedStep) -> PlannedStep:
        """Set a curated step's unit to its own document, if the index has one."""
        if step.scenario is None or step.step is None:
            return step

        doc = self._step_doc.get((step.scenario, step.step.id))

        return step if doc is None else replace(step, unit=self.index.docs[doc].id)

    def _owner_correction(
        self, plan: Plan, note: str, rejected: list[int],
    ) -> tuple[str, ...] | None:
        """Interpret a correction that names a replacement record."""
        correction = re.fullmatch(
            r"(?:actually,?\s+)?(?:use|i (?:want|wanted)) ([\w-]+)(?:,\s+not ([\w-]+))?[.!]?",
            note.strip(),
            re.IGNORECASE,
        )

        if correction is None:
            return None

        new, old = correction.groups()

        if old is not None:
            old_word = re.compile(rf"(?<![\w-]){re.escape(old)}(?![\w-])", re.IGNORECASE)
            indices = {i for i, intent in enumerate(plan.intents) if old_word.search(intent)}
        else:
            indices = {i for step in rejected for i in plan.steps[step].intent_indices}

        if len(indices) != 1:
            return None

        index, = indices
        original = plan.intents[index]
        before = self._phrase_index.match(original, split=False)

        if not before or not isinstance(first := before[0], Inspection) or first.record is None:
            return None

        scenario, _, step_id = first.record.ref.rpartition("/")
        kind = selection_kind(self.lib.steps[scenario, step_id].results_in)

        if kind is None or not (record := first.record.values.get(kind)):
            return None

        if new.casefold() == record.casefold() or (
            old is not None and old.casefold() != record.casefold()
        ):
            return None

        word = re.compile(rf"(?<![\w-]){re.escape(record)}(?![\w-])", re.IGNORECASE)

        if len(word.findall(original)) != 1:
            return None

        updated = word.sub(new, original)

        return (*plan.intents[:index], updated, *plan.intents[index + 1 :])

    def _retargeted_steps(
        self, plan: Plan, intents: Sequence[str], rejected: list[int],
    ) -> list[int] | None:
        """Reopen the dependent actions when only their verified owner changes."""
        if isinstance(intents, str) or len(intents) != len(plan.intents):
            return None

        changed = [i for i, (old, new) in enumerate(zip(plan.intents, intents, strict=True))
                   if old != new]

        if len(changed) != 1:
            return None

        index, = changed
        updated = intents[index]

        if not isinstance(updated, str):
            return None

        before = self._phrase_index.match(plan.intents[index], split=False)
        after = self._phrase_index.match(updated, split=False)

        if not before or not after:
            return None

        first, second = before[0], after[0]

        if (
            not isinstance(first, Inspection) or first.record is None
            or not isinstance(second, Inspection) or second.record is None
            or first.ref != second.ref or first.record.ref != second.record.ref
            or first.child != second.child or first.qualifier != second.qualifier
            or first.values != second.values
        ):
            return None

        scenario, _, step_id = first.record.ref.rpartition("/")
        kind = selection_kind(self.lib.steps[scenario, step_id].results_in)

        if kind is None or not (new := second.record.values.get(kind)):
            return None

        if new == first.record.values.get(kind) or (
            second.record.values != {**first.record.values, kind: new}
        ):
            return None

        affected = [
            i for i, step in enumerate(plan.steps)
            if step.intent_indices == (index,) and step.ref in {first.ref, first.record.ref}
        ]

        if not affected or not set(rejected).issubset(affected):
            return None

        return affected

    def _revise_phrases(
        self,
        plan: Plan,
        state: ObservedState,
        intents: tuple[str, ...],
        rejected: set[int],
        bans: tuple[Rejection, ...],
        trace: bool,
        completed: frozenset[int],
        matching: Matching,
        feedback: Feedback,
        preferences: tuple[str, ...],
        *,
        retargeted: bool = False,
    ) -> Plan:
        """Preserve verified values and selection guards across a review."""
        phrases = self._phrase_index

        if any(s.pending for s in plan.steps) and rejected and intents == plan.intents:
            raise RevisionNeedsGuidance("Resolve the choice before rejecting a step.")

        if intents == plan.intents and matching == "classic":
            if not rejected:
                return replace(plan, matching=matching, batch_called=False)

            revised = tuple(
                PlannedStep(
                    StepKind.GAP,
                    StepRole.INTENT,
                    step.intent,
                    step.intent_indices,
                    pins=state.pins,
                    scores={"phrase": 0.0},
                )
                if i in rejected
                else step
                for i, step in enumerate(plan.steps)
            )

            return replace(
                plan, steps=revised, rejections=bans, trace=None, score=self.config.gap_score,
                matching=matching, batch_called=False,
            )

        parts = [phrases.match(text, split=False) for text in intents]
        matches = tuple(m for part in parts if part for m in part)

        if any(part is None for part in parts):
            # A later clause may refer to an earlier one, or need the same
            # checked keyword search that found it in the original request.
            matches = phrases.match(
                " then ".join(intents), state=state, rank=lambda q: self._rank_steps(q, state)
            ) or ()

        if not intents:
            raise RevisionNeedsGuidance("The revised request needs verified steps.")

        # Keep the verified choices for unchanged, fully processed leading intents.
        paired_intents = zip(plan.intents, intents, strict=False)
        unchanged = next(
            (i for i, (old, new) in enumerate(paired_intents) if old != new),
            min(len(plan.intents), len(intents)),
        )
        retained = completed - rejected
        cutoff = min(
            (min(step.intent_indices) for i, step in enumerate(plan.steps) if i not in retained),
            default=unchanged,
        )
        cutoff = min(unchanged, cutoff)
        history = tuple(step for step in plan.steps if max(step.intent_indices) < cutoff)

        if cutoff == len(intents):
            return replace(plan, intents=intents, steps=history, rejections=bans, trace=None,
                           matching=matching, batch_called=False)

        if (
            history and len(matches) == len(intents)
            and phrases._reference(matches[cutoff - 1], matches[cutoff].text.split())
        ):
            # A reference to an accepted selection keeps its verified record, even if the
            # user has since looked at another record. The new step retains the normal guard.
            selection = {
                kind: value for step in history for fact in step.facts if fact.name == "selected"
                for kind, value in fact.args if value != WILDCARD
            }
            facts = frozenset(
                fact for fact in state.facts
                if fact.name != "selected" or all(kind not in selection for kind, _ in fact.args)
            )
            state = replace(state, selection={**state.selection, **selection}, facts=facts)

        if matching == "classic":
            if len(matches) != len(intents):
                raise RevisionNeedsGuidance("The revised request needs verified steps.")

            result = self._local(matches[cutoff:], state, plan.request, trace, intents[cutoff:])
        else:
            result = self._batch_phrases(
                plan.request, state, trace, matching,
                matches[cutoff:] if len(matches) == len(intents) else (), preferences,
                intents=intents[cutoff:], feedback=feedback,
                banned=frozenset(b.ref for b in bans),
            )

        if retargeted:
            # Reuse a selection action for the replacement record. The rejected
            # action remains banned for the original wording and its repairs.
            blocked = any(
                s.ref == ban.ref and (
                    not ban.intents
                    or any(result.intents[i] in ban.intents for i in s.intent_indices)
                )
                for s in result.steps for ban in bans
            )
        else:
            blocked = any(s.ref == ban.ref for s in result.steps for ban in bans)

        if result.gaps or blocked:
            raise RevisionNeedsGuidance("The revised request needs a different verified step.")

        if retargeted:
            # An owner change can leave a completed container selection in
            # place. Keep it in the card when the route can use it as-is.
            prerequisites = []
            ready = observed_facts(state)
            planned_refs = frozenset(result.path)

            for i, step in enumerate(plan.steps):
                if max(step.intent_indices) < cutoff:
                    continue

                if (
                    i not in retained or step.intent_indices != (cutoff,)
                    or step.role is not StepRole.FILL
                ):
                    break

                if (
                    step.ref not in planned_refs and step.facts
                    and not missing_facts(step.facts, ready)
                ):
                    prerequisites.append(replace(step, intent_indices=(0,)))

            if prerequisites:
                result = replace(result, steps=(*prerequisites, *result.steps), trace=None)

        if any(s.pending for s in plan.steps) and any(s.pending for s in result.steps):
            supplied = {**plan.bindings, **plan.pending_values}

            if supplied:
                kept = self.bind_choice(result, state, supplied, allow_partial=True)

                if kept is None:
                    raise RevisionNeedsGuidance("The supplied record no longer fits the revision.")

                result = kept

        if history:
            replacements = tuple(
                replace(step, intent_indices=tuple(i + cutoff for i in step.intent_indices))
                for step in result.steps
            )
            result = replace(
                result, intents=intents, steps=(*history, *replacements), trace=None,
                bindings={**plan.bindings, **result.bindings},
            )

        remaining = iter(result.steps)

        for i, step in enumerate(plan.steps):
            if i in rejected or step.step is None:
                continue

            if not any(
                s.ref == step.ref
                and s.step == step.step
                and s.guard == step.guard
                and s.answer == step.answer
                for s in remaining
            ):
                raise RevisionNeedsGuidance("A retained step would change its target or order.")

        return replace(result, rejections=bans)

    @traced("clew.planner.bind_choice")
    def bind_choice(
        self,
        plan: Plan,
        state: ObservedState,
        values: Mapping[str, str],
        *,
        allow_partial: bool = False,
    ) -> Plan | None:
        """Check the reviewed selections. During review a user can fill either field first."""
        # A refusal is a result of verifying the selection against the plan.
        if not plan.steps or not all(s.pending for s in plan.steps):  # colint: ignore[API-001]
            return None

        if any(
            not isinstance(v, str) or not v.strip() or v == WILDCARD
            or any(c in v for c in "<>\n\r")
            for v in values.values()
        ):
            return None

        if any(values.get(k, v) != v for k, v in plan.bindings.items()):
            return None

        supplied = plan.pending_values

        if not allow_partial and any(values.get(k, v) != v for k, v in supplied.items()):
            return None

        bound = {**plan.bindings, **supplied, **values}
        guard = dict(plan.steps[0].guard)

        for kind, value in guard.items():
            ids = selected_ids(state, kind)

            # A user or legacy fill() may already have selected a previously
            # absent parent. It must equal the answer being verified.
            if value is None and ids and kind in bound:
                guard[kind] = value = bound[kind]

            if ids != ({value} if value is not None else set()):
                return None

        if allow_partial and plan.steps[0].role == StepRole.FILL:
            parent, child, *rest = plan.steps

            if not (parent.pending and child.pending):
                raise RuntimeError("A fill and the step after it must both be pending.")

            name = child.pending.choice or next(iter(supplied), None)
            owner = next((k for k, v in guard.items() if v is None), None)

            if owner and name and bound.keys() == {name}:
                # A child supplied first is still unverified. Keep it in the
                # pending match, never in verified bindings. Only the parent
                # may now be chosen by the host.
                parent = replace(parent, pending=replace(parent.pending, choice=owner))
                child = replace(child, pending=replace(child.pending, choice=None, values=bound))

                return replace(plan, steps=(parent, child, *rest))

        route = _PhraseRoute(self, state)

        for i, step in enumerate(plan.steps):
            match = step.pending

            if match is None:
                raise RuntimeError("A plan step has no pending match.")

            # Only the reviewed selections have placeholders. Preserve the original
            # phrase for the host, even when the user's expression was abbreviated.
            captures = {
                key: bound[key]
                for token in match.phrase.split()
                if is_slot(token) and (key := token[1:-1]) in bound
            }

            if match.choice and match.choice not in captures:
                if allow_partial and i == 1 and bound and route.bindings == bound:
                    # Keep every step pending. Recheck the parent as well when
                    # the child arrives, even if the library changed meanwhile.
                    return replace(plan, bindings=bound)

                return None

            if not captures and step.role == StepRole.FILL:
                return None

            concrete = replace(match, values=captures, choice=None)

            if not route.add(
                step.intent_indices[0], concrete, self.resolve_phrase,
                final=i == len(plan.steps) - 1,
            ):
                return None

            if len(route.steps) != i + 1 or route.steps[-1].ref != step.ref:
                return None

            concrete_step = route.steps[-1]
            route.steps[-1] = replace(
                concrete_step,
                role=step.role,
                guard={**(guard if i == 0 else step.guard), **concrete_step.guard},
            )

        if any(route.bindings.get(k) != v for k, v in bound.items()):
            return None

        annotate(clew_choice_steps=len(route.steps))

        return replace(plan, steps=tuple(route.steps), bindings=route.bindings)

    @traced("clew.planner.phrases")
    def _local(
        self,
        matches: Sequence[PhraseMatch],
        state: ObservedState,
        request: str,
        trace: bool,
        intents: tuple[str, ...] = (),
    ) -> Plan:
        route = _PhraseRoute(self, state)

        if any(m.choice for m in matches):
            complete = (
                not any(isinstance(m, Inspection) for m in matches) and route.delegate(matches)
            )
        else:
            complete = bool(matches) and all(
                route.add(
                    i, part, self.resolve_phrase,
                    final=i == len(matches) - 1 and part is match,
                )
                for i, match in enumerate(matches)
                for part in phrase_components(match)
            )

        if complete:
            intents = intents or tuple(m.text for m in matches)
            steps = tuple(route.steps)
            score = 1.0
        else:
            # Direct matching is atomic. Never execute the prefix of a refused request.
            intents = intents or (request,)
            steps = (
                PlannedStep(
                    StepKind.GAP,
                    StepRole.INTENT,
                    request or " then ".join(intents),
                    tuple(range(len(intents))),
                    pins=state.pins,
                ),
            )
            score = self.config.gap_score

        detail = self._empty_trace(intents) if trace else None

        if detail is not None:
            detail["judge_calls"] = 0
            detail["chosen"] = {
                "path": [s.ref for s in steps],
                "score": score,
                "segments": [
                    {
                        "unit": s.unit or "gap",
                        "start": s.intent_indices[0],
                        "span": len(s.intent_indices),
                        "fused": score,
                    }
                    for s in steps
                ],
            }

        reason = None

        if not complete:
            reason = route.failure if matches else "unverified_request"
            annotate(clew_verification_failure=reason)

        annotate(clew_plan_steps=len(steps), clew_complete=complete)

        return Plan(
            intents,
            steps,
            score,
            detail,
            request,
            bindings=route.bindings if complete else {},
            target_check=route.target_check,
            deferred_slots=frozenset(route.deferred_slots) if complete else frozenset(),
            requires_review=complete and any(m.approximate for m in matches),
            handoff_reason=reason,
            _pin_block=route.block,
        )

    def _empty_trace(self, intents: tuple[str, ...]) -> RankingTrace:
        return {
            "version": TRACE_VERSION,
            "intents": list(intents),
            "expansions": [],
            "retrieval": [],
        }


class _PhraseRoute:
    """Validate an entire matched route against the same facts and pins as ranked plans."""

    def __init__(self, planner: Planner, state: ObservedState) -> None:
        self.planner = planner
        self.lib = planner.lib.under(state.pins)
        self.state = state
        self.steps: list[PlannedStep] = []
        self.bindings: dict[str, str] = {}
        self._current_bindings: dict[str, str] = {}
        self._varying_slots: set[str] = set()
        self.target_check: TargetCheck | None = None
        self.deferred_slots: set[str] = set()
        self.failure = "unverified_route"
        self.block: PinBlock | None = None

    def delegate(self, matches: Sequence[PhraseMatch]) -> bool:
        """Propose one selection and its read-only consequences without guessing a value."""
        first = matches[0]
        slot = first.choice
        index = self.planner._phrases

        if not slot or not index or not self.planner.resolve_phrase:
            return False

        scenario, _, name = first.ref.rpartition("/")
        pick = self.lib.steps[scenario, name]
        guard: dict[str, str | None] = {}
        parent = None

        for requirement in pick.requires:
            if requirement.name != "selected":
                if missing_facts([requirement], observed_facts(self.state)):
                    return False

                continue

            for kind, value in requirement.args:
                ids = selected_ids(self.state, kind)

                if ids:
                    if len(ids) != 1 or WILDCARD in ids:
                        return False

                    guard[kind] = record = next(iter(ids))

                    if is_slot(value):
                        self.bindings[value[1:-1]] = record
                    elif value != WILDCARD and value != record:
                        return False
                else:
                    if parent or value != f"<{kind}>":
                        return False

                    parent = index.selection(kind, scenario)

                    if not parent or not self.lib.scenarios[scenario].visibility.allows(
                        Feature.FILL
                    ):
                        return False

                    guard[kind] = None

        if parent:
            key = parent.ref.rsplit("/", 1)
            template = self.lib.steps[key[0], key[1]]

            if missing_facts(template.requires, observed_facts(self.state)):
                return False

        ordered = ([parent] if parent else []) + list(matches)
        view = Screen(self.state.visible, self.state.collapsed)
        subject = slot

        for i, match in enumerate(ordered):
            owner, _, sid = match.ref.rpartition("/")
            step = self.lib.steps[owner, sid]

            if match is not parent and match is not first:
                # The next action must select a child of the preceding record
                # or inspect it. A delegated selection never authorizes a write.
                if (
                    match.choice or match.values or match.qualifier or match._names_record()
                    or not selection_only(step) or slots_of(step)
                    or step.requires != {Fact.of("selected", **{subject: WILDCARD})}
                ):
                    return False

                if step.results_in:
                    result = next(iter(step.results_in))
                    subject = result.args[0][0]
                elif i != len(ordered) - 1:
                    return False

            lib = self.lib
            changes = screen_changes(view, step, lib.targets[owner, sid], frozenset())
            self.block = _blocking_pin(
                match.ref, step, changes, self.state.pins, lib, self.planner.config
            )

            if self.block:
                self.failure = "blocked_by_pin"

                return False

            self.steps.append(
                PlannedStep(
                    StepKind.GUIDED, StepRole.FILL if match is parent else StepRole.MATCH,
                    match.text, (max(0, i - int(parent is not None)),),
                    owner, step, step.results_in,
                    self.state.pins, "step:" + match.ref, {"phrase": 1.0},
                    guard=guard if i == 0 else {}, pending=match,
                )
            )
            view = view.apply(changes)

        return True

    def add(
        self, i: int, match: PhraseMatch, resolve: PhraseResolver | None, *, final: bool
    ) -> bool:
        checked: PhraseResolution | None = PhraseResolution()

        if resolve:
            # A bare number could already be a distinct record. A host
            # accepting both spellings must ask for an explicit selection.
            if isinstance(match, ShortSelection):
                with outside("clew.plugin.resolve_phrase", clew_step=match.ref):
                    literal = resolve(match.literal, self.state)
                    annotate(clew_resolved=literal is not None)

                if literal is not None:
                    return self._refuse_target(match.literal, literal)

            with outside("clew.plugin.resolve_phrase", clew_step=match.ref):
                checked = resolve(match, self.state)
                annotate(clew_resolved=checked is not None)

        if (
            not checked or checked.display_choices or checked.qualifier != match.qualifier
            or any(checked.bindings.get(k) != v for k, v in match.values.items())
        ):
            return self._refuse_target(match, checked)

        if checked.answer is not None and not final:
            return False

        if match.qualifier:
            # A row is also a binding. Replace any stale value the caller
            # supplied as context, even when the template has no slot for it.
            scenario, _, name = match.ref.rpartition("/")
            template = self.lib.steps[scenario, name]
            kind = selection_kind(template.results_in)

            if not kind or not template.action_target or not selection_only(template):
                return False

            element, relative = template.action_target.element_address
            row = checked.selections.get(kind)

            if (
                not element or not relative or not row or row in {relative, WILDCARD}
                or row.strip() != row or any(c in row for c in "[]<>/\r\n")
                or checked.bindings.get(kind, row) != row
            ):
                return False

            checked = replace(checked, bindings={**checked.bindings, kind: row})

        if len(checked.before) > self.planner.config.max_fill_depth:
            return False

        conflicts = {
            name for name, value in checked.bindings.items()
            if name in self._current_bindings and self._current_bindings[name] != value
        }
        repeated = any(previous.ref == match.ref for previous in self.steps)

        if conflicts:
            if not repeated or not self._can_reselect(match, checked, conflicts):
                return False
        elif repeated and not self._new_owner(match, checked):
            return False

        if any(not v or v == WILDCARD or "<" in v or ">" in v for v in checked.bindings.values()):
            return False

        self._current_bindings.update(checked.bindings)
        self._varying_slots.update(conflicts)
        # The steps have their own resolved targets. A value that changes along
        # the route must not be exposed as a single plan-wide binding.
        self.bindings = {
            k: v for k, v in self._current_bindings.items() if k not in self._varying_slots
        }
        self.deferred_slots.update(checked.deferred_slots)

        if self.deferred_slots & self._current_bindings.keys():
            return False

        start = len(self.steps)

        for ref in checked.before:
            if ref == match.ref or any(previous.ref == ref for previous in self.steps):
                return False

            if not self._append(i, match, ref, checked):
                return False

        if not self._append(i, match, match.ref, checked):
            return False

        # A prerequisite must actually supply something a later step needs.
        needed: set[Fact] = set()

        for planned in reversed(self.steps[start:]):
            if planned.step is None:
                raise RuntimeError("A matched route entry has no step.")

            step = planned.step

            if planned.role == StepRole.FILL and not any(
                want.matches(result) for want in needed for result in step.results_in
            ):
                return False

            needed.update(step.requires)

        return True

    def _refuse_target(self, match: PhraseMatch, checked: PhraseResolution | None) -> bool:
        """Keep diagnostics without allowing any part of the refused route to execute."""
        scenario, _, name = match.ref.rpartition("/")
        self.failure = "unverified_target"
        self.target_check = failed_check(
            self.lib.steps[scenario, name], match, self.state, checked, self.planner.text_slots,
        )

        return False

    def _new_owner(self, match: PhraseMatch, checked: PhraseResolution) -> bool:
        """Repeat a child selection or look only after selecting a different owner."""
        if (
            match.values or match.approximate or match._names_record()
            or checked.before or checked.deferred_slots or checked.bindings
        ):
            return False

        scenario, _, step_id = match.ref.rpartition("/")
        step = self.lib.steps[scenario, step_id]
        owner = selection_kind(step.requires)

        if (
            not owner or not selection_only(step)
            or step.requires != {Fact.of("selected", **{owner: WILDCARD})}
            or selection_kind(self.steps[-1].facts) != owner
        ):
            return False

        ids = selected_ids(self.state, owner)

        if len(ids) != 1 or WILDCARD in ids:
            return False

        previous = [s for s in self.steps if s.ref == match.ref]

        if any(owner not in s.guard or s.guard[owner] in ids for s in previous):
            return False

        if not step.results_in:
            return True

        child = selection_kind(step.results_in)

        if not child or not (value := checked.selections.get(child)):
            return False

        result = Fact.of("selected", **{child: value})

        return all(result not in s.facts for s in previous)

    def _can_reselect(
        self, match: PhraseMatch, checked: PhraseResolution, conflicts: set[str]
    ) -> bool:
        """Repeat a pure selection when the host resolved a different, explicitly named record."""
        if len(conflicts) != 1 or match.approximate or checked.before or checked.deferred_slots:
            return False

        name = next(iter(conflicts))
        step = self.lib.steps[_step_key(match.ref)]

        return (
            name in match.values and name in checked.selections and not step.user_input
            and step.results_in == {Fact.of("selected", **{name: f"<{name}>"})}
        )

    def _append(self, i: int, match: PhraseMatch, ref: str, checked: PhraseResolution) -> bool:
        scenario, _, name = ref.rpartition("/")
        key = scenario, name
        lib, state = self.lib, self.state
        template = lib.steps.get(key)

        if template is None:
            return False

        unbound = slots_of(template) - self._current_bindings.keys()
        generated = {slot for p in self.steps if p.step for slot in p.step.output_slots}

        if unbound - self.deferred_slots - generated - template.output_slots:
            return False

        step = replace(
            bind_step(template, {**self._current_bindings, **{s: f"<{s}>" for s in unbound}}),
            slots=unbound,
        )
        primary = ref == match.ref

        if not primary and not lib.scenarios[scenario].visibility.allows(Feature.FILL):
            return False

        if primary and match.qualifier:
            # Never leave the generic relative key on a scoped selection.
            # Match the actual row in both the action and the observed result.
            kind = selection_kind(step.results_in)

            if not (kind and step.action_target):
                raise RuntimeError(
                    "A scoped selection needs a selection kind and an action target."
                )

            element, _ = step.action_target.element_address
            target = replace(step.action_target, element=f"{element}[{checked.selections[kind]}]")
            step = replace(
                step,
                action_target=target,
                action=match.text,
                action_tip=None,
                explanation_target=target
                if step.explanation_target == step.action_target
                else step.explanation_target,
            )

        answer = checked.answer if primary else None

        if answer is not None and (
            not step.look or step.action or step.action_target or step.user_input
        ):
            return False

        # A wildcard result (e.g. selecting the newest row) needs the actual
        # destination. Otherwise the tracker could skip it for any current row.
        step = replace(
            step,
            results_in=frozenset(
                Fact(
                    "selected",
                    tuple(
                        (k, checked.selections.get(k, v) if v == WILDCARD else v)
                        for k, v in fact.args
                    ),
                )
                if fact.name == "selected"
                else fact
                for fact in step.results_in
            ),
        )
        facts = observed_facts(state)

        if missing_facts(step.requires, facts):
            return False

        guard = dict(checked.guard) if primary else {}

        for fact in step.requires:
            if fact.name == "selected":
                for kind, _ in fact.args:
                    ids = selected_ids(state, kind)

                    if len(ids) != 1 or WILDCARD in ids:
                        return False

                    guard.setdefault(kind, next(iter(ids)))

        if any(
            selected_ids(state, k) != ({v} if v is not None else set()) for k, v in guard.items()
        ):
            return False

        screen = Screen(state.visible, state.collapsed)
        changes = screen_changes(
            screen, step, lib.targets[key], frozenset(pin.target.widget for pin in state.pins)
        )
        self.block = _blocking_pin(ref, step, changes, state.pins, lib, self.planner.config)

        if self.block:
            self.failure = "blocked_by_pin"

            return False

        self.steps.append(
            PlannedStep(
                StepKind.GUIDED,
                StepRole.MATCH if primary else StepRole.FILL,
                match.text,
                (i,),
                scenario,
                step,
                step.results_in,
                state.pins,
                "step:" + match.ref,
                {"phrase": 1.0, "fused": 1.0},
                answer=answer,
                # Recheck declared facts and repair them after a screen change. Keep
                # explicit host guards, which can encode stronger constraints.
                guard=(dict(checked.guard) if primary else {}) if checked.deferred_slots else guard,
            )
        )
        view = screen.apply(changes)
        selected = dict(state.selection)
        updated = {
            k: checked.selections.get(k, v)
            for f in step.results_in
            if f.name == "selected"
            for k, v in f.args
        }

        if updated:
            if WILDCARD in updated.values() and not checked.deferred_slots:
                return False

            # Keep required parents and any selections the host confirmed survive
            # the action. A changed parent cannot authorize using a stale child.
            keep = guard.keys() | (checked.preserve_selections if primary else frozenset())
            selected = {k: v for k, v in selected.items() if k in keep}
            selected.update(updated)
            facts = frozenset(
                f
                for f in facts
                if f.name != "selected" or all(k in keep and k not in updated for k, _ in f.args)
            )

        self.state = replace(
            state,
            visible=view.visible,
            collapsed=view.collapsed,
            selection=selected,
            facts=facts | step.results_in,
        )

        return True


class _Run:
    """One planning run: precomputed retrieval for the intents, then the beam search."""

    def __init__(
        self,
        planner: Planner,
        intents: tuple[str, ...],
        state: ObservedState,
        query_vectors: npt.NDArray[np.float32] | None,
        trace: bool,
        rejections: Sequence[Rejection] = (),
        feedback: Feedback | None = None,
        locks: Sequence[_Lock] = (),
        ran: Iterable[str] = (),
        ui_preferences: tuple[str, ...] = (),
        keep_authored_intents: bool = False,
        requested: tuple[PhraseMatch, ...] = (),
    ) -> None:
        self.ran = frozenset((s, k) for s, _, k in (ref.rpartition("/") for ref in ran))
        # ref -> intents it may not serve; None means every intent.
        self.banned: dict[str, set[str] | None] = {}

        for rejection in rejections:
            if not rejection.intents:
                self.banned[rejection.ref] = None
            elif (texts := self.banned.get(rejection.ref, set())) is not None:
                self.banned[rejection.ref] = texts | set(rejection.intents)

        self.rejections = tuple(rejections)
        self.feedback = feedback
        self.locks = tuple(locks)
        self.p = planner
        self.cfg = planner.config
        self.lib = planner.lib.under(state.pins)
        self.surface_scores = _surface_scores(ui_preferences)
        self.intents = intents
        self.authored: dict[int, PhraseMatch] = dict(enumerate(requested))
        self._other_records: dict[tuple[StepKey, int], bool] = {}

        if keep_authored_intents and planner._phrases is not None:
            # A revised clause can match one authored command even when the whole
            # route needs ranked search to fill missing prerequisites.
            for i, intent in enumerate(intents):
                matches = planner._phrases.match(intent, split=False)

                if matches and not matches[0].choice:
                    key = _step_key(matches[0].ref)

                    if key in planner._step_doc and not self._rejected(key, i):
                        self.authored[i] = matches[0]

        self.state = state
        self.pins = state.pins
        self.pinned = frozenset(pin.target.widget for pin in state.pins)
        self.meaning = query_vectors is not None
        self.trace: RankingTrace | None = None

        if trace:
            trace_data: RankingTrace = {
                "version": TRACE_VERSION,
                "intents": list(intents),
                "config": self.cfg.to_dict(),
                "index": {
                    "format_version": planner.index.manifest.get("format_version"),
                    "model": planner.index.model_name,
                },
                "state": {
                    "visible": sorted(state.visible),
                    "collapsed": sorted(state.collapsed),
                    "facts": sorted(str(f) for f in observed_facts(state)),
                    "pins": [
                        {"target": str(pin.target), "scope": pin.scope.value}
                        for pin in sorted(state.pins, key=lambda p: (str(p.target), p.scope))
                    ],
                },
                "retrieval": [],
                "expansions": [],
            }
            self.trace = trace_data

            if ui_preferences:
                self.trace["ui_preferences"] = list(ui_preferences)

        self.judge_calls = 0
        self.judge_cache: dict[_JudgeKey, list[int]] = {}
        self._matching: Matching = "classic"
        self._options: dict[int, list[_Template]] = {}
        self._answers: dict[int, _Template] | None = None
        self._retrieve(query_vectors)

    def _ui_preference(self, keys: Iterable[StepKey]) -> float:
        scores = [
            _step_preference(self.lib.steps[key], self.p.ui_surfaces, self.surface_scores)
            for key in keys
        ]

        return sum(scores) / max(len(scores), 1)

    # ------------------------------------------------------------------ retrieval

    def _retrieve(self, query_vectors: npt.NDArray[np.float32] | None) -> None:
        cfg, index = self.cfg, self.p.index
        kw = np.vstack([index.keyword_scores(q) for q in self.intents])
        best = kw.max(axis=1, keepdims=True)
        kw_norm = np.divide(kw, best, out=np.zeros_like(kw), where=best > 0)
        coverage = np.vstack([index.keyword_coverage(q, kw[i]) for i, q in enumerate(self.intents)])
        accepted = (kw >= cfg.min_keyword) & (coverage >= cfg.min_coverage)
        sem: npt.NDArray[np.float32] | None = None
        sem_norm: npt.NDArray[np.float32] | None = None

        # Kept explicit: array truthiness is ambiguous or content-based
        if query_vectors is not None:  # colint: ignore[API-006]
            sem = index.meaning_scores(query_vectors)
            sem_norm = np.clip((sem - cfg.meaning_floor) / (1 - cfg.meaning_floor), 0.0, 1.0)
            accepted |= sem >= cfg.min_meaning
            w_kw = cfg.weights.keyword if "keyword" in cfg.categories else 0
            w_sem = cfg.weights.meaning
            strength = (w_kw * kw_norm + w_sem * sem_norm) / ((w_kw + w_sem) or 1.0)
        else:
            strength = kw_norm

        accepted &= self.p._usable
        self.kw, self.kw_norm, self.sem, self.sem_norm = kw, kw_norm, sem, sem_norm
        self.coverage = coverage
        self.accepted, self.strength = accepted, strength

        n = len(self.intents)
        docs = index.docs
        specs: list[list[_Spec]] = [[] for _ in range(n)]
        seen: dict[tuple[str, tuple[str, ...], int, int], _Spec] = {}

        def add(spec: _Spec) -> None:
            key = (spec.scenario, spec.step_ids, spec.start, spec.span)

            if key not in seen or seen[key].strength < spec.strength:
                seen[key] = spec

        for i in range(n):
            for level in ("step", "chunk", "scenario"):
                candidates = np.flatnonzero(accepted[i] & (self.p._level == level))
                scores = strength[i, candidates]

                if self.surface_scores and cfg.weights.ui_preference > 0:
                    preference = np.array([
                        self._ui_preference((docs[d].scenario, s) for s in docs[d].step_ids)
                        for d in candidates
                    ])
                    scores = scores + cfg.weights.ui_preference * preference

                top = candidates[np.argsort(-scores, kind="stable")]
                chosen: set[tuple[Step, ...]] = set()

                for d in top:
                    doc = docs[d]
                    template = self.lib.template(doc.scenario, doc.step_ids)

                    if template not in chosen and len(chosen) == cfg.retrieve_top_k:
                        continue

                    chosen.add(template)
                    add(self._spec(i, 1, int(d), None, [int(d)]))

            if self.trace is not None:
                self._trace_retrieval(i)

        # Multi-intent segments: chunks/scenarios whose steps match consecutive intents in order.
        for d, doc in enumerate(docs):
            if doc.level == "step" or not self.p._usable[d] or len(doc.step_ids) < 2:
                continue

            step_docs = [self.p._step_doc[(doc.scenario, s)] for s in doc.step_ids]

            for start in range(n - 1):
                for span in range(2, min(cfg.max_span, len(step_docs), n - start) + 1):
                    found = self._align(start, span, step_docs)

                    if found is None:
                        break  # a longer span can't align either

                    aligned, used = found
                    add(self._spec(start, span, d, aligned, used))

        for spec in sorted(seen.values(), key=lambda s: (-s.strength, s.doc, s.span)):
            specs[spec.start].append(spec)

        if isinstance(self.p._phrases, CommandIndex) and not self.authored:
            # A complete field, selection or change rules out competing actions
            # at every level. A whole scenario can otherwise add a contradictory
            # write to the preceding selection, even before reaching the judge.
            for i, intent in enumerate(self.intents):
                refs = {f"{s.scenario}/{s.step_ids[0]}" for s in specs[i] if len(s.step_ids) == 1}

                if match := self.p._phrases.outcome(intent, refs):
                    scenario, _, step = match.ref.rpartition("/")

                    if (scenario, step) in self.p._step_doc:
                        self.authored[i] = match

        if self.authored:
            for i, choices in enumerate(specs):
                if i in self.authored:
                    scenario, _, step = self.authored[i].ref.rpartition("/")
                    doc = self.p._step_doc[scenario, step]
                    specs[i] = [self._spec(i, 1, doc, None, [doc])]
                else:
                    specs[i] = [
                        spec for spec in choices
                        if self.authored.keys().isdisjoint(range(i, i + spec.span))
                    ]

        self.specs = specs

    def _align(
        self, start: int, span: int, step_docs: list[int]
    ) -> tuple[dict[int, int], list[int]] | None:
        """Best strictly increasing assignment of intents start.. to unit steps (DP)."""
        m = len(step_docs)
        neg = -1.0
        # best[j][pos] = best total for the first j intents with intent j-1 at step pos.
        best = [[neg] * m for _ in range(span)]
        back = [[-1] * m for _ in range(span)]

        for j in range(span):
            i = start + j

            for pos in range(j, m):
                d = step_docs[pos]

                if not self.accepted[i, d]:
                    continue

                gain = float(self.strength[i, d])

                if j == 0:
                    best[j][pos] = gain

                    continue

                prev = max(range(pos), key=lambda q: best[j - 1][q], default=-1)

                if prev >= 0 and best[j - 1][prev] > neg:
                    best[j][pos] = best[j - 1][prev] + gain
                    back[j][pos] = prev

        last = max(range(m), key=lambda q: best[span - 1][q])

        if best[span - 1][last] <= neg:
            return None

        positions = [last]

        for j in range(span - 1, 0, -1):
            positions.append(back[j][positions[-1]])

        positions.reverse()
        aligned = {pos: start + j for j, pos in enumerate(positions)}

        return aligned, [step_docs[pos] for pos in positions]

    def _spec(
        self,
        start: int,
        span: int,
        doc_index: int,
        aligned: Mapping[int, int] | None,
        match_docs: list[int],
    ) -> _Spec:
        doc = self.p.index.docs[doc_index]
        pairs = _row_documents(start, span, match_docs)
        sem_raw = sem_norm = None

        if self.sem is not None and self.sem_norm is not None:
            sem_raw = tuple(float(self.sem[i, d]) for i, d in pairs)
            sem_norm = tuple(float(self.sem_norm[i, d]) for i, d in pairs)

        return _Spec(
            doc=doc.id,
            level=doc.level,
            scenario=doc.scenario,
            step_ids=doc.step_ids,
            start=start,
            span=span,
            aligned=aligned,
            match_docs=tuple(self.p.index.docs[d].id for _, d in pairs),
            kw_raw=tuple(float(self.kw[i, d]) for i, d in pairs),
            coverage=tuple(float(self.coverage[i, d]) for i, d in pairs),
            kw_norm=tuple(float(self.kw_norm[i, d]) for i, d in pairs),
            sem_raw=sem_raw,
            sem_norm=sem_norm,
            strength=float(np.mean([self.strength[i, d] for i, d in pairs])),
        )

    def _trace_retrieval(self, i: int) -> None:
        if self.trace is None:
            raise RuntimeError("Tracing retrieval needs a trace to write to.")

        order = np.argsort(-self.strength[i], kind="stable")[:12]
        self.trace["retrieval"].append(
            {
                "intent": self.intents[i],
                "best_keyword": float(self.kw[i].max()),
                "accepted": int(self.accepted[i].sum()),
                "top": [
                    {
                        "doc": self.p.index.docs[d].id,
                        "keyword": float(self.kw[i, d]),
                        "coverage": float(self.coverage[i, d]),
                        "meaning": float(self.sem[i, d]) if self.sem is not None else None,
                        "accepted": bool(self.accepted[i, d]),
                    }
                    for d in order
                ],
            }
        )

    # ------------------------------------------------------------------ search

    def batch_search(
        self, previous: StepKey | None, matching: Matching, request: str
    ) -> Plan:
        """Find ties across the search first. Replay with exactly one set of answers."""
        self._matching = matching
        result = self.search(previous)
        declined = False

        if self._options:
            questions = tuple(
                JudgeQuestion(
                    " then ".join(self.intents[pos : pos + max(n for n, _ in options)]),
                    tuple(steps for _, steps in options),
                )
                for pos, options in self._options.items()
            )
            batch = JudgeBatch(request, questions, self.feedback)
            answers = self.p._ask_batch(batch)
            self.judge_calls = 1

            if answers is None:
                declined = True
            else:
                self._answers = {
                    pos: self._options[pos][i]
                    for pos, i in zip(self._options, answers, strict=True)
                }

                if self.trace is not None:
                    self.trace["expansions"].clear()

                result = self.search(previous)

        if declined or any(g.role == StepRole.INTENT for g in result.gaps):
            # A later unsupported clause invalidates the entire route, including its prefix.
            block = result._pin_block if not declined else None
            result = self.p._local((), self.state, request, self.trace is not None, self.intents)

            if block:
                result = replace(result, handoff_reason="blocked_by_pin", _pin_block=block)

        if result.trace is not None:
            result.trace["judge_calls"] = self.judge_calls

        return replace(result, matching=matching, batch_called=bool(self.judge_calls))

    def search(self, previous: StepKey | None = None) -> Plan:
        best = self._prune(self._frontier(previous)[-1])[0]
        plan = self._to_plan(best)

        if self.trace is not None:
            self.trace["chosen"] = {
                "path": plan.path,
                "score": best.score,
                "segments": [
                    {
                        "unit": seg.spec.doc if seg.spec else "gap",
                        "start": seg.start,
                        "span": seg.span,
                        "fused": seg.fused,
                    }
                    for seg in best.segments
                ],
            }
            self.trace["judge_calls"] = self.judge_calls

            return replace(plan, trace=self.trace)

        return plan

    # wanna-split: ignore[WS201]  # the whole beam search is this helper
    def _frontier(self, previous: StepKey | None) -> list[list[_Beam]]:
        """Extend the best partial plans one intent at a time, grouped by intents covered."""
        n = len(self.intents)
        start = _Beam(
            0.0,
            0,
            observed_facts(self.state),
            Screen(self.state.visible, self.state.collapsed),
            previous,
        )
        frontier: list[list[_Beam]] = [[] for _ in range(n + 1)]
        frontier[0].append(start)

        for position in range(n):
            beams = self._prune(frontier[position])

            for beam in beams:
                for child in self._expand(beam):
                    frontier[child.covered].append(child)

        return frontier

    def _prune(self, beams: list[_Beam]) -> list[_Beam]:
        """Keep the best ``beam_width`` beams, one per distinct future (same state, same prev)."""
        ordered = sorted(beams, key=lambda b: (-b.score, self._beam_key(b)))
        kept: list[_Beam] = []
        signatures = set()

        for beam in ordered:
            signature = (beam.facts, beam.screen, beam.prev)

            if signature in signatures:
                continue

            signatures.add(signature)
            kept.append(beam)

            if len(kept) == self.cfg.beam_width:
                break

        return kept

    def _beam_key(self, beam: _Beam) -> str:
        return "|".join(beam.refs())

    def _expand(self, beam: _Beam) -> list[_Beam]:
        cfg = self.cfg
        position = beam.covered
        specs, lock = self._specs_under_lock(position)
        evaluations = [self._evaluate(spec, beam, held=lock is not None) for spec in specs]
        valid = [e for e in evaluations if not e.pinned]
        block = self._check_alternatives(evaluations) if self.pins else None

        if block:
            valid = [e for e in valid if not e.goal_mismatch]

        self._score(valid)

        valid.sort(key=lambda e: (-e.fused, e.spec.doc, e.spec.span))

        if lock is None or self._matching == "classic":
            self._maybe_judge(position, valid)

        children = [
            _Beam(
                beam.score + e.fused * e.spec.span,
                position + e.spec.span,
                e.facts,
                e.screen,
                e.prev,
                (
                    *beam.segments,
                    _Segment(
                        position,
                        e.spec.span,
                        e.fused,
                        e.items,
                        e.spec,
                        {**e.values, "fused": e.fused},
                    ),
                ),
            )
            for e in valid
        ]
        gap = _Segment(
            position, 1, cfg.gap_score, (_Item(StepRole.INTENT, position),),
            block=block if not valid else None,
        )

        # An accepted step that still works is never swapped for a gap.
        if lock is None or not valid:
            children.append(
                _Beam(
                    beam.score + cfg.gap_score,
                    position + 1,
                    beam.facts,
                    beam.screen,
                    beam.prev,
                    (*beam.segments, gap),
                )
            )

        if self.trace is not None:
            self._trace_expansion(beam, position, evaluations)

        return children

    def _specs_under_lock(self, position: int) -> tuple[list[_Spec], _Lock | None]:
        """Narrow the candidates to a locked unit. Drop the lock if that unit is gone."""
        specs = self.specs[position]
        lock = self._lock_at(position)

        if lock is None:
            return specs, None

        if lock.retained:
            retained = self._retained_spec(position, lock)
            held = [retained] if retained is not None else []
        else:
            held = [s for s in specs if s.doc == lock.doc and s.span == lock.span]

        return held or specs, lock if held else None

    def _score(self, valid: list[_Evaluation]) -> None:
        """Fill in each candidate's factor values, ranks, adjustments and fused score."""
        cfg = self.cfg
        active = [f for f in cfg.categories if f != "meaning" or self.meaning]

        if self.surface_scores:
            active.append("ui_preference")

        for e in valid:
            spec = e.spec

            if "keyword" in active:
                e.values["keyword"] = float(np.mean(spec.kw_norm))

            if "ui" in active:
                e.values["ui"] = 1.0 / (1.0 + (e.changes / max(e.steps, 1)) / cfg.ui_scale)

            if "followed" in active:
                e.values["followed"] = float(np.mean(e.transitions)) if e.transitions else 0.0

            if e.extra is not None:
                e.values.update(e.extra.scores(e.steps))

            if self.meaning and spec.sem_norm is not None:
                e.values["meaning"] = float(np.mean(spec.sem_norm))

            if self.surface_scores:
                e.values["ui_preference"] = self._ui_preference(
                    item.step for item in e.items if item.step is not None
                )

        bases, ranks = fuse(
            [e.values for e in valid],
            active,
            cfg,
            templates=[e.spec.template_key(self.lib) for e in valid],
        )

        for e, base, rank in zip(valid, bases, ranks, strict=True):
            e.base, e.ranks = base, rank
            e.adjust = {
                "span": cfg.span_bonus * (e.spec.span - 1),
                "extra_steps": -cfg.extra_step_penalty * max(0, len(e.spec.step_ids) - e.spec.span),
                "fills": -cfg.fill_penalty * len(e.fills),
                "requirement_gaps": -cfg.requirement_gap_penalty * len(e.gaps),
                "repeats": -cfg.repeat_penalty * e.repeats,
            }

            if levels := self.p._settled.levels:
                e.adjust["priority"] = _PRIORITY_BONUS * float(
                    np.mean([levels[e.spec.scenario, s] for s in e.spec.step_ids])
                )

            e.fused = base + sum(e.adjust.values())

    def _check_alternatives(self, evaluations: list[_Evaluation]) -> PinBlock | None:
        """Preserve the strongest retrieved goal when a lock removes it before rank fusion.

        A rejected step or record mismatch can never establish which goal a pin blocked.
        Compare the final matched action, never a shared prerequisite or a repair step.
        """
        eligible = [e for e in evaluations if e.spec.span == 1 and (e.block or not e.pinned)]

        if not eligible:
            return None

        best = max(eligible, key=lambda e: e.spec.strength)

        if not best.block:
            return None

        goal = self.lib.steps[best.spec.scenario, best.spec.step_ids[-1]]

        for alternative in evaluations:
            if alternative.pinned:
                continue

            # A multi-intent unit cannot escape the check by matching a later action.
            matched = [
                item.step for item in alternative.items
                if item.role == StepRole.MATCH and item.intent == best.spec.start
                and item.step is not None
            ]

            if not matched:
                alternative.goal_mismatch = True

                continue

            step = self.lib.steps[matched[-1]]

            if goal.results_in:
                alternative.goal_mismatch = step.results_in != goal.results_in
            else:
                alternative.goal_mismatch = (
                    not (goal.action or goal.look)
                    or (step.action, step.look, step.results_in)
                    != (goal.action, goal.look, goal.results_in)
                )

        return best.block

    def _maybe_judge(self, position: int, ranked: list[_Evaluation]) -> None:
        cfg = self.cfg

        if not ranked:
            return

        if self._answers is not None and position in self._answers:
            template = self._answers[position]
            ranked[:] = [e for e in ranked if e.spec.template_key(self.lib) == template]

            for e in ranked:
                e.judge_rank = 0

            return

        if self._matching == "classic" and (
            self.p.judge is None
            or cfg.weights.judge <= 0
        ):
            return

        if self._matching != "ai" and (
            len(ranked) < 2 or ranked[0].fused - ranked[1].fused > cfg.judge_margin
        ):
            return

        top = ranked[0].fused
        choices: dict[tuple[int, tuple[Step, ...]], list[_Evaluation]] = {}

        for e in ranked:
            if top - e.fused > cfg.judge_margin:
                break

            template = e.spec.template_key(self.lib)

            if template in choices:
                choices[template].append(e)
            elif len(choices) < cfg.judge_top_k:
                choices[template] = [e]

        if len(choices) < 2 and self._matching != "ai":
            return

        if self._matching != "classic":
            if self._answers is None:
                # Different paths can encounter the same tie. Ask once per position and
                # preserve the strongest path's order even if another path ranks it differently.
                options = self._options.setdefault(position, [])

                for template in choices:
                    if template not in options and len(options) < cfg.judge_top_k:
                        options.append(template)
            else:
                # A different earlier choice exposed a new tie. Never silently decide it.
                ranked.clear()

            return

        if self.p.judge is None:
            raise RuntimeError("Breaking a tie needs a judge.")

        occurrences = list(choices.values())
        group = [copies[0] for copies in occurrences]
        key = (position, tuple((e.spec.doc, e.spec.span) for e in group))
        order = self.judge_cache.get(key)

        if order is None:
            if self.judge_calls >= cfg.max_judge_calls:
                return

            self.judge_calls += 1
            answer = self._ask_judge(ranked[0].spec, group)

            order = [i for i in dict.fromkeys(answer) if 0 <= i < len(group)]
            order += [i for i in range(len(group)) if i not in order]
            self.judge_cache[key] = order

        last = len(group) - 1

        for rank, i in enumerate(order):
            for e in occurrences[i]:
                e.judge_rank = rank
                e.fused += cfg.weights.judge * (last - rank) / last

        ranked.sort(key=lambda e: (-e.fused, e.spec.doc, e.spec.span))

    def _ask_judge(self, best: _Spec, group: list[_Evaluation]) -> Sequence[int]:
        """Ask the judge to order the tied runs, passing the user's correction if it can."""
        if self.p.judge is None:
            raise RuntimeError("Breaking a tie needs a judge.")

        intent = " then ".join(self.intents[best.start : best.start + best.span])
        runs = [[self.lib.steps[(e.spec.scenario, s)] for s in e.spec.step_ids] for e in group]
        guided = self.feedback is not None and isinstance(self.p.judge, GuidedJudge)

        with outside(
            "clew.plugin.judge",
            clew_intent=intent,
            clew_candidate_count=len(runs),
            clew_guided=guided,
        ):
            if guided and self.feedback is not None and isinstance(self.p.judge, GuidedJudge):
                return self.p.judge.judge_guided(intent, runs, self.feedback)

            return self.p.judge.judge(intent, runs)

    # ------------------------------------------------------------------ evaluation

    def _evaluate(self, spec: _Spec, beam: _Beam, held: bool = False) -> _Evaluation:
        lib, cfg = self.lib, self.cfg
        e = _Evaluation(spec)

        if self.p._experimental:
            e.extra = _ExtraScores(cfg)

            if "selection_continuity" in cfg.categories:
                e.extra.selections = self._beam_selections(beam)

        facts, screen, prev = beam.facts, beam.screen, beam.prev
        items: list[_Item] = []
        done = beam.done
        intent = spec.start
        dropped = 0

        for pos, step_id in enumerate(spec.step_ids):
            key = (spec.scenario, step_id)
            step = lib.steps[key]

            if spec.aligned is not None and pos in spec.aligned:
                intent = spec.aligned[pos]

            single = len(spec.step_ids) == 1 or (spec.aligned is not None and pos in spec.aligned)

            if key in self.ran and not held:  # it already ran: never do the work twice
                if single:
                    e.pinned = [f"{step_id}: already ran in this plan"]

                    return e

                dropped += 1

                continue

            if self._rejected(key, intent, tag_along=not single):
                if single:  # the step an intent was matched to is the bad one: pick another match
                    e.pinned = [f"{step_id}: rejected by the user"]

                    return e

                dropped += 1  # a step that only came along: drop it, keep the rest of the unit

                continue

            # A supporting step belongs to the whole match, including the names later in it.
            if self._other_record(key, intent if single else spec.start + spec.span - 1):
                e.pinned = [f"{step_id}: written for a different record than the user named"]

                return e

            again = bool(self.authored) and single and key in done and self._for_another(
                beam, key, intent
            )
            authored = self.authored.get(intent)

            if authored and authored.values and authored.ref == f"{key[0]}/{key[1]}" and any(
                fact.name == "selected" for fact in step.results_in
            ):
                # A new explicit record can invalidate previously selected children.
                required = {
                    kind for f in step.requires if f.name == "selected" for kind, _ in f.args
                }
                facts = frozenset(
                    f for f in facts
                    if f.name != "selected" or all(k in required for k, _ in f.args)
                )

            missing = missing_facts(step.requires, facts)

            if e.extra is not None and "prerequisite_readiness" in cfg.categories:
                for fact in step.requires:
                    if fact.name not in cfg.async_facts:
                        e.extra.required += 1
                        e.extra.ready += int(fact not in missing)

            if missing:
                chain = self._fill(missing, facts, screen, cfg.max_fill_depth, intent)

                if chain is not None:
                    for fill_key in chain:
                        fill = lib.steps[fill_key]
                        changes = screen_changes(screen, fill, lib.targets[fill_key], self.pinned)

                        if e.extra is not None:
                            e.extra.observe(fill, changes)

                        screen = screen.apply(changes)
                        facts = facts | fill.results_in
                        e.changes += len(changes)
                        e.fills.append(f"{fill_key[0]}/{fill_key[1]}")
                        items.append(_Item(StepRole.FILL, intent, fill_key, fill.results_in))
                        prev = fill_key
                else:
                    items.append(_Item(StepRole.REQUIREMENT, intent, None, missing))
                    e.gaps.extend(sorted(str(f) for f in missing))
                    facts = facts | missing

            changes = screen_changes(screen, step, lib.targets[key], self.pinned)
            reasons = pin_violations(
                self._bind_authored(step, intent),
                changes, self.pins, lib.content_widgets, cfg.pin_content_facts,
            )

            if reasons:
                e.block = _blocking_pin(
                    f"{spec.scenario}/{step_id}", self._bind_authored(step, intent),
                    changes, self.pins, lib, cfg,
                )
                e.pinned = [f"{step_id}: {r}" for r in reasons]

                return e

            e.changes += len(changes)
            e.steps += 1

            if e.extra is not None:
                e.extra.observe(step, changes)

                if prev is not None and (prev, key) in self.p._chunk_pairs:
                    e.extra.consecutive += 1

            screen = screen.apply(changes)
            facts = facts | step.results_in

            if "followed" in cfg.categories:
                e.transitions.append(lib.followed(prev, key))

            if key in done and not again:
                e.repeats += 1

            prev = key
            matched = spec.aligned is None or pos in spec.aligned
            role = StepRole.MATCH if matched else StepRole.CONTEXT
            items.append(_Item(role, intent, key, step.results_in))

        if dropped == len(spec.step_ids):
            e.pinned = ["every step of this match was rejected by the user"]

            return e

        e.items, e.facts, e.screen, e.prev = tuple(items), facts, screen, prev

        return e

    def _beam_selections(self, beam: _Beam) -> dict[str, str]:
        """Return what is selected after the beam's steps.

        Beam facts accumulate, so replay selection results in order and let the latest win.
        """
        selected = _selections(observed_facts(self.state))

        for segment in beam.segments:
            for item in segment.items:
                selected.update(_selections(item.facts))

        return selected

    def _samples(self, key: StepKey) -> dict[str, str]:
        """The sample value of each slot in the step that has one."""
        examples = self.lib.scenarios[key[0]].examples
        row = examples[0] if examples else {}

        return {slot: row[slot] for slot in sorted(slots_of(self.lib.steps[key])) if slot in row}

    def _other_record(self, key: StepKey, intent: int) -> bool:
        """The step acts on a fixed record, or needs one now, that is not the one the user named."""
        if (known := self._other_records.get((key, intent))) is not None:
            return known

        before, after = self.intents[: intent + 1], self.intents[intent + 1 :]
        result = any(
            contradicts(name, kind, before, after)
            for name, kind in fixed_names(self.lib.steps[key])
        ) or any(
            not typed_names(before, sample, slot) and typed_names(after, sample, slot)
            for slot, sample in self._samples(key).items() if slot not in self.p.text_slots
        )
        self._other_records[key, intent] = result

        return result

    def _use_typed_names(self, plan: Plan) -> Plan:
        """Fill slots from the user's words.

        The plan holds one shared value per slot, so a slot that changes along the route is filled
        inside each step.
        """
        found: list[dict[str, tuple[str, ...]]] = []
        unsafe: set[str] = set()

        for planned in plan.steps:
            names: dict[str, tuple[str, ...]] = {}

            if planned.step is not None and planned.scenario is not None:
                before = self.intents[: max(planned.intent_indices) + 1]
                open_slots = slots_of(planned.step)

                for slot, sample in self._samples((planned.scenario, planned.step.id)).items():
                    if slot not in open_slots:
                        continue

                    if slot in self.p.text_slots:
                        unsafe.add(slot)  # never write sample text on the user's behalf

                        continue

                    names[slot] = typed_names(before, sample, slot)

                    if len(names[slot]) > 1 or contradicts(sample, slot, before):
                        unsafe.add(slot)

            found.append(names)

        values: dict[str, set[str]] = {}

        for names in found:
            for slot, typed in names.items():
                values.setdefault(slot, set()).update(typed)

        steps = _bind_own_names(plan.steps, found, values)

        return replace(
            plan, steps=tuple(steps), unsafe_samples=frozenset(unsafe),
            typed_values={slot: next(iter(v)) for slot, v in values.items() if len(v) == 1},
        )

    def _for_another(self, beam: _Beam, key: StepKey, intent: int) -> bool:
        """The user named another record since this step last ran, so it is not a duplicate."""
        last = max(i.intent for seg in beam.segments for i in seg.items if i.step == key)

        return self._authored_values(last) != self._authored_values(intent)

    def _authored_values(self, upto: int) -> dict[str, str]:
        values: dict[str, str] = {}

        for position, match in self.authored.items():
            if position > upto:
                break

            values.update(match.values)

        return values

    def _bind_authored(self, step: Step, intent: int) -> Step:
        """Carry captured values forward to the steps that depend on that selection."""
        if not self.authored:
            return step

        captures = self._authored_values(intent)
        slots = slots_of(step)
        unbound = slots - captures.keys()

        if unbound == slots:
            return step

        values = {slot: captures.get(slot, f"<{slot}>") for slot in slots}

        return replace(bind_step(step, values), slots=unbound)

    def _rejected(self, key: StepKey, intent: int, *, tag_along: bool = False) -> bool:
        """The user rejected this step for this intent (or for the whole request).

        A tag-along step (it comes with a matched scenario or chunk, but no intent picked it) is
        refused when it was rejected for any intent: the user already said they do not want it.
        """
        ref = f"{key[0]}/{key[1]}"

        if tag_along:
            return ref in self.banned

        texts = self.banned.get(ref, set())

        return texts is None or self.intents[intent] in texts

    def _lock_at(self, position: int) -> _Lock | None:
        """An accepted unit that still starts at these intents."""
        for lock in self.locks:
            if self.intents[position : position + lock.span] == lock.intents:
                return lock

        return None

    def _retained_spec(self, position: int, lock: _Lock) -> _Spec | None:
        """Evaluate the accepted portion of an original unit at its unchanged intent."""
        members = lock.retained
        matched = {i: position for i, step in enumerate(members) if step.role is StepRole.MATCH}
        anchor = members[next(iter(matched))]

        if not (anchor.scenario is not None and anchor.step is not None):
            raise RuntimeError("The retained step has no scenario or step ID.")

        step_ids = tuple(step.step.id for step in members if step.step is not None)

        if any((anchor.scenario, step_id) not in self.p._step_doc for step_id in step_ids):
            return None

        doc = self.p._step_doc[(anchor.scenario, anchor.step.id)]
        spec = self._spec(position, 1, doc, matched, [doc])

        return replace(spec, doc=lock.doc, step_ids=step_ids)

    def _fill(
        self,
        missing: frozenset[Fact],
        facts: frozenset[Fact],
        screen: Screen,
        depth: int,
        intent: int,
    ) -> list[StepKey] | None:
        """Curated steps (in order) whose *results in* supply ``missing``, or None."""
        return curated_fill(
            self.lib,
            missing,
            facts,
            screen,
            self.pins,
            depth=depth,
            content_facts=self.cfg.pin_content_facts,
            exclude=banned_keys(self.rejections, self.intents[intent]) | frozenset(
                key for key in self.lib.steps if self._other_record(key, intent)
            ),
        )

    # ------------------------------------------------------------------ output

    def _to_plan(self, beam: _Beam) -> Plan:
        steps = self._planned_steps(beam)
        n = len(self.intents)
        block = next((seg.block for seg in beam.segments if seg.block), None)

        return self._use_typed_names(
            Plan(
                self.intents, tuple(steps), beam.score / n if n else 0.0,
                handoff_reason="blocked_by_pin" if block else None, _pin_block=block,
            )
        )

    def _planned_steps(self, beam: _Beam) -> list[PlannedStep]:
        """Turn the beam's segments into plan steps, merging adjacent unmatched intents."""
        steps: list[PlannedStep] = []
        pins = frozenset(self.pins)

        for seg in beam.segments:
            for item in seg.items:
                text = self.intents[item.intent]

                if item.role is StepRole.INTENT:
                    previous = steps[-1] if steps else None

                    if previous is not None and previous.role is StepRole.INTENT:
                        steps[-1] = PlannedStep(
                            StepKind.GAP,
                            StepRole.INTENT,
                            f"{previous.intent} then {text}",
                            (*previous.intent_indices, item.intent),
                            pins=pins,
                        )
                    else:
                        steps.append(
                            PlannedStep(
                                StepKind.GAP, StepRole.INTENT, text, (item.intent,), pins=pins
                            )
                        )
                elif item.role is StepRole.REQUIREMENT:
                    steps.append(
                        PlannedStep(
                            StepKind.GAP,
                            StepRole.REQUIREMENT,
                            text,
                            (item.intent,),
                            facts=item.facts,
                            pins=pins,
                            unit=seg.spec.doc if seg.spec else None,
                        )
                    )
                else:
                    if not (item.step is not None and seg.spec is not None):
                        raise RuntimeError("A guided segment has no step or spec.")

                    covered = tuple(range(seg.start, seg.start + seg.span))
                    step = self._bind_authored(self.lib.steps[item.step], item.intent)
                    steps.append(
                        PlannedStep(
                            StepKind.GUIDED,
                            item.role,
                            text,
                            (item.intent,) if item.role is not StepRole.CONTEXT else covered,
                            scenario=item.step[0],
                            step=step,
                            facts=step.results_in,
                            pins=pins,
                            unit=seg.spec.doc,
                            scores=dict(seg.factors),
                        )
                    )

        return steps

    def _trace_expansion(self, beam: _Beam, position: int, evaluations: list[_Evaluation]) -> None:
        if self.trace is None:
            raise RuntimeError("Tracing an expansion needs a trace to write to.")

        rows: list[TraceCandidate] = []
        groups: dict[tuple[int, tuple[Step, ...]], int] = {}

        for e in sorted(evaluations, key=lambda e: (-e.fused, e.spec.doc, e.spec.span)):
            spec = e.spec
            row: TraceCandidate = {
                "unit": spec.doc,
                "level": spec.level,
                "scenario": spec.scenario,
                "step_ids": list(spec.step_ids),
                "start": spec.start,
                "span": spec.span,
                "match_docs": list(spec.match_docs),
                "status": "pinned" if e.pinned else "ok",
                "raw": {
                    "keyword": list(spec.kw_raw),
                    "coverage": list(spec.coverage),
                    "meaning": list(spec.sem_raw) if spec.sem_raw is not None else None,
                    "ui_changes": e.changes,
                    "ui_steps": e.steps,
                    "followed": list(e.transitions),
                },
            }

            if e.pinned:
                row["pin_reasons"] = e.pinned
            elif e.goal_mismatch:
                row["status"] = "goal_mismatch"
            else:
                row.update(
                    {
                        "template_group": groups.setdefault(
                            spec.template_key(self.lib), len(groups)
                        ),
                        "norm": cast(
                            TraceNorm,
                            {
                                **e.values,
                                "keyword_per_intent": list(spec.kw_norm),
                                "meaning_per_intent": (
                                    list(spec.sem_norm) if spec.sem_norm is not None else None
                                ),
                            },
                        ),
                        "ranks": e.ranks,
                        "base": e.base,
                        "adjust": e.adjust,
                        "judge_rank": e.judge_rank,
                        "fused": e.fused,
                        "fills": e.fills,
                        "requirement_gaps": e.gaps,
                        "path": [f"{i.step[0]}/{i.step[1]}" if i.step else "GAP" for i in e.items],
                    }
                )

            rows.append(row)

        rows.append(
            {
                "unit": "gap",
                "status": "ok",
                "start": position,
                "span": 1,
                "fused": self.cfg.gap_score,
            }
        )
        self.trace["expansions"].append(
            {
                "position": position,
                "parent": beam.refs(),
                "parent_score": beam.score,
                "candidates": rows,
            }
        )


def _checked_answers(batch: JudgeBatch, response: object) -> tuple[int, ...] | None:
    """Accept a batch judge's answers only if every one is valid and none declines."""
    if not isinstance(response, Sequence) or isinstance(response, str | bytes | bytearray):
        annotate(clew_batch_result="invalid")

        return None

    answers = tuple(response)

    if len(answers) != len(batch.questions) or any(
        type(i) is not int or not -1 <= i < len(q.candidates)
        for i, q in zip(answers, batch.questions, strict=True)
    ):
        annotate(clew_batch_result="invalid")

        return None

    if -1 in answers:
        annotate(clew_batch_result="declined")

        return None

    annotate(clew_batch_result="accepted")

    return answers


def _blocking_pin(
    ref: str, step: Step, changes: Sequence[WidgetChange], pins: Iterable[Pin],
    lib: Library, cfg: RankingConfig,
) -> PinBlock | None:
    """Keep provenance at the failed check, before trace reasons are flattened to text."""
    for pin in sorted(pins, key=lambda p: (str(p.target), p.scope.value)):
        if pin_violations(step, changes, (pin,), lib.content_widgets, cfg.pin_content_facts):
            for target in (step.action_target, step.explanation_target):
                if target and target.widget == pin.target.widget:
                    return PinBlock(pin, target, ref)

            return PinBlock(pin, pin.target, ref)

    return None


def _bind_own_names(
    planned_steps: Sequence[PlannedStep],
    found: Sequence[Mapping[str, tuple[str, ...]]],
    values: Mapping[str, set[str]],
) -> list[PlannedStep]:
    """Fill, inside each step, the slots whose typed value changes along the route."""
    steps = []

    for planned, names in zip(planned_steps, found, strict=True):
        own = {s: t[0] for s, t in names.items() if len(values[s]) > 1 and len(t) == 1}

        if own and planned.step is not None:
            slots = slots_of(planned.step)
            step = bind_step(planned.step, {**{s: f"<{s}>" for s in slots}, **own})
            step = replace(step, slots=slots - own.keys())
            planned = replace(planned, step=step, facts=step.results_in)

        steps.append(planned)

    return steps


def _row_documents(start: int, span: int, match_docs: list[int]) -> list[tuple[int, int]]:
    """Pair each covered intent row with its document, repeating one shared document."""
    rows = range(start, start + span)
    docs = match_docs if len(match_docs) == span else match_docs * span

    return list(zip(rows, docs, strict=True))


def _step_key(ref: str) -> StepKey:
    """Split a ``scenario/step`` ref at its last separator."""
    scenario, _, step_id = ref.rpartition("/")

    return scenario, step_id


def _selections(facts: frozenset[Fact]) -> dict[str, str]:
    return {
        key: value
        for fact in sorted(facts, key=str) if fact.name == "selected"
        for key, value in fact.args if value != WILDCARD and not is_slot(value)
    }


def _preferences(values: Sequence[str] | None) -> tuple[str, ...]:
    if values is not None and (  # colint: ignore[API-006] - empty is not None
        not isinstance(values, Sequence) or isinstance(values, str)
        or any(not isinstance(surface, str) or not surface.strip() for surface in values)
    ):
        raise ValueError("ui_preferences must be a list of non-empty surface names")

    result = tuple(values or ())

    if len(set(result)) != len(result):
        raise ValueError("ui_preferences must not repeat surface names")

    return result


def _surface_scores(preferences: tuple[str, ...]) -> dict[str, float]:
    return {
        surface: (len(preferences) - i) / len(preferences)
        for i, surface in enumerate(preferences)
    }


def _step_preference(
    step: Step, surfaces: Mapping[str, str], scores: Mapping[str, float]
) -> float:
    targets = [t for t in (step.action_target, step.explanation_target) if t is not None]

    return sum(scores.get(surfaces.get(t.widget, ""), 0.0) for t in targets) / max(len(targets), 1)


def _without_preferred(
    sources: tuple[Mapping[str, Scenario], frozenset[str], Mapping[str, int]],
    pinned: frozenset[str],
) -> Mapping[str, Scenario]:
    return apply_priorities(*sources, pinned=pinned).scenarios


def _has_lines(step: Step, request: str) -> bool:
    """The step has example lines in the request's language, so only one of them may run it."""
    return bool(step.phrases) or (
        is_korean(request) and any(language == "ko" for language, _ in step.examples)
    )


def banned_keys(rejections: Iterable[Rejection], intent: str) -> frozenset[StepKey]:
    """The steps rejected for ``intent`` (or for the whole request), as library keys."""
    return frozenset(
        (scenario, step)
        for r in rejections
        if not r.intents or intent in r.intents
        for scenario, _, step in [r.ref.rpartition("/")]
    )


def _describe(planned: PlannedStep) -> str:
    """A rejected step in plain words for the AI jobs: ``ref: what the user does``."""
    if planned.step is None:
        return f"free-AI step for: {planned.intent}"

    what = planned.step.action or planned.step.look or planned.step.id

    return f"{planned.ref}: {what}"


def _locks(plan: Plan, rejected: set[int]) -> list[_Lock]:
    """Keep accepted units and the accepted portions of units shared with a rejected step."""
    locks: list[_Lock] = []
    steps = plan.steps
    i = 0

    while i < len(steps):
        unit = steps[i].unit
        j = i + 1

        while unit is not None and j < len(steps) and steps[j].unit == unit:
            j += 1

        if unit is not None and not rejected.intersection(range(i, j)):
            served = [k for step in steps[i:j] for k in step.intent_indices]
            low, high = min(served), max(served)
            locks.append(_Lock(plan.intents[low : high + 1], unit, high - low + 1))
        elif unit is not None:
            retained: dict[str, list[PlannedStep]] = {}

            for k in range(i, j):
                step = steps[k]

                if k not in rejected and step.role in {StepRole.MATCH, StepRole.CONTEXT}:
                    retained.setdefault(step.intent, []).append(step)

            for text, members in retained.items():
                if sum(step.role is StepRole.MATCH for step in members) == 1:
                    locks.append(_Lock((text,), unit, 1, tuple(members)))

        i = j

    return locks


def plan(
    intents: Sequence[str],
    state: ObservedState,
    library: Mapping[str, Scenario],
    index: SearchIndex,
    config: RankingConfig | None = None,
    *,
    trace: bool = False,
) -> Plan:
    """One-shot convenience wrapper around ``Planner(...).plan(...)``."""
    return Planner(library, index, config).plan(intents, state, trace=trace)
