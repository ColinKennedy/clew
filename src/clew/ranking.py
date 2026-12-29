"""Ranking building blocks: requirement checks, UI continuity, pin checks and score fusion.

The planner (``clew.planning``) combines these into a whole-path beam search. Everything here
is deterministic and needs no AI.

**Fusion** (see ``clew.config.Fusion``): the default is a weighted mean of normalized factor
scores, because path scores are sums over segments and must compare across beam states that
saw different candidate sets; rank-based fusion (RRF) is relative to the competitors in one
expansion. RRF is available with ``fusion: rrf``. Either way, weak matches are rejected on raw
scores first (``min_keyword`` / ``min_meaning``), since fusion alone can't say "all bad".

Normalization (``fusion: score``):

- keyword: BM25 / the best BM25 of that intent step over the whole index (0..1)
- meaning: ``(cosine - meaning_floor) / (1 - meaning_floor)``, clipped to 0..1
- ui: ``1 / (1 + changes per step / ui_scale)``
- followed: mean over the segment's transitions of 1 (directly follows the previous step in
  a scenario), 0.5 (later in the same scenario), 0 (otherwise or plan start)
"""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from clew.config import DEFAULT_CATEGORIES, Fusion, RankingConfig
from clew.model import (
    WILDCARD,
    Fact,
    ObservedState,
    Pin,
    PinScope,
    Scenario,
    Screen,
    Step,
    WidgetChange,
    WidgetChangeKind,
)
from clew.step_layouts import StepLayout
from clew.templates import RunTemplates
from clew.visibility import Feature

if TYPE_CHECKING:
    from clew.planning import PlannedStep

__all__ = [
    "FACTORS",
    "Library",
    "StepKey",
    "curated_fill",
    "fact_satisfied",
    "fuse",
    "is_slot",
    "missing_facts",
    "observed_facts",
    "pin_violations",
    "screen_changes",
]

FACTORS = DEFAULT_CATEGORIES
"""Default fused factors. The AI judge is a separate, conditional bonus."""

StepKey = tuple[str, str]
"""(scenario key, step id)."""


# --------------------------------------------------------------------------- library facts


