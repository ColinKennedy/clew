"""Turn what a user just did into a scenario they can review, edit and save.

ClewKit never watches a UI. The host reports each user action and the state after it::

    recorder = Recorder()
    recorder.record("shot_list/row[sh0040]", observed_after, before=observed_before)

The first call needs ``before``; later ones continue from the previous ``after``. Records are noisy
(repeated keystrokes, clicks that changed nothing), so they are kept raw and exposed on request::

    recorder.describe()                      # JSON-ready rows for the host (and its AI) to read
    draft = recorder.draft([2, 3, 5])        # the host picks which records the user means
    draft = draft.edit("select-shot", action="the user opens a shot")   # wording
    preview = draft.preview(vocabulary)      # the exact files, plus problems; nothing is written
    draft.write(directory)                   # only after the user has reviewed the preview

A draft is immutable: every edit returns a new one. Values stay concrete (``sh0040``); call
``draft.generalize({"shot": "sh0040"})`` to turn them into a ``<shot>`` slot with an Examples row.
Sanitizing never silently drops anything: ``draft.dropped`` says what was left out and why.
"""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from clew.lint import Catalog
from clew.loader import Diagnostic, check_scenario_text
from clew.model import (
    Fact,
    ObservedState,
    Scenario,
    Screen,
    Step,
    Target,
    WidgetChange,
    WidgetChangeKind,
)
from clew.vocabulary import Vocabulary, default_vocabulary
from clew.writer import WriteError, render_feature, render_layout, scenario_filename, write_scenario

__all__ = ["Draft", "DraftStep", "Preview", "Record", "Recorder"]

_WORDS = re.compile(r"[^\w]+")


@dataclass(frozen=True)
class Record:
    """One reported user action and the host state around it."""

    id: int
    target: str
    before: ObservedState
    after: ObservedState
    value: str | None = None
    noise: tuple[str, ...] = ()
    """Why it's probably not worth keeping: ``no_change``, ``repeated``, ``duplicate``."""
    typing: bool = False
    """Typing into a field: the next typing record on the same field replaces this one."""
    source: str = "host"
    """Who reported it: ``host`` (the app forwards actions) or ``chatbot`` (the agent says so)."""

    def added_facts(self) -> frozenset[Fact]:
        """The facts the action made true."""
        return self.after.facts - self.before.facts

    def widget_changes(self) -> tuple[WidgetChange, ...]:
        """The widget changes between the states before and after."""
        return _screen_changes(
            Screen(self.before.visible, self.before.collapsed),
            Screen(self.after.visible, self.after.collapsed),
        )

    def to_json(self) -> dict[str, object]:
        """Return the record as JSON-compatible data."""
        return {
            "id": self.id,
            "target": self.target,
            "value": self.value,
            "source": self.source,
            "noise": list(self.noise),
            "facts_added": sorted(map(str, self.added_facts())),
            "facts_removed": sorted(map(str, self.before.facts - self.after.facts)),
            "widgets": [f"{c.kind.value} {c.widget}" for c in self.widget_changes()],
            "selection": dict(self.after.selection),
        }


