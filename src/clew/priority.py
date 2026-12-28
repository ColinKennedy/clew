"""Which layout and phrase wins when a user's scenario repeats a shipped step.

Scenarios from the user's folder share one fixed priority, ``USER_PRIORITY``. Shipped scenarios
have priority 0 unless the code that builds the planner raises them. Neither value can come from a
ranking config, a scenario file or an MCP tool, so a user cannot change their own priority.

Two steps are copies when they do the same thing: the same action, look, targets, requirements,
results and slots. Copies can differ only in layout, tips and example phrases, so the copy with the
higher priority lends those to the others. Every step keeps its own id. The host therefore still
sees the shipped names it knows, and plans, phrases and revisions work as they do without copies.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace

from clew.model import Scenario, Step
from clew.telemetry import annotate, traced
from clew.visibility import Feature, visible_to

__all__ = ["USER_PRIORITY", "Priorities", "apply_priorities"]

USER_PRIORITY = 100
"""Priority of every scenario in the user's folder. A shipped step needs more than this to win."""

_Key = tuple[str, str]


@dataclass(frozen=True)
class Priorities:
    """A scenario library after its copies were settled."""

    scenarios: Mapping[str, Scenario]
    levels: Mapping[_Key, float] = field(default_factory=dict)
    """Step -> 0 (lowest priority in the library) to 1 (highest). Empty if all are equal."""
    copies: Mapping[_Key, frozenset[_Key]] = field(default_factory=dict)
    """Step -> the steps that do the same thing at another priority, itself included."""
    widgets: frozenset[str] = frozenset()
    """Widgets whose layout differs between a step and the copy that won."""
    fixed: frozenset[_Key] = frozenset()
    """Steps the host ranked above the user, with their copies. They ignore saved step layouts."""


# wanna-split: ignore[WS201] # this is already the helper that names and checks the keys
def _priority_keys(ref: str, values: Mapping[_Key, int], user: Collection[str]) -> list[_Key]:
    """Find the steps a ref names: a whole scenario, else one ``scenario/step``."""
    name, _, step_id = ref.rpartition("/")
    keys = [k for k in values if k[0] == ref] or [k for k in values if k == (name, step_id)]

    if not keys:
        raise ValueError(f"cannot set a priority for {ref!r}: no such scenario or step")

    if keys[0][0] in user:
        raise ValueError(f"cannot set a priority for {ref!r}: it is in the user's folder")

    return keys


def _step_priorities(
    library: Mapping[str, Scenario], user: Collection[str], shipped: Mapping[str, int]
) -> dict[_Key, int]:
    values = {
        (name, step.id): USER_PRIORITY if name in user else 0
        for name, scenario in library.items() for step in scenario.steps
    }

    # Whole scenarios first, so one step can differ from the rest of its scenario.
    for ref, priority in sorted(shipped.items(), key=lambda item: item[0] not in library):
        if type(priority) is not int:
            raise ValueError(f"the priority of {ref!r} must be a whole number")

        keys = _priority_keys(ref, values, user)

        values.update(dict.fromkeys(keys, priority))

    return values


def _operation(step: Step) -> Step:
    """What the step does, without how the screen looks or how it is described."""
    return replace(step, id="", changes=(), action_tip=None, explanation_tip=None, phrases=())


def _phrase_key(phrase: str) -> str:
    return " ".join(phrase.casefold().rstrip(".?! ").split())


@traced("clew.priority.apply")
def apply_priorities(
    library: Mapping[str, Scenario],
    user: Collection[str] = (),
    shipped: Mapping[str, int] | None = None,
    *,
    pinned: Collection[str] = (),
) -> Priorities:
    """Settle the copies in ``library``.

    ``user`` names the scenarios from the user's folder. ``shipped`` maps other scenarios
    (``open_shot``) or steps (``open_shot/pick-shot``) to a priority. A step keeps its own layout
    if the winning one would change a widget in ``pinned``. Equal priorities change nothing.
    """
    priority = _step_priorities(library, user, shipped or {})
    fixed = {key for key, value in priority.items() if value > USER_PRIORITY}

    if len(set(priority.values())) < 2:
        return Priorities(library, fixed=frozenset(fixed))

    steps = {(name, s.id): s for name, scenario in library.items() for s in scenario.steps}
    searched = visible_to(library, Feature.SEARCH)
    groups: dict[Step, list[_Key]] = defaultdict(list)

    for key in sorted(steps):
        groups[_operation(steps[key])].append(key)

    copies: dict[_Key, frozenset[_Key]] = {}
    widgets: set[str] = set()

    for group in groups.values():
        top = max(priority[key] for key in group)

        if all(priority[key] == top for key in group):
            continue

        winner = steps[next(key for key in group if priority[key] == top)]
        copies.update(dict.fromkeys(group, frozenset(group)))

        if not fixed.isdisjoint(group):
            fixed.update(group)

        for key in group:
            if priority[key] == top:
                continue

            changed = {c.widget for c in set(winner.changes) ^ set(steps[key].changes)}
            widgets |= changed

            if changed.isdisjoint(pinned):
                steps[key] = replace(
                    steps[key], changes=winner.changes,
                    action_tip=winner.action_tip, explanation_tip=winner.explanation_tip,
                )

            priority[key] = top

        # One phrase on two copies would look like two different answers. The host checks a match
        # by its shipped name, so the shipped copies speak for the user's.
        known = [key for key in group if key[0] not in user and key[0] in searched]

        if not known:
            continue

        phrases = {_phrase_key(p) for key in known for p in steps[key].phrases}
        extra: dict[str, str] = {}

        for key in group:
            if key[0] in user and key[0] in searched:
                extra.update((_phrase_key(p), p) for p in steps[key].phrases)
                steps[key] = replace(steps[key], phrases=())

        new = tuple(p for text, p in extra.items() if text not in phrases)
        steps[known[0]] = replace(steps[known[0]], phrases=(*steps[known[0]].phrases, *new))

    # Different steps can also share a phrase. The higher priority keeps it.
    best: dict[str, int] = {}
    spoken = {key: step for key, step in steps.items() if key[0] in searched}

    for key, step in spoken.items():
        for phrase in map(_phrase_key, step.phrases):
            best[phrase] = max(best.get(phrase, priority[key]), priority[key])

    for key, step in spoken.items():
        kept = tuple(p for p in step.phrases if best[_phrase_key(p)] == priority[key])

        if kept != step.phrases:
            steps[key] = replace(step, phrases=kept)

    ranked = sorted(set(priority.values()))
    span = max(len(ranked) - 1, 1)
    annotate(clew_step_count=len(steps), clew_copy_count=len(copies))

    return Priorities(
        {
            name: replace(scenario, steps=tuple(steps[name, s.id] for s in scenario.steps))
            for name, scenario in library.items()
        },
        {key: ranked.index(value) / span for key, value in priority.items()},
        copies,
        frozenset(widgets),
        frozenset(fixed),
    )
