"""Load scenarios from ``name.feature`` (Gherkin words) + ``name.layout.yaml`` (screen sidecar).

The format is described in AGENTS.md ("Scenario format"). In short:

- ``# step: <id>`` comments in the ``.feature`` start a step; every Gherkin line until the next
  anchor belongs to it.
- ``# example: ...`` comments under an anchor give plain ways to request that step.
- ``Given`` lines are *requires*, ``When`` is the action (doc string = action tip),
  ``Then the user looks at ...`` is the look (doc string = explanation tip), and other
  ``Then`` lines
  are *results in*. ``And`` / ``But`` / ``*`` continue the previous keyword of the same step.
- *requires* / *results in* lines are turned into facts by a ``Vocabulary``.
- One ``Scenario`` or ``Scenario Outline`` per file; ``Examples`` columns are the data slots.
  Slots stay as ``<name>`` placeholders in the loaded ``Scenario``.

Problems are collected as ``Diagnostic``s (``file:line: message``). ``load_scenario`` and
``load_library`` raise ``ScenarioError`` holding all of them; ``check_scenario`` returns them.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from difflib import get_close_matches
from pathlib import Path
from types import MappingProxyType
from typing import cast

import yaml
from gherkin.dialect import DIALECTS
from gherkin.errors import CompositeParserException, ParserException
from gherkin.parser import Parser
from gherkin.parser_types import BackgroundEnvelope, RuleEnvelope, ScenarioEnvelope, Tag
from gherkin.parser_types import Step as GherkinStep

from clew.model import Chunk, Fact, Scenario, Step, Target, WidgetChange, WidgetChangeKind
from clew.schemes import parse_reference
from clew.telemetry import annotate, span
from clew.visibility import Visibility, parse_visibility_tag
from clew.vocabulary import UnknownPhrase, Vocabulary, default_vocabulary

__all__ = [
    "LAYOUT_SUFFIX",
    "SCENARIO_SCHEMA_VERSION",
    "Diagnostic",
    "LoadResult",
    "ScenarioError",
    "WidgetRef",
    "check_scenario",
    "check_scenario_text",
    "find_scenarios",
    "load_library",
    "load_scenario",
    "parse_library",
    "parse_scenario",
]

LAYOUT_SUFFIX = ".layout.yaml"
SCENARIO_SCHEMA_VERSION = "1.1.0"
_VERSION_COMMENT = re.compile(r"^#\s*__version__:\s*(.*?)\s*$")
_LOOK_PREFIX = "the user looks at "

_ANCHOR = re.compile(r"^#\s*step:\s*(.*?)\s*$")
_STEP_ID = re.compile(r"^[\w.-]+$")
_EXAMPLE = re.compile(r"example(?:\(\s*([^()\s]*)\s*\))?")
_REPEAT = ("repeatable", "repeat-message", "repeat-confirm", "repeat-confirm-tip")
_SLOT = re.compile(r"<([^<>\s]+)>")
_NULL_TAG = "tag:yaml.org,2002:null"
_TOP_KEYS = {"version", "__version__", "feature", "scenario", "widgets", "chunks", "start", "steps"}
_RENAMED_STEP_KEYS = MappingProxyType({"blue": "action", "orange": "explanation"})
_STEP_KEYS = {"perform", "action", "explanation", *(kind.value for kind in WidgetChangeKind)}


@dataclass(frozen=True)
class Diagnostic:
    """One problem found while loading or linting, located as ``path:line``."""

    path: Path
    line: int | None
    message: str

    def __str__(self) -> str:
        """Format as ``path:line: message``."""
        where = f"{self.path}:{self.line}" if self.line else f"{self.path}"

        return f"{where}: {self.message}"


class ScenarioError(Exception):
    """Raised when scenarios fail to load. ``diagnostics`` lists every problem found."""

    def __init__(self, diagnostics: list[Diagnostic]) -> None:
        """Keep every diagnostic and join them into the message."""
        self.diagnostics = tuple(diagnostics)
        super().__init__("\n".join(str(d) for d in diagnostics))


@dataclass(frozen=True)
class WidgetRef:
    """A widget id (and optional element) used by a sidecar, with where it was written."""

    widget: str
    element: str | None
    path: Path
    line: int | None
    reference: str | None = None
    """The scheme-qualified target (``qml:...#w/row``, ``foo.Fizz/row``) when it names source
    instead of a catalog id; ``widget`` and ``element`` are then the short ids."""


@dataclass
class LoadResult:
    """What ``check_scenario`` found. ``scenario`` is None if there were errors."""

    scenario: Scenario | None
    diagnostics: list[Diagnostic] = field(default_factory=list)
    widget_refs: list[WidgetRef] = field(default_factory=list)


# --------------------------------------------------------------------------- feature parsing


@dataclass
class _StepText:
    id: str
    line: int
    requires: list[Fact] = field(default_factory=list)
    results_in: list[Fact] = field(default_factory=list)
    action: str | None = None
    action_line: int | None = None
    action_tip: str | None = None
    look: str | None = None
    look_line: int | None = None
    explanation_tip: str | None = None
    slots: set[str] = field(default_factory=set)
    inputs: dict[str, int] = field(default_factory=dict)
    outputs: dict[str, int] = field(default_factory=dict)
    directives: dict[str, tuple[str, int]] = field(default_factory=dict)
    phrases: dict[str, int] = field(default_factory=dict)
    examples: dict[tuple[str, str], int] = field(default_factory=dict)

    def directive(self, tag: str) -> str | None:
        """Return the value without its source line once diagnostics are complete."""
        return self.directives[tag][0] if tag in self.directives else None


@dataclass
class _Feature:
    name: str
    line: int
    outline: bool
    columns: list[str] | None
    columns_line: int | None
    rows: list[dict[str, str]]
    steps: list[_StepText]
    visibility: Visibility
    example_visibility: tuple[Visibility, ...]
    version: tuple[str, int] | None = None


class _Collector:
    def __init__(self) -> None:
        self.diagnostics: list[Diagnostic] = []

    def error(self, path: Path, line: int | None, message: str) -> None:
        self.diagnostics.append(Diagnostic(path, line, message))


# --------------------------------------------------------------------------- sidecar parsing


@dataclass
class _LayoutStep:
    line: int
    user_input: bool = False
    wait_for_result: bool = False
    action_target: tuple[str, int] | None = None
    explanation_target: tuple[str, int] | None = None
    changes: list[tuple[WidgetChange, int]] = field(default_factory=list)


@dataclass
class _Layout:
    version: tuple[str, int] | None = None
    legacy_version_line: int | None = None
    feature: tuple[str, int] | None = None
    scenario: tuple[str, int] | None = None
    chunks: list[tuple[str, int, list[tuple[str, int]]]] = field(default_factory=list)
    start: list[tuple[str, int]] = field(default_factory=list)
    steps: dict[str, _LayoutStep] = field(default_factory=dict)
    widgets: dict[str, tuple[str, int]] = field(default_factory=dict)
    # (short id, scheme-qualified source or None, line) for every widget named outside targets.
    refs: list[tuple[str, str | None, int]] = field(default_factory=list)


def _visibility(
    tags: list[Tag], path: Path, out: _Collector, *, example: bool = False
) -> Visibility:
    rules = [tag for tag in tags if tag["name"].startswith(("@only:", "@hide:"))]

    if len(rules) > 1:
        out.error(path, rules[1]["location"]["line"], "use only one visibility tag per item")

    if not rules:
        return Visibility()

    tag = rules[0]

    try:
        return parse_visibility_tag(tag["name"], example=example)
    except ValueError as exc:
        out.error(path, tag["location"]["line"], str(exc))

        return Visibility()


def _repeat_directive(tag: str, colon: str) -> bool:
    """Catch near-miss directives without treating ordinary comments as settings."""
    if tag.lower().startswith(("repeatable", "repeat-", "repeat_")):
        return True

    return bool(colon and get_close_matches(tag.lower(), _REPEAT, n=1, cutoff=0.82))


def _check_repeat(
    step: _StepText, columns: list[str], path: Path, out: _Collector, strict: bool,
) -> None:
    """A prompt belongs to one protected action. Only strict lint requires wording."""
    fields = step.directives

    if not fields:
        return

    policy, line = fields.get("repeatable", ("true", step.line))
    prefix = f"step {step.id!r}: "

    if policy not in {"true", "false"}:
        out.error(path, line, prefix + f"repeatable expects true or false, got {policy!r}")

    if policy == "false" and not step.action:
        out.error(path, line, prefix + "repeatable: false requires a When action")

    prompts = _REPEAT[1:]

    if policy == "false" and (strict or any(tag in fields for tag in prompts)):
        required = prompts if strict else ("repeat-message", "repeat-confirm")
        missing = [f"# {tag}:" for tag in required if tag not in fields]

        if missing:
            mode = " with --strict" if strict else ""
            out.error(path, line, prefix + f"requires {' and '.join(missing)}{mode}")

    for tag in prompts:
        if tag not in fields:
            continue

        value, line = fields[tag]

        if policy != "false":
            out.error(path, line, prefix + f"{tag} requires # repeatable: false")

        if not value:
            out.error(path, line, prefix + f"{tag} requires nonblank text")

        if tag == "repeat-confirm":
            if "<" in value or ">" in value:
                out.error(path, line, prefix + "repeat-confirm must be literal text without slots")

            continue

        if any(c in _SLOT.sub("", value) for c in "<>"):
            out.error(path, line, prefix + f"{tag} expects <slot> placeholders")

        for name in _SLOT.findall(value):
            if name not in columns:
                out.error(
                    path, line,
                    prefix + f"{tag} uses unknown input <{name}>, expected {columns}",
                )


def _parse_feature(
    path: Path, vocab: Vocabulary, out: _Collector, text: str | None = None
) -> _Feature | None:
    try:
        with span("clew.load.feature", clew_path=path.as_posix()):
            doc = Parser().parse(path.read_text(encoding="utf-8") if text is None else text)
    except OSError as exc:
        out.error(path, None, f"cannot read feature file: {exc}")

        return None
    except (CompositeParserException, ParserException) as exc:
        errors = getattr(exc, "errors", None) or [exc]

        for err in errors:
            location = getattr(err, "location", None) or {}
            out.error(path, location.get("line"), f"Gherkin syntax error: {err}")

        return None

    feature = doc.get("feature")

    if not feature:
        out.error(path, None, "no Feature in file")

        return None

    scenarios = []

    for child in feature["children"]:
        if "scenario" in child:
            scenarios.append(cast(ScenarioEnvelope, child)["scenario"])
        else:
            kind = "Background" if "background" in child else "Rule"
            node = (
                cast(BackgroundEnvelope, child)["background"]
                if kind == "Background"
                else cast(RuleEnvelope, child)["rule"]
            )
            line = node["location"]["line"]
            out.error(path, line, f"{kind} is not supported in scenario files")

    if len(scenarios) != 1:
        out.error(
            path,
            feature["location"]["line"],
            f"expected exactly one Scenario or Scenario Outline, found {len(scenarios)}",
        )

        return None

    scenario = scenarios[0]
    scenario_line = scenario["location"]["line"]
    outline = bool(scenario["examples"]) or "Outline" in scenario["keyword"]
    visibility = _visibility([*feature["tags"], *scenario["tags"]], path, out)

    # Examples -> slot columns and rows.
    columns: list[str] | None = None
    columns_line: int | None = None
    rows: list[dict[str, str]] = []
    row_visibility: list[Visibility] = []

    for examples in scenario["examples"]:
        rule = _visibility(examples["tags"], path, out, example=True)
        header = examples.get("tableHeader")

        if header is None:
            out.error(path, examples["location"]["line"], "Examples table has no header row")

            continue

        names = [cell["value"] for cell in header["cells"]]

        if columns is None:  # colint: ignore[API-006] - empty is not None
            columns, columns_line = names, header["location"]["line"]
        elif names != columns:
            out.error(
                path,
                header["location"]["line"],
                f"Examples columns {names} differ from the first table's {columns}",
            )

        for row in examples.get("tableBody", []):
            rows.append(dict(zip(names, (cell["value"] for cell in row["cells"]), strict=True)))
            row_visibility.append(rule)

    if outline and columns is None:  # colint: ignore[API-006] - empty is not None
        out.error(path, scenario_line, "Scenario Outline has no Examples table")

    examples_line = min((e["location"]["line"] for e in scenario["examples"]), default=None)

    # Anchors.
    anchors: list[tuple[int, str]] = []
    seen: dict[str, int] = {}

    for comment in doc.get("comments", []):
        match = _ANCHOR.match(comment["text"].strip())

        if not match:
            continue

        line, step_id = comment["location"]["line"], match.group(1)

        if not _STEP_ID.match(step_id):
            out.error(path, line, f"bad step id {step_id!r} (use letters, digits, _ . -)")

            continue

        if line < scenario_line or (examples_line is not None and line > examples_line):
            out.error(path, line, f"step anchor {step_id!r} is outside the scenario's steps")

            continue

        if step_id in seen:
            out.error(
                path, line, f"duplicate step anchor {step_id!r} (first on line {seen[step_id]})"
            )

            continue

        seen[step_id] = line
        anchors.append((line, step_id))

    anchors.sort()

    if not anchors:
        out.error(path, scenario_line, "scenario has no '# step: <id>' anchors")

    steps = [_StepText(step_id, line) for line, step_id in anchors]

    for comment in doc.get("comments", []):
        tag, sep, value = comment["text"].strip().removeprefix("#").partition(":")
        tag = tag.strip()
        line = comment["location"]["line"]

        if _repeat_directive(tag, sep):
            owner = next((s for s in reversed(steps) if s.line < line), None)

            if not sep or tag not in _REPEAT:
                out.error(path, line, f"bad directive {tag!r}, expected one of {_REPEAT} and ':'")
            elif owner is None or (examples_line is not None and line >= examples_line):
                out.error(path, line, f"{tag} must follow a step anchor before Examples")
            elif any(owner.line < s["location"]["line"] < line for s in scenario["steps"]):
                out.error(path, line, f"put {tag} directly under # step: {owner.id}")
            elif tag in owner.directives:
                out.error(path, line, f"step {owner.id!r}: duplicate {tag} directive")
            else:
                owner.directives[tag] = value.strip(), line

            continue

        example = _EXAMPLE.fullmatch(tag)

        if not example or not sep:
            continue

        language = example[1]

        if language is not None and language not in DIALECTS:
            out.error(path, line, f"unknown language {language!r} in a request example")

            continue

        owner = next((s for s in reversed(steps) if s.line < line), None)

        if owner is None or (examples_line is not None and line >= examples_line):
            out.error(path, line, "request example must follow a step anchor before Examples")
        elif not value.strip():
            out.error(path, line, "empty request example")
        else:
            if language is None:
                owner.phrases.setdefault(value.strip(), line)
            else:
                owner.examples.setdefault((language, value.strip()), line)

    previous_kind: dict[str, str] = {}

    for gherkin_step in scenario["steps"]:
        line = gherkin_step["location"]["line"]
        owner = None

        for candidate in steps:
            if candidate.line < line:
                owner = candidate

        if owner is None:
            if anchors:
                out.error(path, line, "Gherkin step before the first '# step:' anchor")

            continue

        _add_line(path, owner, gherkin_step, previous_kind, vocab, out)

    version = None

    for comment in doc["comments"]:
        if match := _VERSION_COMMENT.fullmatch(comment["text"].strip()):
            line = comment["location"]["line"]

            if version is not None:
                out.error(path, line, "duplicate __version__ declaration")
            elif line >= feature["location"]["line"]:
                out.error(path, line, "__version__ must appear before Feature")
            else:
                version = (match[1], line)

    return _Feature(
        scenario["name"], scenario_line, outline, columns, columns_line, rows, steps, visibility,
        tuple(row_visibility) if any(rule.features for rule in row_visibility) else (), version,
    )


def _add_line(
    path: Path,
    step: _StepText,
    gherkin_step: GherkinStep,
    previous_kind: dict[str, str],
    vocab: Vocabulary,
    out: _Collector,
) -> None:
    line = gherkin_step["location"]["line"]
    text: str = gherkin_step["text"]
    kind: str = gherkin_step["keywordType"]
    keyword = gherkin_step["keyword"].strip()

    if kind in ("Conjunction", "Unknown"):
        if step.id not in previous_kind:
            out.error(
                path, line, f"'{keyword}' has no Given/When/Then before it in step {step.id!r}"
            )

            return

        kind = previous_kind[step.id]

    previous_kind[step.id] = kind

    doc_string = gherkin_step.get("docString")
    tip = doc_string["content"] if doc_string else None

    if gherkin_step.get("dataTable"):
        out.error(path, line, "data tables are not supported in scenario steps")

    slots = set(_SLOT.findall(text))

    if tip:
        slots.update(_SLOT.findall(tip))

    step.slots.update(slots)

    is_look = kind == "Outcome" and text.startswith(_LOOK_PREFIX)

    if kind == "Action" or is_look:
        for slot in slots:
            step.inputs.setdefault(slot, line)

        role = "When" if kind == "Action" else "'the user looks at'"

        if (step.action if kind == "Action" else step.look) is not None:
            out.error(path, line, f"step {step.id!r} has more than one {role} line")

            return

        if kind == "Action":
            step.action, step.action_line, step.action_tip = text, line, tip
        else:
            step.look, step.look_line, step.explanation_tip = text, line, tip

        return

    if tip is not None:
        out.error(path, line, "doc strings (tips) belong on When or 'the user looks at' lines only")

    try:
        fact, outputs = vocab.parse_result(text)
    except UnknownPhrase as exc:
        out.error(path, line, f"unknown fact phrasing: {text!r} ({exc})")

        return

    if kind == "Outcome":
        for key in sorted(outputs):
            value = fact.kwargs[key]
            match = _SLOT.fullmatch(value)

            if not match:
                out.error(path, line, f"output {key!r} requires a <slot>, got {value!r}")

                continue

            name = match[1]

            if name in step.outputs:
                out.error(path, line, f"duplicate output <{name}> in step {step.id!r}")

            step.outputs[name] = line
            slots.discard(name)

    for slot in slots:
        step.inputs.setdefault(slot, line)

    (step.requires if kind == "Context" else step.results_in).append(fact)


def _line(node: yaml.Node) -> int:
    return node.start_mark.line + 1


def _is_null(node: yaml.Node) -> bool:
    return isinstance(node, yaml.ScalarNode) and node.tag == _NULL_TAG


def _items(
    path: Path, node: yaml.Node, what: str, out: _Collector
) -> Iterator[tuple[str, int, yaml.Node]]:
    """Mapping entries as (key, line, value node); reports non-mappings and duplicate keys."""
    if _is_null(node):
        return

    if not isinstance(node, yaml.MappingNode):
        out.error(path, _line(node), f"{what} must be a mapping")

        return

    seen: set[str] = set()

    for key_node, value_node in node.value:
        if not isinstance(key_node, yaml.ScalarNode):
            out.error(path, _line(key_node), f"{what}: keys must be plain names")

            continue

        if key_node.value in seen:
            out.error(path, _line(key_node), f"{what}: duplicate key {key_node.value!r}")

            continue

        seen.add(key_node.value)

        yield key_node.value, _line(key_node), value_node


def _string(path: Path, node: yaml.Node, what: str, out: _Collector) -> tuple[str, int] | None:
    if isinstance(node, yaml.ScalarNode) and not _is_null(node) and node.value:
        return node.value, _line(node)

    out.error(path, _line(node), f"{what} must be a non-empty string")

    return None


def _string_list(path: Path, node: yaml.Node, what: str, out: _Collector) -> list[tuple[str, int]]:
    if isinstance(node, yaml.ScalarNode) and not _is_null(node):
        nodes = [node]  # allow a single bare string
    elif isinstance(node, yaml.SequenceNode):
        nodes = node.value
    else:
        out.error(path, _line(node), f"{what} must be a list of strings")

        return []

    return [s for s in (_string(path, n, f"{what} entry", out) for n in nodes) if s]


def _parse_layout(path: Path, out: _Collector, text: str | None = None) -> _Layout | None:
    try:
        with span("clew.load.layout", clew_path=path.as_posix()):
            root = yaml.compose(
                path.read_text(encoding="utf-8") if text is None else text, Loader=yaml.SafeLoader
            )
    except OSError as exc:
        out.error(path, None, f"cannot read layout sidecar: {exc}")

        return None
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        out.error(path, mark.line + 1 if mark else None, f"YAML error: {exc}")

        return None

    layout = _Layout()

    if root is None:
        out.error(path, None, "layout sidecar is empty")

        return layout

    for key, line, value in _items(path, root, "layout sidecar", out):
        if key not in _TOP_KEYS:
            out.error(path, line, f"unknown key {key!r} (expected one of {sorted(_TOP_KEYS)})")
        elif key == "version":
            layout.legacy_version_line = line

            if not (isinstance(value, yaml.ScalarNode) and value.value == "1"):
                out.error(path, line, "unsupported layout version (expected 1)")
        elif key == "__version__":
            layout.version = _string(path, value, key, out)
        elif key in ("feature", "scenario"):
            setattr(layout, key, _string(path, value, key, out))
        elif key == "widgets":
            for alias, alias_line, target in _items(path, value, "widgets", out):
                written = _string(path, target, alias, out)

                if written is not None:
                    layout.widgets[alias] = (written[0], alias_line)
        elif key == "start":
            layout.start = _string_list(path, value, "start", out)
        elif key == "chunks":
            for name, chunk_line, ids in _items(path, value, "chunks", out):
                layout.chunks.append((name, chunk_line, _string_list(path, ids, name, out)))
        else:
            for step_id, step_line, body in _items(path, value, "steps", out):
                layout.steps[step_id] = _parse_layout_step(path, step_id, step_line, body, out)

    _canonicalize(layout, path, out)

    return layout


def _alias_problem(alias: str, written: str) -> str | None:
    """Say why a ``widgets:`` alias cannot be used, or ``None`` if it can."""
    problem = None

    if not re.fullmatch(r"\w+", alias):
        problem = f"widget alias {alias!r} must be letters, digits and underscores"
    else:
        try:
            ref = parse_reference(written)
        except ValueError as exc:
            problem = str(exc)
        else:
            if ref.source is None:
                problem = (
                    f"widget alias {alias!r}: {written!r} is neither a 'scheme:location' "
                    f"nor a dotted Python class path"
                )
            elif ref.element is not None:
                problem = f"widget alias {alias!r} must name a widget, not an element"

    return problem


def _shorten_widgets(layout: _Layout) -> None:
    """Swap every widget in the sidecar for its short id and record the sources."""
    aliases = layout.widgets

    def resolve(text: str, line: int) -> str:
        widget, source = _widget_id(text, aliases)

        if source is not None:
            layout.refs.append((widget, source, line))

        return widget

    layout.start = [(resolve(widget, line), line) for widget, line in layout.start]

    for step in layout.steps.values():
        step.changes = [
            (
                replace(
                    change,
                    widget=resolve(change.widget, line),
                    next_to=resolve(change.next_to, line) if change.next_to else None,
                ),
                line,
            )
            for change, line in step.changes
        ]


def _canonicalize(layout: _Layout, path: Path, out: _Collector) -> None:
    """Check ``widgets:`` aliases, then turn every widget written in the sidecar into its short id.

    A scheme-qualified widget (``qml:...``, ``foo.Fizz``) or an alias for one becomes its short
    id, and the source it names is kept in ``layout.refs`` for ``clew lint`` to verify.
    """
    for alias, (written, line) in list(layout.widgets.items()):
        problem = _alias_problem(alias, written)

        if problem:
            out.error(path, line, problem)
            del layout.widgets[alias]

    _shorten_widgets(layout)


def _widget_id(text: str, aliases: dict[str, tuple[str, int]]) -> tuple[str, str | None]:
    """The short widget id for a written widget, and the source it names (if any)."""
    if text in aliases:
        return text, aliases[text][0]

    try:
        ref = parse_reference(text)
    except ValueError:
        return text, None

    return ref.widget, ref.source


def _target(text: str, aliases: dict[str, tuple[str, int]]) -> Target:
    head, _, element = text.partition("/")

    if head in aliases:
        return Target(head, element or None, aliases[head][0])

    return Target.parse(text)


def _parse_layout_step(
    path: Path, step_id: str, line: int, node: yaml.Node, out: _Collector
) -> _LayoutStep:
    step = _LayoutStep(line)

    for key, key_line, value in _items(path, node, f"step {step_id!r}", out):
        if key not in _STEP_KEYS:
            new_key = _RENAMED_STEP_KEYS.get(key)
            renamed = f"; it was renamed to {new_key!r}" if new_key else ""
            out.error(path, key_line, f"unknown key {key!r} in step {step_id!r}{renamed}")
        elif key == "perform":
            who = _string(path, value, f"{step_id}.perform", out)

            if who:
                if who[0] not in {"user", "wait"}:
                    out.error(path, key_line, "perform must be 'user' or 'wait' when specified")

                step.user_input = who[0] == "user"
                step.wait_for_result = who[0] == "wait"
        elif key in ("action", "explanation"):
            setattr(step, f"{key}_target", _string(path, value, f"{step_id}.{key}", out))
        elif key == "show" and isinstance(value, yaml.MappingNode):
            for widget, widget_line, hint in _items(path, value, f"{step_id}.show", out):
                next_to = None

                for hint_key, hint_line, hint_value in _items(path, hint, widget, out):
                    if hint_key != "next_to":
                        out.error(path, hint_line, f"unknown placement hint {hint_key!r}")
                    elif found := _string(path, hint_value, "next_to", out):
                        next_to = found[0]

                change = WidgetChange(WidgetChangeKind.SHOW, widget, next_to)
                step.changes.append((change, widget_line))
        else:
            kind = WidgetChangeKind(key)

            for widget, widget_line in _string_list(path, value, f"{step_id}.{key}", out):
                step.changes.append((WidgetChange(kind, widget), widget_line))

    return step


# --------------------------------------------------------------------------- combining


def _element_name(element: str | None) -> str | None:
    """``row[<shot>]`` -> ``row``; ``panel/button`` -> ``panel``."""
    if element is None:  # colint: ignore[API-006] - "" is not None
        return None

    return element.split("/", 1)[0].split("[", 1)[0]


def check_scenario(
    feature_path: Path | str,
    layout_path: Path | str | None = None,
    *,
    vocabulary: Vocabulary | None = None,
    require_version: bool = False,
    strict: bool = False,
) -> LoadResult:
    """Load one scenario, collecting every problem instead of stopping at the first.

    ``layout_path`` defaults to the ``.layout.yaml`` next to the feature file.
    """
    feature_path = Path(feature_path)
    layout_path = Path(layout_path) if layout_path else _layout_for(feature_path)

    return _check(
        feature_path, layout_path, vocabulary, require_version=require_version, strict=strict,
    )


def check_scenario_text(
    feature_text: str,
    layout_text: str,
    *,
    name: str = "scenario",
    vocabulary: Vocabulary | None = None,
    require_version: bool = False,
    strict: bool = False,
) -> LoadResult:
    """Like ``check_scenario`` but from the two texts, for hosts that don't keep files.

    ``name`` stands in for the file stem in messages (``name.feature``). The ``feature:`` line
    of the layout text must name ``name.feature`` if it has one.
    """
    feature_path = Path(f"{name}.feature")

    return _check(
        feature_path, _layout_for(feature_path), vocabulary, feature_text, layout_text,
        require_version=require_version, strict=strict,
    )


def parse_scenario(
    feature_text: str,
    layout_text: str,
    *,
    name: str = "scenario",
    vocabulary: Vocabulary | None = None,
) -> Scenario:
    """Load one scenario from its ``.feature`` and ``.layout.yaml`` text.

    Raises ``ScenarioError`` listing all problems. The inverse of ``render_feature`` and
    ``render_layout``.
    """
    result = check_scenario_text(feature_text, layout_text, name=name, vocabulary=vocabulary)

    if result.scenario is None:
        raise ScenarioError(result.diagnostics)

    return result.scenario


def _check_library(
    texts: Mapping[str, tuple[str, str]], vocabulary: Vocabulary | None
) -> tuple[list[Diagnostic], dict[str, Scenario]]:
    """Check every scenario, keeping all problems and each scenario that loaded."""
    library: dict[str, Scenario] = {}
    diagnostics: list[Diagnostic] = []

    for key, (feature_text, layout_text) in texts.items():
        result = check_scenario_text(
            feature_text, layout_text, name=key.rsplit("/", 1)[-1], vocabulary=vocabulary
        )
        diagnostics.extend(result.diagnostics)

        if result.scenario is not None:
            library[key] = result.scenario

    return diagnostics, library


def parse_library(
    texts: Mapping[str, tuple[str, str]], *, vocabulary: Vocabulary | None = None
) -> dict[str, Scenario]:
    """Load many scenarios from ``{key: (feature_text, layout_text)}`` (a backend, a database...).

    Keys are used as the scenario keys. Raises ``ScenarioError`` listing every problem.
    """
    diagnostics, library = _check_library(texts, vocabulary)

    if diagnostics:
        raise ScenarioError(diagnostics)

    return library


def _check(
    feature_path: Path,
    layout_path: Path,
    vocabulary: Vocabulary | None,
    feature_text: str | None = None,
    layout_text: str | None = None,
    *,
    require_version: bool = False,
    strict: bool = False,
) -> LoadResult:
    vocab = vocabulary if vocabulary is not None else default_vocabulary()
    out = _Collector()
    result = LoadResult(None, out.diagnostics)

    feature = _parse_feature(feature_path, vocab, out, feature_text)

    if layout_text is None and not layout_path.exists():  # colint: ignore[API-006] - "" is not None
        out.error(feature_path, None, f"missing layout sidecar {layout_path.name}")

        return result

    layout = _parse_layout(layout_path, out, layout_text)

    if feature is None or layout is None:
        return result

    lp, fp = layout_path, feature_path
    # Readers predating 1.1 silently ignore Gherkin comments, including repeat protection.
    needs_current = any(s.directive("repeatable") == "false" or s.outputs for s in feature.steps)

    if require_version or needs_current or feature.version or layout.version:
        for path, declaration in ((fp, feature.version), (lp, layout.version)):
            if declaration is None:
                out.error(path, None, f"missing __version__ (expected {SCENARIO_SCHEMA_VERSION})")
            elif declaration[0] != SCENARIO_SCHEMA_VERSION and (
                needs_current or declaration[0] != "1.0.0"
            ):
                out.error(
                    path, declaration[1],
                    f"unsupported __version__ {declaration[0]!r} "
                    f"(expected {SCENARIO_SCHEMA_VERSION})",
                )

        if feature.version and layout.version and feature.version[0] != layout.version[0]:
            out.error(lp, layout.version[1], "__version__ must match the feature")

        if layout.legacy_version_line is not None:
            out.error(lp, layout.legacy_version_line, "use __version__ in place of version")

    if layout.feature and layout.feature[0] != fp.name:
        out.error(lp, layout.feature[1], f"feature: {layout.feature[0]!r} but file is {fp.name!r}")

    if layout.scenario and layout.scenario[0] != feature.name:
        out.error(
            lp,
            layout.scenario[1],
            f"scenario: {layout.scenario[0]!r} does not match the feature's {feature.name!r}",
        )

    refs = result.widget_refs
    sources = {(widget, line): source for widget, source, line in layout.refs}

    for widget, line in layout.start:
        refs.append(WidgetRef(widget, None, lp, line, sources.get((widget, line))))

    # Anchor <-> sidecar entry, both ways.
    anchor_ids = {s.id for s in feature.steps}

    for step_id, orphan in layout.steps.items():
        if step_id not in anchor_ids:
            out.error(
                lp, orphan.line, f"step {step_id!r} has no '# step: {step_id}' anchor in {fp.name}"
            )

    slots_used: dict[str, tuple[Path, int]] = {}
    producers: dict[str, str] = {}
    columns = feature.columns or []
    steps: list[Step] = []

    for text in feature.steps:
        _check_repeat(text, columns, fp, out, strict)

        if text.outputs and not text.action:
            out.error(fp, text.line, f"step {text.id!r} needs a When to generate outputs")

        for name, line in text.outputs.items():
            if name in producers:
                out.error(fp, line, f"output <{name}> already produced by {producers[name]!r}")
            elif name in slots_used or name in text.inputs:
                path, first = slots_used.get(name, (fp, text.inputs.get(name, line)))
                out.error(path, first, f"output <{name}> used before step {text.id!r} produces it")

            if name in columns:
                out.error(fp, feature.columns_line, f"output <{name}> cannot be an Examples input")

            producers[name] = text.id

        entry = layout.steps.get(text.id)

        if entry is None:
            out.error(fp, text.line, f"step {text.id!r} has no entry under 'steps:' in {lp.name}")
            entry = _LayoutStep(text.line)

        for slot in text.slots:
            slots_used.setdefault(slot, (fp, text.line))

        targets: dict[str, Target | None] = {"action": None, "explanation": None}

        for role in ("action", "explanation"):
            written: tuple[str, int] | None = getattr(entry, f"{role}_target")

            if not written:
                continue

            try:
                target = _target(written[0], layout.widgets)
            except ValueError as exc:
                out.error(lp, written[1], str(exc))

                continue

            targets[role] = target
            refs.append(
                WidgetRef(
                    target.widget,
                    _element_name(target.element),
                    lp,
                    written[1],
                    target.reference,
                )
            )

            for slot in _SLOT.findall(written[0]):
                if slot in text.outputs:
                    out.error(
                        lp, written[1],
                        f"target uses output <{slot}> before step {text.id!r} produces it",
                    )

                slots_used.setdefault(slot, (lp, written[1]))

        if entry.user_input and (not text.results_in or not text.action):
            out.error(lp, entry.line, "perform: user needs a When and an observable result")

        if entry.wait_for_result and (
            not text.results_in or text.requires or text.action or text.look or entry.changes
        ):
            out.error(lp, entry.line, "perform: wait needs only observable Then results")

        if (entry.action_target is None) != (text.action is None):
            if text.action is not None:
                out.error(
                    fp, text.action_line, f"step {text.id!r} has a When but no 'action' target"
                )
            else:
                if entry.action_target is None:
                    raise RuntimeError(f"Step {text.id!r} has 'action' but no action target.")

                out.error(
                    lp, entry.action_target[1], f"step {text.id!r} has 'action' but no When line"
                )

        if (entry.explanation_target is None) != (text.look is None):
            if text.look is not None:
                out.error(
                    fp,
                    text.look_line,
                    f"step {text.id!r} has a 'looks at' line but no 'explanation'",
                )
            else:
                if entry.explanation_target is None:
                    raise RuntimeError(
                        f"Step {text.id!r} has 'explanation' but no explanation target."
                    )

                out.error(
                    lp,
                    entry.explanation_target[1],
                    f"step {text.id!r} has 'explanation' but no 'looks at' line",
                )

        for change, line in entry.changes:
            refs.append(
                WidgetRef(change.widget, None, lp, line, sources.get((change.widget, line)))
            )

            if change.next_to:
                refs.append(
                    WidgetRef(change.next_to, None, lp, line, sources.get((change.next_to, line)))
                )

        slots = text.slots | {s for t in targets.values() if t for s in _SLOT.findall(str(t))}

        for phrase, line in text.phrases.items():
            for word in phrase.rstrip(".?!").split():
                if "<" not in word and ">" not in word:
                    continue

                if word.endswith((">'s", ">\u2019s")):
                    word = word[:-2]

                name = word[1:-1]

                if not (word.startswith("<") and word.endswith(">") and name) or any(
                    c in name for c in "<>"
                ):
                    out.error(fp, line, "use a separate <slot> word in a request example")
                elif name not in slots:
                    out.error(fp, line, f"request example uses unknown slot <{name}> on {text.id}")

        for (_, phrase), line in text.examples.items():
            # Some languages attach an ending to the value, as in "<shot>을".
            for name in _SLOT.findall(phrase):
                if name not in slots:
                    out.error(fp, line, f"request example uses unknown slot <{name}> on {text.id}")

        steps.append(
            Step(
                id=text.id,
                user_input=entry.user_input,
                wait_for_result=entry.wait_for_result,
                repeatable=text.directive("repeatable") != "false",
                repeat_message=text.directive("repeat-message"),
                repeat_confirm=text.directive("repeat-confirm"),
                repeat_confirm_tip=text.directive("repeat-confirm-tip"),
                output_slots=frozenset(text.outputs),
                requires=frozenset(text.requires),
                results_in=frozenset(text.results_in),
                action=text.action,
                look=text.look,
                action_target=targets["action"],
                explanation_target=targets["explanation"],
                action_tip=text.action_tip,
                explanation_tip=text.explanation_tip,
                changes=tuple(change for change, _ in entry.changes),
                slots=frozenset(slots),
                phrases=tuple(text.phrases),
                examples=tuple(text.examples),
            )
        )

    # Slots <-> Examples columns.
    for slot, (path, line) in sorted(slots_used.items()):
        if slot not in columns and slot not in producers:
            where = (
                "the Examples columns" if feature.outline else "Examples (not a Scenario Outline)"
            )
            out.error(path, line, f"slot <{slot}> is not in {where}")

    for column in columns:
        if column not in slots_used:
            out.error(
                fp, feature.columns_line, f"Examples column {column!r} is not used by any step"
            )

    # Chunks: known, consecutive step ids.
    order = {step.id: index for index, step in enumerate(steps)}
    chunks: list[Chunk] = []

    for name, line, ids in layout.chunks:
        step_ids = tuple(step_id for step_id, _ in ids)

        if not step_ids:
            out.error(lp, line, f"chunk {name!r} has no steps")

            continue

        unknown = [step_id for step_id in step_ids if step_id not in order]

        if unknown:
            out.error(lp, line, f"chunk {name!r} names unknown step(s) {unknown}")

            continue

        positions = [order[step_id] for step_id in step_ids]

        if positions != list(range(positions[0], positions[0] + len(positions))):
            out.error(lp, line, f"chunk {name!r} steps {list(step_ids)} are not consecutive")

            continue

        chunks.append(Chunk(name, step_ids))

    if not out.diagnostics:
        result.scenario = Scenario(
            name=feature.name,
            steps=tuple(steps),
            chunks=tuple(chunks),
            start=frozenset(widget for widget, _ in layout.start),
            examples=tuple(feature.rows),
            feature=fp.name,
            visibility=feature.visibility,
            example_visibility=feature.example_visibility,
        )

    return result


def _layout_for(feature_path: Path) -> Path:
    return feature_path.with_name(feature_path.stem + LAYOUT_SUFFIX)


def load_scenario(
    feature_path: Path | str,
    layout_path: Path | str | None = None,
    *,
    vocabulary: Vocabulary | None = None,
) -> Scenario:
    """Load one scenario (feature + sidecar). Raises ``ScenarioError`` listing all problems."""
    # wanna-split: ignore[WS201] # the whole body; a helper would only rename it
    result = check_scenario(feature_path, layout_path, vocabulary=vocabulary)

    if result.scenario is None:
        raise ScenarioError(result.diagnostics)

    return result.scenario


def find_scenarios(directory: Path | str) -> tuple[list[Path], list[Diagnostic]]:
    """Find all ``*.feature`` files under ``directory``, recursively and sorted.

    Also returns one diagnostic per ``.layout.yaml`` that has no matching feature file.
    """
    directory = Path(directory)

    with span("clew.load.find", clew_path=directory.as_posix()):
        features = sorted(directory.rglob("*.feature"))
        layouts = sorted(directory.rglob("*" + LAYOUT_SUFFIX))
        annotate(clew_feature_count=len(features), clew_layout_count=len(layouts))

    feature_set = set(features)
    orphans = [
        Diagnostic(
            layout,
            None,
            f"layout sidecar has no matching {layout.name[: -len(LAYOUT_SUFFIX)]}.feature",
        )
        for layout in layouts
        if layout.with_name(layout.name[: -len(LAYOUT_SUFFIX)] + ".feature") not in feature_set
    ]

    return features, orphans


def load_library(
    directory: Path | str, *, vocabulary: Vocabulary | None = None
) -> dict[str, Scenario]:
    """Load every scenario under ``directory``.

    Keys are the feature path relative to ``directory`` without ``.feature``, using ``/``
    (e.g. ``open_shot``). Raises ``ScenarioError`` listing every problem in every file.
    """
    directory = Path(directory)

    with span("clew.load.library", clew_path=directory.as_posix()):
        features, diagnostics = find_scenarios(directory)
        library: dict[str, Scenario] = {}

        for path in features:
            result = check_scenario(path, vocabulary=vocabulary)
            diagnostics.extend(result.diagnostics)

            if result.scenario is not None:
                library[path.relative_to(directory).with_suffix("").as_posix()] = result.scenario

        annotate(clew_scenario_count=len(library), clew_problem_count=len(diagnostics))

        if diagnostics:
            raise ScenarioError(diagnostics)

        return library