class Recorder:
    """A rolling window of the user's most recent actions (``max_records``)."""

    def __init__(
        self,
        max_records: int = 200,
        observe: Callable[[], ObservedState] | None = None,
    ) -> None:
        """``observe`` lets a reporter send just the target: ClewKit asks the host for the state."""
        self._records: deque[Record] = deque(maxlen=max_records)
        self._next_id = 1
        self._last: ObservedState | None = None
        self._observe = observe

    @property
    def observe(self) -> Callable[[], ObservedState] | None:
        """The host's way to read its UI state, if it gave one."""
        return self._observe

    def start(self, state: ObservedState | None = None) -> None:
        """Set the state that the next action starts from (default: ask ``observe``)."""
        if not state:
            if self._observe is None:
                raise ValueError("start() needs a state, or a Recorder built with observe=")

            state = self._observe()

        self._last = state

    def record(
        self,
        target: str,
        after: ObservedState | None = None,
        *,
        value: str | None = None,
        before: ObservedState | None = None,
        source: str = "host",
        typing: bool = False,
    ) -> Record:
        """Report one action on ``target`` (``widget/element[key]``) and the state after it.

        The app forwards every action (``source="host"``), or the chatbot reports its own
        (``source="chatbot"``, usually without ``after``). Reporting the same action both ways is
        fine: the second report changes nothing, so it is marked ``duplicate`` and sanitized away.
        """
        Target.parse_address(target)  # a malformed address is the host's bug: fail loudly now

        if not after:
            if self._observe is None:
                raise ValueError("no state given and no observe= callback to ask for it")

            after = self._observe()

        start = self._state_before(before)

        noise: list[str] = []

        if _same_state(start, after):
            noise.append("no_change")

        previous = self._records[-1] if self._records else None

        if previous is not None and previous.target == target and previous.after is start:
            noise.append("repeated")

            if "no_change" in noise and previous.source != source:
                noise.append("duplicate")

        if (
            typing
            and previous is not None
            and previous.typing
            and _field(previous.target) == _field(target)
            and previous.after is start
        ):
            self._records.pop()  # keystrokes on one field are one action: keep the last
            start = previous.before
            noise = [n for n in noise if n != "no_change"] + (
                ["no_change"] if _same_state(start, after) else []
            )
            noise = [n for n in noise if n not in ("repeated", "duplicate")]

        entry = Record(self._next_id, target, start, after, value, tuple(noise), typing, source)
        self._next_id += 1
        self._records.append(entry)
        self._last = after

        return entry

    def _state_before(self, before: ObservedState | None) -> ObservedState:
        """Return the given starting state, or else the last recorded one."""
        start = before if before is not None else self._last

        if start is None:
            raise ValueError("the first record needs the state before the action (before=...)")

        return start

    def records(self) -> tuple[Record, ...]:
        """The actions recorded so far."""
        return tuple(self._records)

    def describe(self, last: int | None = None) -> list[dict[str, object]]:
        """JSON-ready rows (oldest first) for the host's UI or AI to choose from."""
        rows = [r.to_json() for r in self._records]

        return rows if last is None else rows[-last:]

    def clear(self) -> None:
        """Forget all recorded actions."""
        self._records.clear()

    def draft(self, ids: Iterable[int] | None = None, *, name: str = "Recorded scenario") -> Draft:
        """A reviewable draft from the chosen records (default: every record in the window).

        Sanitizing: duplicates are dropped, and so are records that changed nothing (unless you
        chose them by id). A run on one target keeps its last record. Dropped ones are listed.
        """
        chosen_ids = set(ids) if ids is not None else None
        chosen = [r for r in self._records if chosen_ids is None or r.id in chosen_ids]

        if chosen_ids is not None and (missing := chosen_ids - {r.id for r in chosen}):
            raise ValueError(f"no such records: {sorted(missing)}")

        return _build_draft(chosen, name, chosen_ids is not None)


@dataclass(frozen=True)
class DraftStep:
    """One step of a draft, with the records it came from."""
    id: str
    records: tuple[int, ...]
    action_target: Target
    value: str | None = None
    action: str | None = None
    look: str | None = None
    explanation_target: Target | None = None
    action_tip: str | None = None
    explanation_tip: str | None = None
    requires: frozenset[Fact] = frozenset()
    results_in: frozenset[Fact] = frozenset()
    changes: tuple[WidgetChange, ...] = ()
    skipped_facts: tuple[str, ...] = ()
    """Facts the step caused that no phrase can express (not written)."""

    def to_step(self) -> Step:
        """Convert to a scenario step."""
        return Step(
            self.id,
            requires=self.requires,
            results_in=self.results_in,
            action=self.action,
            look=self.look,
            action_target=self.action_target,
            explanation_target=self.explanation_target,
            action_tip=self.action_tip,
            explanation_tip=self.explanation_tip,
            changes=self.changes,
        )


@dataclass(frozen=True)
class Preview:
    """Exactly what ``write`` would produce, and what is wrong with it. Nothing is on disk."""

    feature: str
    layout: str
    problems: tuple[str, ...]
    dropped: tuple[tuple[int, str], ...]
    skipped_facts: tuple[str, ...]
    scenario: Scenario | None

    @property
    def ok(self) -> bool:
        """Whether the draft made a scenario without problems."""
        return not self.problems and self.scenario is not None

    def to_json(self) -> dict[str, object]:
        """Return the preview as JSON-compatible data."""
        return {
            "ok": self.ok,
            "feature": self.feature,
            "layout": self.layout,
            "problems": list(self.problems),
            "dropped": [{"record": r, "reason": why} for r, why in self.dropped],
            "skipped_facts": list(self.skipped_facts),
        }


