"""Experiment with alternate ways of stating an authored operation and its result."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from clew.model import ObservedState
    from clew.phrases import PhraseIndex
    from clew.planning import Planner


from collections import Counter
from dataclasses import replace
from functools import lru_cache

from clew import PhraseMatch
from clew._phrase_text import ENDINGS as _ENDINGS
from clew._phrase_text import PREFIXES as _PREFIXES
from clew._phrase_text import PROTECTED as _PROTECTED
from clew._phrase_text import READ as _READ
from clew._phrase_text import normal as _normal
from clew._phrase_text import read_only as _read_only
from clew._phrase_text import tokens as _tokens
from clew._phrase_text import trim as _trim
from clew.phrases import selection_kind, split_clauses


def _english(index: PhraseIndex, words: list[str]) -> Iterator[PhraseMatch]:
    """Optional English paraphrases, measured separately from the example-based rules."""
    lower = [word.casefold() for word in words]

    if lower[:2] == ["dig", "into"]:
        for match in index._find(["inspect", *words[2:]]):
            if _read_only(index._steps[match.ref]):
                yield match

    if lower[0] == "hand" and "over" in lower:
        i = lower.index("over")

        if i > 1 and lower[i + 1 : i + 2] == ["for"]:
            for match in index._find(["send", *words[1:i], *words[i + 1 :]]):
                if not match.values and match.phrase.startswith("send "):
                    yield match

    if lower[0] == "send" and "for" in lower:
        i = lower.index("for")
        obj = words[1 : i - 1] if lower[i - 1] == "off" else words[1:i]

        if obj and len(words) > i + 1:
            for match in index._find(["submit", *words[i + 1 :], "for", *obj]):
                if not match.values and match.phrase.startswith("submit "):
                    yield match

    if lower[0] == "drop":
        # The verb can also mean remove. Offer only reviewed communications
        # with a full topic argument. Never drop the actual topic or alter it.
        for head in ("post", "leave"):
            for marker in ("about", "on"):
                if marker not in lower:
                    continue

                i = lower.index(marker)

                for match in index._find([head, *words[1:i], "about", *words[i + 1 :]]):
                    if index._free.intersection(match.values) and " about <" in match.phrase:
                        yield replace(match, approximate=True)


def _same_purpose(phrases: list[str], owner: str, purpose: str) -> bool:
    """An infinitive can repeat a declared action on this same owner.

    Only accept an entire authored purpose. Two unrelated actions sharing
    a verb or an object are insufficient.
    """
    candidates = set()

    for phrase in phrases:
        if phrase.endswith(f" on the {owner}"):
            candidates.add(phrase.removesuffix(f" on the {owner}"))

    verb, _, rest = purpose.partition(" ")

    if verb in {"begin", "start"} and any(p.startswith(verb + " ") for p in phrases):
        return rest.isalpha() and any(f"{v} {rest}" in candidates for v in ("begin", "start"))

    return purpose in candidates


def _outcomes(index: PhraseIndex, words: list[str], english: bool) -> Iterator[PhraseMatch]:
    """Resolve a property change by the exact value and owner of a declared result."""
    lower = [w.casefold() for w in words]
    goal, motive, purpose = " ".join(lower).partition(" so i can ")
    tokens = goal.split()

    if len(tokens) < 2:
        return

    for ref, step in index._steps.items():
        if len(step.results_in) != 1 or step.user_input:
            continue

        effect = next(iter(step.results_in))
        args = dict(effect.args)
        value = args.pop(effect.name, "")

        if not value or len(args) != 1 or not value.replace("_", "").isalpha():
            continue

        owner, target = next(iter(args.items()))

        if selection_kind(step.requires) != owner:
            continue

        phrases = [_normal(p) for p in step.phrases]
        by_verb = [p for p in phrases if p.startswith(tokens[0] + " ")]

        if not by_verb:
            continue

        # A purpose clause must restate this operation using an evidenced
        # command and object. It cannot introduce a second instruction.
        if motive and (not english or not _same_purpose(phrases, owner, purpose)):
            continue

        labels = value.casefold().replace("_", " ").split()

        if not any(f" {' '.join(labels)} " in f" {p} " for p in phrases):
            continue

        properties = {effect.name}

        if english and effect.name == "status":
            properties.add("state")

        # The owner may be named explicitly. Preserve its spelling for
        # verification by the same host resolver that handles a direct match.
        names = [i for i, t in enumerate(tokens[1:], 1) if "_" in t or any(c.isdigit() for c in t)]
        values = {}

        if names:
            if len(names) != 1:
                continue

            name = words[names[0]]

            if target == f"<{owner}>":
                values[owner] = name
            elif name != target:
                continue

            by_verb = [p for p in by_verb if target.casefold() in p.split()]
        else:
            by_verb = [p for p in by_verb if target.casefold() not in p.split()]

        if not by_verb:
            continue

        # Require a contiguous value and at most one owner, never a bag of
        # keywords. A target cannot sit inside the value or be repeated.
        tail = [
            part
            for i, token in enumerate(tokens[1:], 1)
            for part in (["<id>"] if i in names else token.split("-"))
        ]
        subjects = [[owner, "<id>"], ["<id>"]] if names else [[owner], ["the", owner], []]
        prop: list[list[str]] = [[]] + [[p] for p in properties]
        values_in_context = {
            tuple(layout)
            for subject in subjects
            for field in prop
            for layout in (
                [*subject, *field, *labels],
                [*subject, *field, "to", *labels],
                [*subject, "in", "the", *labels, *field],
                [*labels, *subject, *field],
            )
        }

        if tuple(tail) not in values_in_context:
            continue

        yield PhraseMatch(ref, "", by_verb[0], values)


_READ_VERBS = sorted(_READ, key=len, reverse=True)


def _read_content(text: str) -> str | None:
    for verb in _READ_VERBS:
        if text.startswith(verb + " "):
            return text[len(verb) + 1 :].removeprefix("the ")

    return None


def _examples(index: PhraseIndex) -> Iterator[tuple[str, str, str | None, tuple[str, ...]]]:
    """Share only authored text between planners using the same library."""
    for ref, step in index._steps.items():
        if _read_only(step):
            owners = {k for fact in step.requires for k, _ in fact.args}

            if len(owners) == 1:
                yield ref, next(iter(owners)), step.look, tuple(step.phrases)


@lru_cache(maxsize=8)
def _read_forms(
    examples: tuple[tuple[str, str, str | None, tuple[str, ...]], ...],
) -> dict[tuple[bool, str], set[tuple[str, str, bool, tuple[str, ...]]]]:
    """Shorten a qualified owner only when other examples support that noun.

    For example, 'check the library card balance' and 'show the library
    card expiry' support 'read card balance'. A numbered identifier can
    stand in for its own noun but is copied verbatim from the example.
    """
    counts: Counter[tuple[str, str]] = Counter()
    templates = []

    for ref, owner, look, phrases in examples:
        panel = _normal(look or "").removeprefix("the user looks at ").removeprefix("the ")

        for raw in phrases:
            phrase = _normal(raw)

            if "<" in phrase:
                continue

            parts = phrase.split()

            for i, name in enumerate(parts):
                if name == owner and i:
                    prior = parts[i - 1]

                    if prior.isalpha() and prior not in _PROTECTED and prior not in _READ:
                        counts[owner, prior] += 1

            ids = tuple(w for w in raw.split() if "_" in w or any(c.isdigit() for c in w))
            templates.append((ref, panel, phrase, owner, ids))

    forms: dict[tuple[bool, str], set[tuple[str, str, bool, tuple[str, ...]]]] = {}

    for ref, panel, phrase, owner, ids in templates:
        content = _read_content(phrase)
        pieces = (content or phrase).split()
        variants = []

        for i, term in enumerate(pieces):
            if term == owner and i + 1 < len(pieces) and any(c.isdigit() for c in pieces[i + 1]):
                variants.append((pieces[:i] + pieces[i + 1 :], False))

            if counts[owner, term] >= 2:
                if pieces[i + 1 : i + 2] == [owner]:
                    variants.append((pieces[:i] + pieces[i + 1 :], True))
                elif i == 0 and len(pieces) == 2:
                    variants.append(([owner, pieces[1]], True))

        for words, tentative in variants:
            if len(words) < 2:
                continue

            for text in (" ".join(words), " ".join([*words, panel])):
                key = content is not None, text
                forms.setdefault(key, set()).add((ref, phrase, tentative, ids))

    return forms


def _reading(index: PhraseIndex, words: list[str]) -> Iterator[PhraseMatch]:
    text = " ".join(words).casefold()
    content = _read_content(text)
    key = content is not None, content or text
    candidates = _read_forms(tuple(_examples(index))).get(key, ())
    # Several authored readings can differ solely in how they start.
    readings = {(ref, _read_content(p) or p, approx, ids) for ref, p, approx, ids in candidates}

    if len(readings) == 1:
        ref, phrase, tentative, ids = min(candidates)

        if ids == tuple(w for w in words if "_" in w or any(c.isdigit() for c in w)):
            yield PhraseMatch(ref, "", phrase, {}, approximate=tentative)


def _recognize(planner: Planner, clause: str, *, english: bool) -> tuple[PhraseMatch, ...]:
    """Propose one distinct end result. The caller verifies it with Planner._local."""
    index = planner._phrases

    if index is None or len(split_clauses(clause)) != 1:
        return ()

    plain = _trim(_tokens(clause.strip().rstrip(".?!")), _PREFIXES, start=True)
    words = _trim(plain, _ENDINGS, start=False)

    if not words:
        return ()

    hits: dict[tuple[str, tuple[tuple[str, str], ...]], PhraseMatch] = {}
    # Unquoted words after a topic can be part of the requested message.
    transfer = plain if words[0].casefold() == "drop" else words
    extra = _english(index, transfer) if english else ()

    for match in (*extra, *_outcomes(index, words, english), *_reading(index, words)):
        key = match.ref, tuple(sorted(match.values.items()))
        hits.setdefault(key, replace(match, text=clause))

    if len(hits) != 1:
        return ()

    return tuple(hits.values())


def recognize_structural(
    planner: Planner, clause: str, state: ObservedState
) -> tuple[PhraseMatch, ...]:
    """Only use declared outcomes and owner names found in examples."""
    return _recognize(planner, clause, english=False)


def recognize(planner: Planner, clause: str, state: ObservedState) -> tuple[PhraseMatch, ...]:
    """Also allow the optional language-specific alternations."""
    return _recognize(planner, clause, english=True)
