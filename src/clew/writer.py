"""Write a ``Scenario`` as the two files the loader reads (``.feature`` and ``.layout.yaml``).

The inverse of :mod:`clew.loader`. Loading what was written gives back the same scenario. Facts are
turned back into Gherkin phrases with :meth:`Vocabulary.render`; a fact no phrase can express is a
:class:`WriteError` (nothing is written). Placement hints (``next_to``) are kept.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from itertools import groupby
from pathlib import Path

import yaml

from clew.loader import LAYOUT_SUFFIX, SCENARIO_SCHEMA_VERSION
from clew.model import Fact, Scenario, Step, WidgetChange, WidgetChangeKind
from clew.telemetry import span, state_change
from clew.visibility import Visibility
from clew.vocabulary import Vocabulary, default_vocabulary

__all__ = ["WriteError", "render_feature", "render_layout", "scenario_filename", "write_scenario"]

_STEP_ID = re.compile(r"^[\w.-]+$")


class WriteError(ValueError):
    """The scenario can't be written as loadable files. ``problems`` lists every reason."""

    def __init__(self, problems: Iterable[str]) -> None:
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


# API-002: changing this signature would break callers.
def scenario_filename(name: str) -> str:  # colint: ignore[API-002]
    """A safe file stem for a scenario name (``"Open a shot!"`` -> ``open_a_shot``)."""
    stem = re.sub(r"[^\w]+", "_", name.strip().lower()).strip("_")

    return stem or "scenario"


def _phrases(facts: Iterable[Fact], vocab: Vocabulary, step: str, problems: list[str]) -> list[str]:
    out = []

    for fact in sorted(facts, key=str):
        text = vocab.render(fact)

        if text is None:
            problems.append(f"step {step!r}: no phrase in the vocabulary expresses {fact}")
        else:
            out.append(text)

    return out


def _doc_string(tip: str | None, problems: list[str], step: str) -> list[str]:
    if not tip:
        return []

    if '"""' in tip:
        problems.append(f"step {step!r}: a tip can't contain triple double quotes")

        return []

    return [
        '      """',
        *(f"      {line}" if line else "" for line in tip.splitlines()),
        '      """',
    ]


def _schema(scenario: Scenario) -> str:
    """Keep ordinary layouts compatible with existing 1.0.0 feature files."""
    if any(not step.repeatable or step.output_slots for step in scenario.steps):
        return SCENARIO_SCHEMA_VERSION

    return "1.0.0"


def _naming_problems(scenario: Scenario) -> list[str]:
    """Check the scenario name and that the step ids are usable and unique."""
    problems: list[str] = []

    if "\n" in scenario.name or not scenario.name.strip():
        problems.append("the scenario name must be one non-empty line")

    ids = [step.id for step in scenario.steps]

    for step_id in ids:
        if not _STEP_ID.match(step_id):
            problems.append(f"bad step id {step_id!r} (use letters, digits, _ . -)")

    if len(set(ids)) != len(ids):
        problems.append("step ids must be unique")

    return problems


def render_feature(scenario: Scenario, vocab: Vocabulary | None = None) -> str:
    """The ``.feature`` text. Raises :class:`WriteError` if it can't be expressed."""
    vocab = vocab if vocab is not None else default_vocabulary()
    problems = _naming_problems(scenario)

    outline = bool(scenario.examples)
    tag = scenario.visibility.to_tag()
    lines = [
        f"# __version__: {_schema(scenario)}",
        *([tag] if tag else []),
        f"Feature: {scenario.name}",
        "",
        f"  {'Scenario Outline' if outline else 'Scenario'}: {scenario.name}",
    ]

    for step in scenario.steps:
        lines.append(f"    # step: {step.id}")

        if not step.repeatable:
            if not step.action:
                problems.append(f"step {step.id!r}: repeatable: false requires an action")

            lines.append("    # repeatable: false")

        if any(text is not None for text in (
            step.repeat_message, step.repeat_confirm, step.repeat_confirm_tip,
        )):
            if step.repeatable:
                problems.append(f"step {step.id!r}: repeat wording requires repeatable: false")

            for field, value in (
                ("repeat-message", step.repeat_message), ("repeat-confirm", step.repeat_confirm),
                ("repeat-confirm-tip", step.repeat_confirm_tip),
            ):
                if field == "repeat-confirm-tip" and value is None:
                    continue

                if not value or not value.strip() or value.splitlines() != [value]:
                    problems.append(f"step {step.id!r}: {field} needs one nonblank line")
                else:
                    lines.append(f"    # {field}: {value.strip()}")

        tagged = [("example", phrase) for phrase in step.phrases]
        tagged += [(f"example({language})", phrase) for language, phrase in step.examples]

        for tag, phrase in tagged:
            if not phrase.strip() or phrase.splitlines() != [phrase]:
                problems.append(f"step {step.id!r} needs one non-empty line per request example")

            lines.append(f"    # {tag}: {phrase.strip()}")

        first = True

        def add(keyword: str, text: str, *, lines: list[str] = lines) -> None:
            lines.append(f"    {keyword} {text}")

        for text in _phrases(step.requires, vocab, step.id, problems):
            add("Given" if first else "And", text)
            first = False

        if step.action is not None:
            add("When", step.action)
            lines.extend(_doc_string(step.action_tip, problems, step.id))
        elif step.action_tip:
            problems.append(f"step {step.id!r}: an action tip needs an action line")

        outcomes = _phrases(step.results_in, vocab, step.id, problems)

        if step.look is not None:
            outcomes.append(step.look)  # the full line, "the user looks at ..." included
        elif step.explanation_tip:
            problems.append(f"step {step.id!r}: an explanation tip needs a look line")

        for index, text in enumerate(outcomes):
            add("Then" if index == 0 else "And", text)

            if step.look is not None and text == outcomes[-1] and index == len(outcomes) - 1:
                lines.extend(_doc_string(step.explanation_tip, problems, step.id))

    if outline:
        columns = list(dict.fromkeys(key for row in scenario.examples for key in row))
        rules = scenario.example_visibility or (Visibility(),) * len(scenario.examples)
        rows = zip(rules, scenario.examples, strict=True)

        for rule, group in groupby(rows, key=lambda pair: pair[0]):
            lines.append("")

            if tag := rule.to_tag():
                lines.append(f"    {tag}")

            lines += ["    Examples:", "      | " + " | ".join(columns) + " |"]

            for _, row in group:
                lines.append("      | " + " | ".join(row.get(c, "") for c in columns) + " |")

    if problems:
        raise WriteError(problems)

    return "\n".join(lines) + "\n"


