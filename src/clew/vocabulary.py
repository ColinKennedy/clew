"""Fact vocabulary: pattern-based step definitions that turn Gherkin text into ``Fact``s.

A definition pairs a phrase pattern with a fact template::

    vocab = default_vocabulary()
    vocab.define('task "{task}" is assigned to me', "assigned_to_me(task={task})")
    vocab.parse('task "<task>" is assigned to me')  # Fact assigned_to_me(task=<task>)

Pattern rules:

- ``{name}`` captures a value. Wrapped in double quotes (``"{name}"``) it matches any text
  without a ``"``; otherwise it matches one word (letters, digits, ``_`` and ``-``).
- Everything else matches literally; runs of spaces match one or more spaces. The whole text
  must match, case-sensitively.
- The template is a fact in ``str()`` form (``name(key=value, ...)``). ``{name}`` captures may
  appear in the fact name, argument names or values, e.g. ``selected({kind}={value})``. Use
  ``*`` as a value for "any" (see ``clew.model.WILDCARD``).
- Instead of a template you can pass a callable ``(captures: dict[str, str]) -> Fact``.

Later definitions win over earlier ones, so an app can override a default phrase.
Data slots (``<shot>``) are captured verbatim and stay placeholders until bound.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from clew.model import Fact

__all__ = [
    "DEFAULT_DEFINITIONS",
    "FactBuilder",
    "UnknownPhrase",
    "Vocabulary",
    "default_vocabulary",
]

FactBuilder = Callable[[Mapping[str, str]], Fact]

_CAPTURE = re.compile(r'"\{(\w+)\}"|\{(\w+)\}')

DEFAULT_DEFINITIONS: tuple[tuple[str, str], ...] = (
    ("the user is logged in", "logged_in()"),
    ('{kind} "{value}" is selected', "selected({kind}={value})"),
    ("a {kind} is selected", "selected({kind}=*)"),
    ("an {kind} is selected", "selected({kind}=*)"),
    ('{kind} "{value}" is assigned to me', "assigned_to_me({kind}={value})"),
    ('the status of {kind} "{value}" is "{status}"', "status({kind}={value}, status={status})"),
    ('the job "{job}" finished', "finished(job={job})"),
)
"""The small shared default vocabulary, as (pattern, fact template) pairs."""


class UnknownPhrase(ValueError):
    """No vocabulary definition matches a *requires* / *results in* line."""


@dataclass(frozen=True)
class _Definition:
    pattern: str
    regex: re.Pattern[str]
    build: FactBuilder
    template: str | None = None


def _compile(pattern: str) -> tuple[re.Pattern[str], set[str]]:
    parts: list[str] = []
    names: set[str] = set()
    pos = 0
    for match in _CAPTURE.finditer(pattern):
        parts.append(_literal(pattern[pos : match.start()]))
        quoted, bare = match.group(1), match.group(2)
        name = quoted or bare
        if name in names:
            raise ValueError(f"Pattern {pattern!r} captures {{{name}}} twice")
        names.add(name)
        parts.append(f'"(?P<{name}>[^"]*)"' if quoted else rf"(?P<{name}>[\w-]+)")
        pos = match.end()
    parts.append(_literal(pattern[pos:]))
    return re.compile("".join(parts)), names


def _literal(text: str) -> str:
    return r"\s+".join(re.escape(word) for word in text.split(" ")) if text else ""


def _template_builder(pattern: str, template: str, names: set[str]) -> FactBuilder:
    shape = Fact.parse(template)  # validate the template's shape once
    used = set()
    for piece in (shape.name, *(p for kv in shape.args for p in kv)):
        used |= set(re.findall(r"\{(\w+)\}", piece))
    if unknown := used - names:
        raise ValueError(
            f"Template {template!r} uses {sorted(unknown)} not captured by {pattern!r}"
        )

    def build(captures: Mapping[str, str]) -> Fact:
        def fill(piece: str) -> str:
            return re.sub(r"\{(\w+)\}", lambda m: captures[m.group(1)], piece)

        return Fact(fill(shape.name), tuple((fill(k), fill(v)) for k, v in shape.args))

    return build


class Vocabulary:
    """An ordered set of phrase definitions. Later definitions are tried first."""

    def __init__(self, definitions: tuple[tuple[str, str], ...] = ()) -> None:
        self._definitions: list[_Definition] = []
        for pattern, template in definitions:
            self.define(pattern, template)

    def define(self, pattern: str, fact: str | FactBuilder) -> None:
        """Register a phrase pattern with a fact template (or builder callable)."""
        regex, names = _compile(pattern)
        build = _template_builder(pattern, fact, names) if isinstance(fact, str) else fact
        self._definitions.append(
            _Definition(pattern, regex, build, fact if isinstance(fact, str) else None)
        )

    def copy(self) -> Vocabulary:
        new = Vocabulary()
        new._definitions = list(self._definitions)
        return new

    def parse(self, text: str) -> Fact:
        """Turn one Gherkin line (without its keyword) into a fact, or raise ``UnknownPhrase``."""
        text = text.strip()
        for definition in reversed(self._definitions):
            match = definition.regex.fullmatch(text)
            if match:
                return definition.build(match.groupdict())
        raise UnknownPhrase(f"No fact vocabulary matches {text!r}")

    def render(self, fact: Fact) -> str | None:
        """The Gherkin phrase that parses back to exactly ``fact``, or ``None`` if there is none.

        The inverse of :meth:`parse`, for writing scenarios. Only template definitions can be
        reversed (a callable builder can't); the result is checked by parsing it again.
        """
        for definition in self._definitions:  # earliest first: the plainest phrase
            if definition.template is None:
                continue
            captures = _solve(definition.template, fact)
            if captures is None:
                continue
            text = _fill(definition.pattern, captures)
            if text is None:
                continue
            try:
                if self.parse(text) == fact:
                    return text
            except UnknownPhrase:
                continue
        return None


def _fill(pattern: str, captures: Mapping[str, str]) -> str | None:
    """``pattern`` with every capture replaced (quoted ones keep their quotes)."""
    missing = False

    def put(match: re.Match[str]) -> str:
        nonlocal missing
        value = captures.get(match.group(1))
        if value is None:
            missing = True
            return ""
        return f'"{value}"' if match.group(0).startswith('"') else value

    text = re.sub(r'"?\{(\w+)\}"?', put, pattern)
    return None if missing else text


def _solve(template: str, fact: Fact) -> dict[str, str] | None:
    """Captures that make ``template`` equal ``fact`` (a capture may be a name or a value)."""
    shape = Fact.parse(template)
    if len(shape.args) != len(fact.args):
        return None
    captures: dict[str, str] = {}

    def match(piece: str, actual: str) -> bool:
        regex = "".join(
            f"(?P<{part[1:-1]}>.+)" if part.startswith("{") else re.escape(part)
            for part in re.split(r"(\{\w+\})", piece)
            if part
        )
        found = re.fullmatch(regex, actual)
        if found is None:
            return False
        for name, value in found.groupdict().items():
            if captures.setdefault(name, value) != value:
                return False
        return True

    pairs = [(shape.name, fact.name)]
    for (k1, v1), (k2, v2) in zip(shape.args, fact.args, strict=True):
        pairs += [(k1, k2), (v1, v2)]
    if not all(match(piece, actual) for piece, actual in pairs):
        return None
    return captures


def default_vocabulary() -> Vocabulary:
    """A fresh vocabulary holding ``DEFAULT_DEFINITIONS``; safe to extend."""
    return Vocabulary(DEFAULT_DEFINITIONS)
