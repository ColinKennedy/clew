"""Experimental direct routing from authored capability examples and action wording."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence


import re
from collections import defaultdict
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path

from lemminflect import getLemma

from clew.loader import load_library

try:
    references = cast("Callable[[str], set[str]]", import_module("clew.capabilities").references)
except ModuleNotFoundError as exc:
    raise ModuleNotFoundError(
        "This experiment requires the capability study checkout of ClewKit."
    ) from exc


TOKEN = re.compile(r"[\w]+(?:[-'][\w]+)*")
NUMBER = re.compile(r"\d+")
DETERMINERS = {"a", "an", "the", "this", "that"}
COVERAGE_WORDS = {"and", "then", "please"}
ACTOR = "the user "


class Capability(Protocol):
    """An authored capability with its phrase and examples."""
    action: str
    phrase: str
    examples: tuple[tuple[str, str], ...]

    def matches(self, text: str) -> bool:
        """Tell whether the text belongs to this capability."""
        ...


class CapabilityStep(Protocol):
    """A step that may carry an authored capability."""
    capability: Capability | None
    action: str | None


@dataclass(frozen=True)
class Template:
    """A wording pattern that yields an intent, with ID slots filled from the request."""
    words: tuple[str, ...]
    intent: str
    ids: tuple[tuple[int, str], ...] = ()
    tail: bool = False

    def match(self, words: Sequence[str], original: str) -> str | None:
        """Return the intent for matching words, or None."""
        if len(words) < len(self.words) or (not self.tail and len(words) != len(self.words)):
            return None

        original_tokens = tuple(w for w in tokens(original) if w.casefold() not in DETERMINERS)
        replacements: dict[str, str] = {}
        ids = dict(self.ids)

        for i, want in enumerate(self.words):
            if i in ids:
                if identifier_shape(words[i]) != identifier_shape(want):
                    return None

                if want in replacements and replacements[want].casefold() != words[i]:
                    return None

                replacements[want] = original_tokens[i]
            elif want != words[i]:
                return None

        intent = TOKEN.sub(lambda m: replacements.get(m[0].casefold(), m[0]), self.intent)

        if self.tail:
            # Locate the end of the literal prefix in the original string to retain the user's
            # payload.
            kept = [m for m in TOKEN.finditer(original) if m[0].casefold() not in DETERMINERS]

            if len(kept) <= len(self.words):
                return None

            payload = original[kept[len(self.words) - 1].end() :].strip()

            if not payload or payload[0] in ",;:!?":
                return None

            intent = f"{intent} {payload}"

        if references(intent) != references(original):
            return None

        return intent


class AuthoredRouter:
    """Route request spans to intents using authored wording only."""
    def __init__(self, scenarios: Path, *, actions: bool = True, payloads: bool = True) -> None:
        """Collect templates from the scenarios' capabilities and, optionally, actions."""
        self.entries: defaultdict[str, set[Template]] = defaultdict(set)

        for scenario in load_library(scenarios).values():
            for step in scenario.steps:
                cap = cast(CapabilityStep, step).capability

                if cap is None:
                    continue

                pairs = [(cap.phrase, cap.phrase), *cap.examples]

                if actions:
                    pairs.extend(action_commands(step.action, cap))

                for utterance, intent in pairs:
                    for entry in templates(utterance, intent):
                        if payloads or not entry.tail:
                            self.entries[entry.words[0]].add(entry)

    def intent(self, text: str) -> str | None:
        """Return the single intent that the text matches, or None."""
        words = normalized(tokens(text))

        if not words:
            return None

        direct: dict[str, str] = {}
        dynamic: dict[str, str] = {}

        for entry in self.entries.get(words[0], ()):
            match = entry.match(words, text)

            if match:
                (dynamic if entry.tail else direct)[match.casefold()] = match

        matched = direct or dynamic

        return next(iter(matched.values())) if len(matched) == 1 else None

    def route(self, request: str, spans: Sequence[str]) -> list[str] | None:
        """Return an intent for every span, or None if any is unmatched."""
        if not spans or not covers_request(request, spans):
            return None

        intents = [self.intent(span) for span in spans]

        if any(intent is None for intent in intents):
            return None

        return [intent for intent in intents if intent is not None]


def tokens(text: str) -> tuple[str, ...]:
    """Split text into tokens, normalizing curly apostrophes."""
    return tuple(TOKEN.findall(text.replace("\N{RIGHT SINGLE QUOTATION MARK}", "'")))


def normalized(parts: Iterable[str]) -> tuple[str, ...]:
    """Casefold the words and drop determiners."""
    return tuple(word.casefold() for word in parts if word.casefold() not in DETERMINERS)


def identifier_shape(word: str) -> str | None:
    """Return the word with its digits masked if it is a reference, else None."""
    return NUMBER.sub("#", word.casefold()) if references(word) else None


def templates(utterance: str, intent: str) -> Iterator[Template]:
    """Yield the templates that one authored utterance supports for the intent."""
    words = normalized(tokens(utterance))
    expected = references(intent)

    if not words or references(utterance) != expected:
        return

    ids = tuple((i, word) for i, word in enumerate(words) if word in expected)

    yield Template(words, intent, ids)
    # Generalize a free-text payload only when the author explicitly supplied the same payload
    # in the example and in the canonical intent.
    prefix, has_about, payload = intent.partition(" about ")
    suffix = " " + payload

    if has_about and utterance.casefold().endswith(suffix.casefold()) and len(tokens(payload)) > 1:
        literal = normalized(tokens(utterance[: -len(suffix)]))

        if literal and len(literal) < len(words):
            yield Template(
                literal,
                prefix + " about",
                tuple((i, w) for i, w in ids if i < len(literal)),
                tail=True,
            )


def action_commands(action: str | None, capability: Capability) -> Iterator[tuple[str, str]]:
    """Yield command and canonical forms of an action written about the actor."""
    if not action or not action.casefold().startswith(ACTOR) or "<" in action:
        return

    words = tokens(action[len(ACTOR) :])

    if not words:
        return

    for verb in getLemma(words[0], "VERB"):
        command = " ".join((verb, *words[1:]))
        canonical = " ".join((capability.action, *words[1:]))

        if capability.matches(canonical):
            yield command, canonical


def covers_request(request: str, spans: Sequence[str]) -> bool:
    """Check ordered complete coverage modulo separators and a harmless polite marker."""
    words = iter(word.casefold() for word in tokens(request))
    current = next(words, None)

    for span in spans:
        for word in (word.casefold() for word in tokens(span)):
            while current != word and current in COVERAGE_WORDS:
                current = next(words, None)

            if current != word:
                return False

            current = next(words, None)

    return (current is None or current in COVERAGE_WORDS) and all(
        word in COVERAGE_WORDS for word in words
    )