@dataclass
class Library:
    """Precomputed lookups over a scenario library, built once per planner."""

    scenarios: Mapping[str, Scenario]
    steps: dict[StepKey, Step] = field(default_factory=dict)
    position: dict[StepKey, int] = field(default_factory=dict)
    targets: dict[StepKey, Screen] = field(default_factory=dict)
    producers: dict[str, list[StepKey]] = field(default_factory=dict)
    content_widgets: dict[tuple[str, str], frozenset[str]] = field(default_factory=dict)
    preferred_widgets: frozenset[str] = frozenset()
    """Widgets that a preferred layout changes. Pinning one brings back the step's own layout."""
    without_preferred: Callable[[frozenset[str]], Mapping[str, Scenario]] | None = None
    """The same scenarios without the preferred layouts that change these pinned widgets."""
    step_layouts: dict[StepKey, StepLayout] = field(default_factory=dict, compare=False)
    """The screens the user prefers. They change how a step looks when it runs, never the plan."""
    outdated_layouts: frozenset[str] = frozenset()
    """``scenario/step`` of the steps that changed after their layout was saved."""
    _pinned: dict[frozenset[str], Library] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    _templates: RunTemplates = field(
        default_factory=RunTemplates, init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        """Build the step lookups used for ranking from the scenarios."""
        producers: dict[str, list[StepKey]] = defaultdict(list)
        content: dict[tuple[str, str], set[str]] = defaultdict(set)

        for key in sorted(self.scenarios):
            scenario = self.scenarios[key]
            can_fill = scenario.visibility.allows(Feature.FILL)
            screens = scenario.screens()

            for i, step in enumerate(scenario.steps):
                sk = (key, step.id)
                self.steps[sk] = step
                self.position[sk] = i
                self.targets[sk] = screens[i + 1]

                for fact in step.results_in:
                    if can_fill:
                        producers[fact.name].append(sk)

                    if step.action_target is not None:
                        for arg, _ in fact.args:
                            content[(fact.name, arg)].add(step.action_target.widget)

        self.producers = dict(producers)
        self.content_widgets = {k: frozenset(v) for k, v in content.items()}

    def under(self, pins: Iterable[Pin]) -> Library:
        """The library to use while ``pins`` hold."""
        pinned = self.preferred_widgets & {pin.target.widget for pin in pins}

        if not pinned or self.without_preferred is None:
            return self

        if pinned not in self._pinned:
            self._pinned[pinned] = Library(self.without_preferred(pinned))

        return self._pinned[pinned]

    def layouts_at(
        self, steps: Sequence[PlannedStep], index: int
    ) -> dict[str, tuple[int, WidgetChange]]:
        """Saved changes that hold at ``steps[index]``: widget -> (index they start at, change).

        A change holds from its own step until a later step changes that widget or needs it open.
        """
        held: dict[str, tuple[int, WidgetChange]] = {}

        if not self.step_layouts:
            return held

        for i, planned in enumerate(steps[: index + 1]):
            if planned.step is None:
                continue

            for change in planned.step.changes:
                held.pop(change.widget, None)

            scenario, _, step_id = planned.ref.rpartition("/")

            if saved := self.step_layouts.get((scenario, step_id)):
                held.update({change.widget: (i, change) for change in saved.changes})

            for target in (planned.step.action_target, planned.step.explanation_target):
                if target and target.widget in held and held[target.widget][1].kind in (
                    WidgetChangeKind.HIDE, WidgetChangeKind.COLLAPSE,
                ):
                    del held[target.widget]

        return held

    def template(self, scenario: str, step_ids: tuple[str, ...]) -> tuple[Step, ...]:
        """Return the shared template for these ordered step occurrences."""
        run = tuple(self.steps[scenario, step_id] for step_id in step_ids)

        return self._templates.template(run)

    def followed(self, previous: StepKey | None, step: StepKey) -> float:
        """Score how closely ``step`` follows ``previous``.

        1.0 if it directly follows in a scenario, 0.5 if later in the same scenario, else 0.
        """
        if not previous or previous[0] != step[0]:
            return 0.0

        gap = self.position[step] - self.position[previous]

        if gap == 1:
            return 1.0

        return 0.5 if gap > 1 else 0.0


def is_slot(value: str) -> bool:
    """Tell whether ``value`` is a slot placeholder such as ``<shot>``."""
    return len(value) > 2 and value.startswith("<") and value.endswith(">")


def fact_satisfied(required: Fact, known: Fact) -> bool:
    """Match two facts, allowing for wildcards and slots.

    Unbound slots (``<shot>``) match any value on either side, because binding happens later
    (C2/C5); ``*`` in ``required`` matches anything.
    """
    if required.name != known.name or len(required.args) != len(known.args):
        return False

    for (rkey, rval), (kkey, kval) in zip(required.args, known.args, strict=True):
        if rkey != kkey:
            return False

        if rval in (kval, WILDCARD) or is_slot(rval) or is_slot(kval):
            continue

        return False

    return True


def missing_facts(required: Iterable[Fact], known: Iterable[Fact]) -> frozenset[Fact]:
    """Return the required facts that no known fact satisfies."""
    known = tuple(known)

    return frozenset(r for r in required if not any(fact_satisfied(r, k) for k in known))


def observed_facts(state: ObservedState) -> frozenset[Fact]:
    """The state's facts plus its selection as ``selected(kind=value)`` facts."""
    selection = {Fact.of("selected", **{kind: value}) for kind, value in state.selection.items()}

    return state.facts | selection


# --------------------------------------------------------------------------- screens and pins


# wanna-split: ignore[WS213] # this is already the helper for the pair
def _needed_widgets(step: Step, target: Screen, keep: Iterable[str]) -> tuple[set[str], set[str]]:
    """Name the widgets that must be visible, and those that must also be expanded."""
    own = {t.widget for t in (step.action_target, step.explanation_target) if t is not None}
    own |= {change.widget for change in step.changes}
    skip = set(keep) - own
    needed = set(target.visible) - skip
    must_expand = set(target.visible - target.collapsed) - skip

    for t in (step.action_target, step.explanation_target):
        if t is not None:
            needed.add(t.widget)
            must_expand.add(t.widget)

    return needed, must_expand


def _reveal_changes(current: Screen, needed: set[str], must_expand: set[str]) -> list[WidgetChange]:
    """Show the missing widgets and expand the collapsed ones, each in name order."""
    changes: list[WidgetChange] = []

    for widget in sorted(needed - current.visible):
        kind = WidgetChangeKind.COLLAPSE if widget not in must_expand else WidgetChangeKind.SHOW
        changes.append(WidgetChange(kind, widget))

    for widget in sorted(must_expand & current.collapsed):
        changes.append(WidgetChange(WidgetChangeKind.EXPAND, widget))

    return changes


def screen_changes(
    current: Screen,
    step: Step,
    target: Screen,
    keep: Iterable[str] = (),
) -> tuple[WidgetChange, ...]:
    """The widget changes needed to do ``step`` from ``current``.

    ``target`` is the scenario's screen after the step (``Scenario.screens()[i + 1]``). Every
    widget it shows (expanded ones must be expanded), plus the step's action and explanation
    widgets, must
    be visible. Hides and collapses count only when the step itself does them: the user's
    other widgets are never forced to match the scenario's layout.

    Widgets in ``keep`` (pinned ones) are left alone unless the step itself needs them (its
    targets or its own changes); those are the changes a pin check must reject.
    """
    needed, must_expand = _needed_widgets(step, target, keep)
    changes = _reveal_changes(current, needed, must_expand)

    for change in step.changes:
        if (change.kind is WidgetChangeKind.HIDE and change.widget in current.visible) or (
            change.kind is WidgetChangeKind.COLLAPSE
            and change.widget in current.visible
            and change.widget not in current.collapsed
        ):
            changes.append(change)

    return tuple(changes)


def pin_violations(
    step: Step,
    changes: Sequence[WidgetChange],
    pins: Iterable[Pin],
    content_widgets: Mapping[tuple[str, str], frozenset[str]],
    content_facts: Iterable[str],
) -> list[str]:
    """Why ``step`` (with these screen ``changes``) would change a pinned widget; [] if not.

    - Any pin: a show / hide / collapse / expand of the pinned widget.
    - Scope ``all`` also: the action target is inside the pinned widget (or pinned element), or
      the step results in a content fact (e.g. ``selected(version=...)``) that the library ties
      to the pinned widget.
    """
    reasons = []
    content_facts = tuple(content_facts)

    for pin in pins:
        widget = pin.target.widget

        for change in changes:
            if change.widget == widget:
                reasons.append(f"{change.kind.value} {widget} (pinned)")

        if pin.scope is not PinScope.ALL:
            continue

        action = step.action_target

        if action is not None and pin.blocks_content(action):
            reasons.append(f"acts on {action} (pinned {pin.target})")

        if pin.target.element is None:
            for fact in step.results_in:
                if fact.name not in content_facts:
                    continue

                for key, _ in fact.args:
                    if widget in content_widgets.get((fact.name, key), ()):
                        reasons.append(f"changes {fact.name}({key}) shown in {widget} (pinned)")

    return reasons


def curated_fill(
    lib: Library,
    missing: frozenset[Fact],
    facts: frozenset[Fact],
    screen: Screen,
    pins: Iterable[Pin],
    *,
    depth: int,
    content_facts: Iterable[str],
    exclude: frozenset[StepKey] = frozenset(),
) -> list[StepKey] | None:
    """Curated library steps (in order) whose *results in* supply ``missing``, or None.

    Steps in ``exclude`` (e.g. ones the user rejected) are never used.

    A candidate's own missing requirements are supplied recursively, up to ``depth`` steps
    deep. Steps that would change a pinned widget are never used. Among the candidates for
    one fact the cheapest wins: fewest chained steps, then fewest widget changes from
    ``screen``, then step key. Used by the planner (C4) and the plan tracker (C3).
    """
    # An exhausted search budget is a failed fill, including recursive calls.
    if depth <= 0:  # colint: ignore[API-001]
        return None

    pins = tuple(pins)
    content_facts = tuple(content_facts)
    pinned = frozenset(pin.target.widget for pin in pins)
    chain: list[StepKey] = []

    for fact in sorted(missing):
        if not missing_facts([fact], facts):
            continue  # supplied by an earlier fill

        best: tuple[int, StepKey, list[StepKey]] | None = None

        for key in lib.producers.get(fact.name, ()):
            step = lib.steps[key]

            if step.wait_for_result:
                continue

            if key in exclude or not any(fact_satisfied(fact, r) for r in step.results_in):
                continue

            needs = missing_facts(step.requires, facts)
            sub: list[StepKey] = []

            if needs:
                found = curated_fill(
                    lib,
                    needs,
                    facts,
                    screen,
                    pins,
                    depth=depth - 1,
                    content_facts=content_facts,
                    exclude=exclude,
                )

                if found is None:
                    continue

                sub = found

            changes = screen_changes(screen, step, lib.targets[key], pinned)

            if pin_violations(step, changes, pins, lib.content_widgets, content_facts):
                continue

            cost = 100 * len(sub) + len(changes)

            if not best or (cost, key) < (best[0], best[1]):
                best = (cost, key, sub)

        if not best:
            return None

        for key in (*best[2], best[1]):
            chain.append(key)
            facts = facts | lib.steps[key].results_in

    return chain


# --------------------------------------------------------------------------- fusion


# wanna-split: ignore[WS201] # three lines of ranking; a helper would only rename them
def _ranks(values: Sequence[float]) -> list[int]:
    """1-based competition ranks, highest value first (ties share the best rank)."""
    order = sorted(values, reverse=True)
    first: dict[float, int] = {}

    for i, v in enumerate(order):
        first.setdefault(v, i + 1)

    return [first[v] for v in values]


# wanna-split: ignore[WS201] # short enough to read whole
def _template_ranks(values: Sequence[float], templates: Sequence[Hashable]) -> list[int]:
    """Rank occurrences against one best value per template."""
    best: dict[Hashable, float] = {}

    for value, template in zip(values, templates, strict=True):
        best[template] = max(best.get(template, value), value)

    order = sorted(best.values())

    return [1 + len(order) - bisect_right(order, value) for value in values]


def fuse(
    factor_values: Sequence[Mapping[str, float]],
    active: Sequence[str],
    config: RankingConfig,
    *,
    templates: Sequence[Hashable] | None = None,
) -> tuple[list[float], list[dict[str, int]]]:
    """Fuse each candidate's normalized factor values; returns (base scores, per-factor ranks).

    Only ``active`` factors take part. Base scores are 0..1 in both fusion modes.
    If provided, ``templates`` gives each template one place in the factor rankings.
    """
    weights = {f: getattr(config.weights, f) for f in active if getattr(config.weights, f) > 0}
    ranks_by_factor = {}

    for f in active:
        values = [v[f] for v in factor_values]
        ranks_by_factor[f] = (
            _ranks(values) if templates is None else _template_ranks(values, templates)
        )

    ranks = [{f: ranks_by_factor[f][i] for f in active} for i in range(len(factor_values))]
    total = sum(weights.values())

    if not total:
        return [0.0] * len(factor_values), ranks

    if config.fusion is Fusion.RRF:
        best = sum(w / (config.rrf_k + 1) for w in weights.values())
        scores = [sum(w / (config.rrf_k + r[f]) for f, w in weights.items()) / best for r in ranks]
    else:
        scores = [sum(w * v[f] for f, w in weights.items()) / total for v in factor_values]

    return scores, ranks
