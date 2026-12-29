"""Slot binding: replace a scenario's data-slot placeholders (``<shot>``) with real values.

Values can come from three places, in this order of precedence:

1. ``values``: a dict passed by the caller.
2. ``resolver``: a host-provided ``SlotResolver`` asked only for the slots still unbound
   (e.g. it reads them from the user's request or current selection).
3. ``example``: a row of the scenario's ``Examples`` table (by index or as a mapping).

Any slot still unbound after that is an error (``UnboundSlots``) that lists every missing slot.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Protocol, runtime_checkable

from clew.model import Fact, Scenario, Step, Target, WidgetChange

__all__ = [
    "SlotResolver",
    "UnboundSlots",
    "bind_fact",
    "bind_scenario",
    "bind_step",
    "bind_text",
    "resolve_bindings",
    "slots_of",
    "step_texts",
]

_SLOT = re.compile(r"<([^<>\s]+)>")


class UnboundSlots(ValueError):
    """Some data slots have no value. ``slots`` holds their names, sorted."""

    def __init__(self, slots: Iterable[str], where: str = "") -> None:
        """Record the missing slot names and, optionally, where they were needed."""
        self.slots = tuple(sorted(set(slots)))
        listed = ", ".join(f"<{slot}>" for slot in self.slots)
        suffix = f" in {where}" if where else ""
        super().__init__(f"Unbound data slots{suffix}: {listed}")


@runtime_checkable
class SlotResolver(Protocol):
    """Host-provided lookup for slot values (e.g. from the request or current selection).

    Called with the names of the slots that are still unbound. Return values for the ones it
    can resolve; leave the others out. Extra keys are ignored.
    """

    def __call__(self, slots: frozenset[str], scenario: Scenario) -> Mapping[str, str]:
        """Return values for some or all of ``slots`` in ``scenario``."""


def step_texts(step: Step) -> Iterable[str]:
    """Every piece of text in a step that can hold a slot or a name."""
    for fact in (*step.requires, *step.results_in):
        yield fact.name

        for key, value in fact.args:
            yield key

            yield value

    for text in (step.action, step.look, step.action_tip, step.explanation_tip):
        if text is not None:
            yield text

    for target in (step.action_target, step.explanation_target):
        if target is not None:
            yield str(target)

    for change in step.changes:
        yield change.widget

        if change.next_to is not None:
            yield change.next_to


def slots_of(steps: Step | Iterable[Step]) -> frozenset[str]:
    """Every slot name used by the given step(s): declared ``slots`` plus any ``<x>`` in text."""
    steps = (steps,) if isinstance(steps, Step) else steps
    found: set[str] = set()

    for step in steps:
        found |= step.slots

        for text in step_texts(step):
            found.update(_SLOT.findall(text))

    return frozenset(found)


def _fill(text: str, values: Mapping[str, str]) -> str:
    return _SLOT.sub(lambda m: values.get(m.group(1), m.group(0)), text)


def bind_text(text: str, values: Iterable[tuple[str, object]]) -> str:
    """Substitute slot and value pairs in ``text``, leaving unknown placeholders intact."""
    return _fill(text, {k: str(v) for k, v in values})


def _fill_opt(text: str | None, values: Mapping[str, str]) -> str | None:
    return None if text is None else _fill(text, values)


def bind_fact(fact: Fact, values: Mapping[str, str]) -> Fact:
    """Substitute available slots in a fact and preserve the remaining placeholders."""
    return Fact(
        _fill(fact.name, values),
        tuple((_fill(key, values), _fill(value, values)) for key, value in fact.args),
    )


def _fill_target(target: Target | None, values: Mapping[str, str]) -> Target | None:
    if not target:
        return None

    return Target(_fill(target.widget, values), _fill_opt(target.element, values), target.source)


def bind_step(step: Step, values: Mapping[str, str]) -> Step:
    """Make a concrete copy of ``step`` with every slot replaced.

    Raises ``UnboundSlots`` if any slot the step uses has no value.
    """
    if missing := slots_of(step) - values.keys():
        raise UnboundSlots(missing, f"step {step.id!r}")

    return replace(
        step,
        requires=frozenset(bind_fact(f, values) for f in step.requires),
        results_in=frozenset(bind_fact(f, values) for f in step.results_in),
        action=_fill_opt(step.action, values),
        look=_fill_opt(step.look, values),
        action_target=_fill_target(step.action_target, values),
        explanation_target=_fill_target(step.explanation_target, values),
        action_tip=_fill_opt(step.action_tip, values),
        explanation_tip=_fill_opt(step.explanation_tip, values),
        changes=tuple(
            WidgetChange(c.kind, _fill(c.widget, values), _fill_opt(c.next_to, values))
            for c in step.changes
        ),
        slots=frozenset(),
    )


def _example_row(scenario: Scenario, example: int | Mapping[str, str]) -> Mapping[str, str]:
    if not isinstance(example, int):
        return example

    try:
        return scenario.examples[example]
    except IndexError:
        raise IndexError(
            f"Scenario {scenario.name!r} has {len(scenario.examples)} Examples row(s); "
            f"no row {example}"
        ) from None


def resolve_bindings(
    scenario: Scenario,
    values: Mapping[str, object] | None = None,
    *,
    resolver: SlotResolver | None = None,
    example: int | Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Work out a value for every slot the scenario uses.

    See the module docstring for the precedence. Returns only the slots the scenario uses.
    Raises ``UnboundSlots``.
    """
    needed = slots_of(scenario.steps)
    bound = {k: str(v) for k, v in (values or {}).items() if k in needed}

    if resolver and (unbound := needed - bound.keys()):
        resolved = resolver(frozenset(unbound), scenario)
        bound.update({k: str(v) for k, v in resolved.items() if k in unbound})

    if example is not None:  # colint: ignore[API-006] - row 0 differs from None
        row = _example_row(scenario, example)
        bound.update({k: str(v) for k, v in row.items() if k in needed and k not in bound})

    if missing := needed - bound.keys():
        raise UnboundSlots(missing, f"scenario {scenario.name!r}")

    return bound


def bind_scenario(
    scenario: Scenario,
    values: Mapping[str, object] | None = None,
    *,
    resolver: SlotResolver | None = None,
    example: int | Mapping[str, str] | None = None,
) -> Scenario:
    """A copy of ``scenario`` whose steps are concrete. Raises ``UnboundSlots``."""
    bound = resolve_bindings(scenario, values, resolver=resolver, example=example)

    return replace(scenario, steps=tuple(bind_step(step, bound) for step in scenario.steps))
