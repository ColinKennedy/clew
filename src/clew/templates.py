"""Group authored runs by their operations, independent of IDs and tips."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import replace
from itertools import permutations
from threading import Lock

from clew.binding import bind_step, slots_of
from clew.model import Step

_Run = tuple[Step, ...]
_SlotGroups = dict[_Run, list[str]]
_TEMPLATE_LOCK = Lock()


class RunTemplates:
    """Find an equal template using a hash lookup followed by exact comparison.

    Highlighting one slot at a time usually determines its counterpart directly.
    When unordered facts give several slots the same signature, try bijections
    within that group. Comparing the full run preserves relationships between slots.
    """

    def __init__(self) -> None:
        """Start with no known templates."""
        self._buckets: dict[
            tuple[_Run, frozenset[tuple[_Run, int]]], list[tuple[_Run, _SlotGroups]]
        ] = defaultdict(list)
        self._templates: dict[_Run, _Run] = {}

    def template(self, run: _Run) -> _Run:
        """Return the template for ``run``, computing it on first use."""
        with _TEMPLATE_LOCK:
            if run not in self._templates:
                operation = tuple(self._without_tips(step) for step in run)
                self._templates[run] = self._find_template(operation)

            return self._templates[run]

    @staticmethod
    def _without_tips(step: Step) -> Step:
        if step.action_tip is None and step.explanation_tip is None and not step.phrases:
            return step

        operation = replace(
            step, action_tip=None, explanation_tip=None, phrases=(), slots=frozenset()
        )
        tip_only_slots = slots_of(replace(step, slots=frozenset())) - slots_of(operation)

        return replace(operation, slots=step.slots - tip_only_slots)

    def _find_template(self, run: _Run) -> _Run:
        groups = _slot_groups(run)
        shape = _rename(run, dict.fromkeys(slots_of(run), "<0>"))
        signatures = frozenset((key, len(slots)) for key, slots in groups.items())
        bucket = self._buckets[shape, signatures]

        for template, other in bucket:
            pairings = tuple((slots, other[key]) for key, slots in groups.items())
            identity = {slot: f"<{slot}>" for slot in slots_of(template)}
            expected = _rename(template, identity)

            for mapping in _renamings(pairings):
                names = {slot: f"<{target}>" for slot, target in mapping.items()}

                if _rename(run, names) == expected:
                    return template

        bucket.append((run, groups))

        return run


def _rename(run: _Run, names: Mapping[str, str]) -> _Run:
    return tuple(
        replace(bind_step(step, names), id="", slots=frozenset(names[s] for s in slots_of(step)))
        for step in run
    )


def _slot_groups(run: _Run) -> _SlotGroups:
    """Group slots by the fields in which they occur across the entire run."""
    slots = dict.fromkeys(sorted(slots_of(run)), "<0>")
    groups: _SlotGroups = defaultdict(list)

    for slot in slots:
        slots[slot] = "<1>"
        groups[_rename(run, slots)].append(slot)
        slots[slot] = "<0>"

    return groups


def _renamings(
    groups: tuple[tuple[list[str], list[str]], ...],
) -> Iterator[dict[str, str]]:
    if not groups:
        yield {}

        return

    (source, target), *rest = groups

    for names in permutations(target):
        mapping = dict(zip(source, names, strict=True))

        for remaining in _renamings(tuple(rest)):
            yield {**mapping, **remaining}