def _show_value(changes: list[WidgetChange]) -> object:
    if any(c.next_to for c in changes):
        return {c.widget: ({"next_to": c.next_to} if c.next_to else None) for c in changes}

    return [c.widget for c in changes]


def _layout_body(step: Step) -> dict[str, object]:
    """Return one step's layout entry: who performs it, its targets and widget changes."""
    body: dict[str, object] = {}

    if step.user_input:
        body["perform"] = "user"
    elif step.wait_for_result:
        body["perform"] = "wait"

    if step.action_target is not None:
        body["action"] = str(step.action_target)

    if step.explanation_target is not None:
        body["explanation"] = str(step.explanation_target)

    for kind in WidgetChangeKind:
        changes = [c for c in step.changes if c.kind is kind]

        if changes:
            body[kind.value] = (
                _show_value(changes)
                if kind is WidgetChangeKind.SHOW
                else [c.widget for c in changes]
            )

    return body


def _layout_document(scenario: Scenario, feature_name: str) -> dict[str, object]:
    """Build the whole layout document: header, chunks, starting widgets and steps."""
    document: dict[str, object] = {
        "__version__": _schema(scenario),
        "feature": feature_name,
        "scenario": scenario.name,
    }

    if scenario.chunks:
        document["chunks"] = {chunk.name: list(chunk.step_ids) for chunk in scenario.chunks}

    document["start"] = sorted(scenario.start)
    document["steps"] = {step.id: _layout_body(step) for step in scenario.steps}

    return document


def render_layout(scenario: Scenario, feature_name: str) -> str:
    """The ``.layout.yaml`` text for ``scenario`` (its feature file is called ``feature_name``)."""
    document = _layout_document(scenario, feature_name)

    return yaml.safe_dump(document, sort_keys=False, default_flow_style=None, allow_unicode=True)


def write_scenario(
    scenario: Scenario,
    directory: Path | str,
    *,
    name: str | None = None,
    vocabulary: Vocabulary | None = None,
    overwrite: bool = False,
) -> tuple[Path, Path]:
    """Write ``name.feature`` and ``name.layout.yaml`` into ``directory`` and return both paths.

    ``name`` defaults to a file-safe form of the scenario name. Existing files are never replaced
    unless ``overwrite`` is set. Nothing is written if the text can't be produced.
    """
    directory = Path(directory)
    stem = scenario_filename(name if name is not None else scenario.name)
    feature_path = directory / f"{stem}.feature"
    layout_path = directory / f"{stem}{LAYOUT_SUFFIX}"

    if not overwrite and (feature_path.exists() or layout_path.exists()):
        raise WriteError([f"{feature_path.name} already exists"])

    feature_text = render_feature(scenario, vocabulary)
    layout_text = render_layout(scenario, feature_path.name)

    with span("clew.write.scenario", clew_path=feature_path.as_posix(), clew_overwrite=overwrite):
        directory.mkdir(parents=True, exist_ok=True)
        feature_path.write_text(feature_text, encoding="utf-8")
        layout_path.write_text(layout_text, encoding="utf-8")
        state_change("scenario.file", None, feature_path.name)

    return feature_path, layout_path
