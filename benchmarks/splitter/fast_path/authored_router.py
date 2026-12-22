"""Experimental direct routing from authored capability examples and action wording."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from clew.capabilities import references
from lemminflect import getLemma

from clew.loader import load_library

TOKEN = re.compile(r"[\w]+(?:[-'][\w]+)*")
NUMBER = re.compile(r"\d+")
DETERMINERS = {"a", "an", "the", "this", "that"}
COVERAGE_WORDS = {"and", "then", "please"}
ACTOR = "the user "


def tokens(text):
    return tuple(TOKEN.findall(text.replace("\N{RIGHT SINGLE QUOTATION MARK}", "'")))


def normalized(parts):
    return tuple(word.casefold() for word in parts if word.casefold() not in DETERMINERS)


def identifier_shape(word):
    return NUMBER.sub("#", word.casefold()) if references(word) else None


@dataclass(frozen=True)
class Template:
    words: tuple[str, ...]
    intent: str
    ids: tuple[tuple[int, str], ...] = ()
    tail: bool = False

    def match(self, words, original):
        if len(words) < len(self.words) or (not self.tail and len(words) != len(self.words)):
            return None
        original_tokens = tuple(w for w in tokens(original) if w.casefold() not in DETERMINERS)
        replacements = {}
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


def templates(utterance, intent):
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


def action_commands(action, capability):
    if not action or not action.casefold().startswith(ACTOR) or "<" in action:
        return
    words = tokens(action[len(ACTOR) :])
    if not words:
        return
    for verb in getLemma(words[0], upos="VERB"):
        command = " ".join((verb, *words[1:]))
        canonical = " ".join((capability.action, *words[1:]))
        if capability.matches(canonical):
            yield command, canonical


class AuthoredRouter:
    def __init__(self, scenarios: Path, *, actions=True, payloads=True):
        self.entries = defaultdict(set)
        for scenario in load_library(scenarios).values():
            for step in scenario.steps:
                cap = step.capability
                if cap is None:
                    continue
                pairs = [(cap.phrase, cap.phrase), *cap.examples]
                if actions:
                    pairs.extend(action_commands(step.action, cap))
                for utterance, intent in pairs:
                    for entry in templates(utterance, intent):
                        if payloads or not entry.tail:
                            self.entries[entry.words[0]].add(entry)

    def intent(self, text):
        words = normalized(tokens(text))
        if not words:
            return None
        direct, dynamic = {}, {}
        for entry in self.entries.get(words[0], ()):
            match = entry.match(words, text)
            if match:
                (dynamic if entry.tail else direct)[match.casefold()] = match
        matched = direct or dynamic
        return next(iter(matched.values())) if len(matched) == 1 else None

    def route(self, request, spans):
        if not spans or not covers_request(request, spans):
            return None
        intents = [self.intent(span) for span in spans]
        if None in intents:
            return None
        return intents


def covers_request(request, spans):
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