@dataclass(frozen=True)
class Draft:
    """A scenario being authored from recorded actions."""
    name: str
    steps: tuple[DraftStep, ...]
    start: frozenset[str] = frozenset()
    dropped: tuple[tuple[int, str], ...] = ()
    examples: tuple[Mapping[str, str], ...] = ()
    notes: tuple[str, ...] = field(default=(), compare=False)

    # -- editing: every method returns a new draft ------------------------------------------------
    def rename(self, name: str) -> Draft:
        """Return a copy with a new name."""
        return replace(self, name=name)

    def edit(self, step_id: str, **fields: object) -> Draft:
        """Change wording or targets of one step.

        The fields are ``action``, ``look``, ``explanation_target``, ``action_tip``,
        ``explanation_tip``, ``requires``, ``results_in`` and ``id``.
        ``explanation_target`` takes an address string.
        """
        allowed = {
            "action",
            "look",
            "explanation_target",
            "action_tip",
            "explanation_tip",
            "requires",
            "results_in",
            "id",
        }

        if unknown := set(fields) - allowed:
            raise ValueError(f"can't edit {sorted(unknown)}; choose from {sorted(allowed)}")

        index = self._index(step_id)

        if isinstance(fields.get("explanation_target"), str):
            fields["explanation_target"] = Target.parse_address(str(fields["explanation_target"]))

        steps = list(self.steps)
        steps[index] = replace(steps[index], **fields)  # type: ignore[arg-type]

        return replace(self, steps=tuple(steps))

    def drop(self, step_id: str, reason: str = "removed by the user") -> Draft:
        """Return a copy without the step, noting why its records were dropped."""
        index = self._index(step_id)
        gone = self.steps[index]
        dropped = self.dropped + tuple((r, reason) for r in gone.records)

        return replace(self, steps=self.steps[:index] + self.steps[index + 1 :], dropped=dropped)

    def generalize(self, slots: Mapping[str, str]) -> Draft:
        """Turn values into slots: ``{"shot": "sh0040"}`` makes ``<shot>`` plus an Examples row."""

        def sub(text: str) -> str:
            for slot, value in slots.items():
                text = re.sub(rf"(?<![\w-]){re.escape(value)}(?![\w-])", f"<{slot}>", text)

            return text

        def sub_optional(text: str | None) -> str | None:
            return None if text is None else sub(text)

        def fact(f: Fact) -> Fact:
            return Fact(f.name, tuple((k, sub(v)) for k, v in f.args))

        def target(t: Target | None) -> Target | None:
            return None if t is None else Target(t.widget, sub_optional(t.element))

        steps = tuple(
            replace(
                s,
                action_target=target(s.action_target) or s.action_target,
                explanation_target=target(s.explanation_target),
                action=sub_optional(s.action),
                look=sub_optional(s.look),
                action_tip=sub_optional(s.action_tip),
                explanation_tip=sub_optional(s.explanation_tip),
                requires=frozenset(map(fact, s.requires)),
                results_in=frozenset(map(fact, s.results_in)),
            )
            for s in self.steps
        )

        return replace(self, steps=steps, examples=(dict(slots),))

    # -- results ----------------------------------------------------------------------------------
    def scenario(self) -> Scenario:
        """Convert to a scenario."""
        return Scenario(
            self.name,
            tuple(s.to_step() for s in self.steps),
            start=self.start,
            examples=self.examples,
        )

    def preview(
        self, vocabulary: Vocabulary | None = None, catalog: Catalog | None = None
    ) -> Preview:
        """The files that would be written, checked by loading them back. Writes nothing.

        With a ``catalog``, widget ids and elements the app does not have are problems too.
        """
        vocab = vocabulary if vocabulary is not None else default_vocabulary()
        scenario = self.scenario()
        skipped = tuple(f for s in self.steps for f in s.skipped_facts)
        problems: list[str] = []

        if not self.steps:
            problems.append("the draft has no steps")

        try:
            feature = render_feature(scenario, vocab)
            layout = render_layout(scenario, f"{scenario_filename(self.name)}.feature")
        except WriteError as error:
            return Preview("", "", tuple(error.problems + problems), self.dropped, skipped, None)

        loaded = None

        if not problems:
            result = check_scenario_text(
                feature, layout, name=scenario_filename(self.name), vocabulary=vocab
            )
            problems.extend(_text(d) for d in result.diagnostics)

            if catalog:
                problems.extend(_text(d) for d in catalog.check(result.widget_refs))

            loaded = result.scenario

        return Preview(feature, layout, tuple(problems), self.dropped, skipped, loaded)

    def write(
        self,
        directory: Path | str,
        *,
        vocabulary: Vocabulary | None = None,
        overwrite: bool = False,
        catalog: Catalog | None = None,
    ) -> tuple[Path, Path]:
        """Write the reviewed draft. Refuses if the preview has problems."""
        preview = self.preview(vocabulary, catalog)

        if not preview.ok:
            raise WriteError(preview.problems)

        return write_scenario(
            self.scenario(), directory, vocabulary=vocabulary, overwrite=overwrite
        )

    def _index(self, step_id: str) -> int:
        for i, step in enumerate(self.steps):
            if step.id == step_id:
                return i

        raise KeyError(step_id)


def _screen_changes(before: Screen, after: Screen) -> tuple[WidgetChange, ...]:
    kind = WidgetChangeKind
    changes = [WidgetChange(kind.SHOW, w) for w in sorted(after.visible - before.visible)]
    changes += [WidgetChange(kind.HIDE, w) for w in sorted(before.visible - after.visible)]
    both = before.visible & after.visible
    changes += [
        WidgetChange(kind.COLLAPSE, w) for w in sorted((after.collapsed - before.collapsed) & both)
    ]
    changes += [
        WidgetChange(kind.EXPAND, w) for w in sorted((before.collapsed - after.collapsed) & both)
    ]

    return tuple(changes)


def _field(target: str) -> str:
    """``shot_list/filter[abc]`` -> ``shot_list/filter``."""
    return target.split("[", 1)[0]


def _same_state(a: ObservedState, b: ObservedState) -> bool:
    return (a.visible, a.collapsed, a.facts, dict(a.selection)) == (
        b.visible,
        b.collapsed,
        b.facts,
        dict(b.selection),
    )


def _text(diagnostic: Diagnostic) -> str:
    return str(diagnostic)


def _words(text: str) -> str:
    return _WORDS.sub(" ", text.replace("_", " ")).strip()


def _default_action(target: Target, value: str | None) -> str:
    element, key = target.element_address
    place = _words(target.widget)

    if value is not None:  # colint: ignore[API-006] - "" is not None
        return f'the user enters "{value}" in the {place}'

    if key:
        return f'the user selects "{key}" in the {place}'

    if element:
        return f"the user uses the {_words(element)} in the {place}"

    return f"the user uses the {place}"


def _step_id(target: Target, taken: set[str]) -> str:
    element, key = target.element_address
    base = "-".join(
        part for part in (_words(target.widget).replace(" ", "-"), element, key) if part
    )
    base = re.sub(r"[^\w.-]+", "-", base).strip("-") or "step"
    candidate, n = base, 2

    while candidate in taken:
        candidate, n = f"{base}-{n}", n + 1

    taken.add(candidate)

    return candidate


def _draft_steps(kept: Sequence[Record]) -> list[DraftStep]:
    """Turn the kept records into steps, each requiring what the previous one produced."""
    vocab = default_vocabulary()
    steps: list[DraftStep] = []
    taken: set[str] = set()
    baseline = kept[0].before if kept else ObservedState()
    previous_results: frozenset[Fact] = frozenset()

    for record in kept:
        target = Target.parse_address(record.target)
        # Runs from the previous kept step's end, so dropped records' effects are not lost.
        changes = _screen_changes(
            Screen(baseline.visible, baseline.collapsed),
            Screen(record.after.visible, record.after.collapsed),
        )
        added = record.after.facts - baseline.facts
        expressible = frozenset(f for f in added if vocab.render(f) is not None)
        skipped = tuple(sorted(str(f) for f in added - expressible))
        steps.append(
            DraftStep(
                id=_step_id(target, taken),
                records=(record.id,),
                action_target=target,
                value=record.value,
                action=_default_action(target, record.value),
                requires=previous_results,
                results_in=expressible,
                changes=changes,
                skipped_facts=skipped,
            )
        )
        previous_results = expressible
        baseline = record.after

    return steps


def _build_draft(records: Sequence[Record], name: str, chosen: bool = False) -> Draft:
    dropped: list[tuple[int, str]] = []
    kept: list[Record] = []

    for record in records:
        if "duplicate" in record.noise:
            dropped.append((record.id, "reported twice"))

            continue

        if "no_change" in record.noise and not chosen:  # a record the user picked is kept
            dropped.append((record.id, "changed nothing"))

            continue

        if kept and kept[-1].target == record.target and kept[-1].after is record.before:
            dropped.append((kept[-1].id, f"superseded by record {record.id} (same target)"))
            kept[-1] = replace(record, before=kept[-1].before)

            continue

        kept.append(record)

    steps = _draft_steps(kept)

    start = kept[0].before.visible if kept else frozenset()

    return Draft(name, tuple(steps), start, tuple(dropped))
