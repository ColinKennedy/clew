"""Compile authored examples once and match complete requests without model calls.

Only the surrounding words are normalized. A host must validate captured values
against live data. No example row, inferred spelling or user history supplies IDs.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property
from itertools import combinations

from clew._korean import KoreanIndex, is_korean
from clew._phrase_text import ENDINGS as _ENDINGS
from clew._phrase_text import OPEN as _OPEN
from clew._phrase_text import PREFIXES as _PREFIXES
from clew._phrase_text import PROTECTED as _PROTECTED
from clew._phrase_text import QUOTES as _QUOTES
from clew._phrase_text import READ as _READ
from clew._phrase_text import RankSteps as _RankSteps
from clew._phrase_text import instructions as _instructions
from clew._phrase_text import literals as _literals
from clew._phrase_text import normal as _normal
from clew._phrase_text import read_only as _read_only
from clew._phrase_text import slot as _slot
from clew._phrase_text import tokens as _tokens
from clew._phrase_text import trim as _trim
from clew._phrase_text import withdrawn as _withdrawn
from clew.model import WILDCARD, Fact, ObservedState, Step
from clew.ranking import StepKey
from clew.telemetry import annotate, traced

__all__ = [
    "Inspection",
    "PhraseIndex",
    "PhraseMatch",
    "PhraseResolution",
    "PhraseResolver",
    "ShortSelection",
    "has_named_owner",
    "is_withdrawal",
    "phrase_components",
    "ranked_selection",
    "selected_ids",
    "selection_kind",
    "selection_only",
    "split_clauses",
    "suggest_phrases",
]

"""Confirm a whole match using current host data, or return None to decline it."""

_PLAY = ("play", "play back", "start playing", "put on", "roll")
_ORDER_WORDS = frozenset({"latest", "newest", "oldest", "earliest", "first", "last"})
_RELATIVE_KEYS = _ORDER_WORDS | {"most_recent", "most-recent"}
_PARTICLES = frozenset(
    ["me", "up", "to", "into", "at", "on", "off", "over", "out", "back", "through"]
)
_JOIN = {"and", "then", "also", "next"}
_MAX_LENGTH = 1024
_MAX_PARTS = 6
# Minimum cosine similarity of character trigrams for suggesting a phrase to the
# judge. This filters weak lookalikes only. It never authorizes a step.
_MIN_SIMILARITY = 0.6

_SELECT = ("pick", "select", "open", "choose")


@dataclass(frozen=True)
class PhraseMatch:
    """One whole clause matched against a particular authored step."""

    ref: str
    text: str
    """Original clause, preserving the user's spelling."""
    phrase: str
    """The normalized phrase pattern, without substituting captured values."""
    values: Mapping[str, str]
    """Literal slot contents, pending verification by the host."""

    choice: str | None = None
    """The user delegated this one selection. No record has been chosen yet."""

    approximate: bool = False
    """An AI may suggest this wording for review. It cannot authorize automatic execution."""

    qualifier: str | None = field(default=None, kw_only=True)
    """A literal restriction on an ordered selection. The host must confirm it and the row."""

    def _names_record(self) -> bool:
        """An authored literal ID is still a named record, even without a slot."""
        return bool(_literals(self.phrase.split()))


@dataclass(frozen=True, kw_only=True)
class ShortSelection(PhraseMatch):
    """A numeric continuation with two possible spellings to check against host data."""

    literal: PhraseMatch


@dataclass(frozen=True, kw_only=True)
class Inspection(PhraseMatch):
    """A verified owner can be a slot, a selection, or a selection followed by a child."""

    record: PhraseMatch | None = None
    child: PhraseMatch | None = None


@dataclass(frozen=True)
class PhraseResolution:
    """Host verification of a phrase. All fields are optional for a simple action."""

    bindings: Mapping[str, str] = field(default_factory=dict)
    """Exact checked values. Include any parent IDs the step also uses."""
    before: tuple[str, ...] = ()
    """Explicitly requested prerequisites by scenario/step reference, in order."""
    answer: str | None = None
    """Host key identifying what to read after a successful look-only step."""
    selections: Mapping[str, str] = field(default_factory=dict)
    """Known destination IDs for selected facts, including wildcard results."""
    guard: Mapping[str, str | None] = field(default_factory=dict)
    """Extra live selections to check before acting, with None for absence."""
    deferred_slots: frozenset[str] = frozenset()
    """Slots the host has permission to choose by the first step that needs them."""
    preserve_selections: frozenset[str] = frozenset()
    """Selection kinds the matched action leaves intact for subsequent phrases."""
    qualifier: str | None = field(default=None, kw_only=True)
    """Confirm a recognized selection qualifier and supply its exact row ID in selections."""
    display_choices: Mapping[str, tuple[str, ...]] = field(default_factory=dict, kw_only=True)
    """Decline the match and offer only host-verified IDs safe to show for a requested slot."""


# Stays here because it needs PhraseMatch and PhraseResolution at import.
PhraseResolver = Callable[  # colint: ignore[STY-004]
    [PhraseMatch, ObservedState], PhraseResolution | None
]


@dataclass(frozen=True)
class _Pattern:
    ref: str
    phrase: str
    words: tuple[str, ...]
    priority: int


class PhraseIndex:
    """Planner-local index. Never mutate the source examples or learn from requests."""

    @traced("clew.phrases.build")
    def __init__(
        self, steps: Mapping[StepKey, Step], text_slots: frozenset[str],
        nearest: Callable[[str], tuple[PhraseMatch, ...] | None] | None = None,
    ) -> None:
        """``nearest`` reads a Korean request that the example lines do not explain."""
        self._nearest = nearest
        self._patterns: dict[str | tuple[str, ...], list[_Pattern]] = defaultdict(list)
        self._owners: dict[tuple[str, ...], dict[tuple[str, str], str]] = defaultdict(dict)
        self._evidence: dict[tuple[str, int], list[_Pattern]] = defaultdict(list)
        self._steps = {"/".join(key): step for key, step in steps.items()}
        self._free = text_slots
        self._korean = KoreanIndex(
            (
                (ref, phrase, _read_only(step), any(f.name == "selected" for f in step.results_in))
                for ref, step in self._steps.items()
                for language, phrase in step.examples if language == "ko"
            ),
            text_slots,
        )
        self._choices: dict[str, dict[str, tuple[str, str]]] = defaultdict(dict)
        owners: dict[str, set[StepKey]] = defaultdict(set)

        for key, step in steps.items():
            for p in step.phrases:
                owners[_normal(p)].add(key)

        fragments = _fragments(steps, owners)
        verbs = _selection_verbs(steps, owners)

        for key, step in steps.items():
            ref = "/".join(key)

            if not step.phrases:
                if selection_only(step) and "<" in (step.action or step.look or ""):
                    for line in _instructions(step):
                        self._add_owner(ref, line, tuple(line.split()))

                continue

            authored = tuple(dict.fromkeys(_normal(p) for p in step.phrases if p.strip()))
            usable = tuple(p for p in authored if owners[p] == {key})

            for variant, original in sorted(set(_evidence(step, usable))):
                words = tuple(variant.split())

                if variant in owners or (
                    any(_slot(w) in self._free for w in words)
                    and (original not in usable or words[-1] != original.split()[-1])
                ):
                    continue

                self._evidence[words[0], len(words)].append(_Pattern(ref, original, words, 0))

            for phrase in authored:
                self._add(ref, phrase, phrase, 3)

            for variant, original in sorted(_record_names(step, usable)):
                if variant not in owners:
                    self._add(ref, variant, original, 1)

            for variant, original in sorted(fragments[key]):
                self._add(ref, variant, original, 1)

            for phrase in sorted(set(_pairs(usable))):
                if phrase not in owners:
                    self._add(ref, phrase, phrase, 2)

            for phrase in usable:
                noun = _selection(step, phrase)

                if noun and noun not in text_slots:
                    for synonym in sorted(verbs[phrase.split()[0]]):
                        alternate = f"{synonym} {noun} <{noun}>"

                        if alternate not in owners:
                            self._add(ref, alternate, phrase, 1)

                    for request in _choice_phrases(noun):
                        if request not in owners:
                            self._choices[request].setdefault(ref, (phrase, noun))

                for synonym in _heads(phrase, step):
                    if synonym not in owners:
                        self._add(ref, synonym, phrase, 1)

            for question in _questions(step, usable):
                if question not in owners:
                    self._add(ref, question, question, 1)

        annotate(clew_examples=len(owners), clew_patterns=sum(map(len, self._patterns.values())))

    def _add(self, ref: str, text: str, source: str, priority: int) -> None:
        pattern = tuple(text.split())

        if not pattern or all(_slot(word) for word in pattern):
            return

        # Literal phrases can only match in full. Only templates need to
        # compete with other phrases starting with the same word.
        key: str | tuple[str, ...] = pattern

        if "<" in text:
            key = "" if _slot(pattern[0]) else pattern[0]

            if selection_only(self._steps[ref]):
                self._add_owner(ref, source, pattern)

        self._patterns[key].append(_Pattern(ref, source, pattern, priority))

    def _add_owner(self, ref: str, source: str, pattern: tuple[str, ...]) -> None:
        if owned := _owner_pattern(pattern):
            key, slot = owned

            if slot not in self._free:
                self._owners[key].setdefault((ref, slot), source)

    def selection(self, kind: str, scenario: str) -> PhraseMatch | None:
        """One authored selection for a missing parent in the same walkthrough."""
        choices = self._choices.get(f"select any {kind}", {})
        candidates = [
            PhraseMatch(ref, f"select {kind}", source, {})
            for ref, (source, _) in choices.items()
            if ref.rpartition("/")[0] == scenario
        ]

        return candidates[0] if len(candidates) == 1 else None

    def _pattern_hits(self, tokens: list[str]) -> tuple[PhraseMatch, ...]:
        """Return the matches of the patterns with the most literal words, then top priority."""
        best = (-1, -1)
        hits: dict[tuple[str, tuple[tuple[str, str], ...]], PhraseMatch] = {}
        literal = tuple(word.casefold() for word in tokens)

        for head in (literal, literal[0], ""):
            for pattern in self._patterns.get(head, ()):
                values = _capture(pattern.words, tokens, self._free)

                if values is None:
                    continue

                rank = (len(pattern.words) - len(values), pattern.priority)

                if rank < best:
                    continue

                if rank > best:
                    best = rank
                    hits.clear()

                key = pattern.ref, tuple(sorted(values.items()))
                hits.setdefault(
                    key, PhraseMatch(pattern.ref, " ".join(tokens), pattern.phrase, values)
                )

        return tuple(hits.values())

    def _find(self, tokens: list[str]) -> tuple[PhraseMatch, ...]:
        if not tokens or not all(tokens):
            return ()

        text = " ".join(tokens)

        if choices := self._choices.get(text.casefold()):
            return tuple(
                PhraseMatch(ref, text, phrase, {}, noun) for ref, (phrase, noun) in choices.items()
            )

        return self._pattern_hits(tokens)

    def _one(self, tokens: list[str]) -> tuple[PhraseMatch, ...]:
        # Preserve a literal match, especially a user's free text, before stripping padding.
        if direct := self._find(tokens):
            return direct

        stripped = _trim(tokens, _PREFIXES, start=True)

        if stripped != tokens and (plain := self._find(stripped)):
            return plain

        shortened = _trim(stripped, _ENDINGS, start=False)

        if shortened != stripped and (plain := self._find(shortened)):
            return plain

        return self._qualified(" ".join(tokens), shortened)

    def _qualified(self, text: str, words: list[str]) -> tuple[PhraseMatch, ...]:
        """In 'open the newest signed draft' only the host can interpret 'signed'."""
        if len(words) < 4 or (
            words[-3].casefold() not in _ORDER_WORDS
            and " ".join(words[-4:-2]).casefold() != "most recent"
        ):
            return ()

        qualifier = words[-2]

        if (
            not qualifier.isalpha() or qualifier.casefold() in _PROTECTED
            or qualifier.casefold() == words[-1].casefold()
        ):
            return ()

        base = [*words[:-2], words[-1]]
        candidates = self._find(base)

        if not candidates and base[0].casefold() == "select":
            # Only a verified wildcard selection may use the navigation verb.
            base[0] = "open"
            candidates = self._find(base)

        if not candidates and base[1].casefold() in _ORDER_WORDS | {"most"}:
            candidates = self._find([base[0], "the", *base[1:]])

        matches = []

        for hit in candidates:
            step = self._steps[hit.ref]

            if (
                not hit.values and not hit.choice and not hit._names_record()
                and step.action_target and step.action_target.element_address[1] in _RELATIVE_KEYS
                and selection_only(step) and selection_kind(step.results_in)
            ):
                matches.append(replace(hit, text=text, qualifier=qualifier))

        return tuple(matches)

    def qualified(self, intent: str) -> bool:
        """Pre-split planning and revisions must preserve any restriction on a row."""
        words = _tokens(intent.strip().rstrip(".?!").rstrip())

        if not words:
            return False

        words = _trim(_trim(words, _PREFIXES, start=True), _ENDINGS, start=False)

        return bool(self._qualified(intent, words))

    def _list_head(self, match: PhraseMatch) -> PhraseMatch | None:
        """An exact example like 'open sh0040' can hide 'open <shot>' for a list."""
        fixed = self._steps[match.ref]

        if (
            match.values or match.choice or match.approximate or fixed.user_input
            or not fixed.action_target or len(fixed.results_in) != 1
        ):
            return None

        result = next(iter(fixed.results_in))

        if result.name != "selected" or len(result.args) != 1:
            return None

        kind, value = result.args[0]
        tokens = match.text.split()

        if tokens.count(value) != 1:
            return None

        # Only an explicitly authored template with the same action target
        # and parent kind can replace the literal. Never drop other requirements.
        slot = f"<{kind}>"
        words = tuple(slot if word == value else word.casefold() for word in tokens)
        phrase = " ".join(words)
        patterns = [
            p for p in self._patterns.get(words[0], ())
            if p.words == words and p.phrase == phrase
        ]

        if len(patterns) != 1:
            return None

        pattern = patterns[0]
        generic = self._steps[pattern.ref]
        parent = selection_kind(fixed.requires)

        if (
            not generic.action_target or generic.action_target.widget != fixed.action_target.widget
            or not generic.action_target.element or slot not in generic.action_target.element
            or generic.action_target.element.replace(slot, value) != fixed.action_target.element
        ):
            return None

        if fixed.requires != generic.requires and not (
            parent and len(fixed.requires) == 1 and len(next(iter(fixed.requires)).args) == 1
            and generic.requires == {Fact.of("selected", **{parent: f"<{parent}>"})}
        ):
            return None

        return PhraseMatch(pattern.ref, match.text, pattern.phrase, {kind: value})

    def _prior_selection(self, previous: PhraseMatch | None, parent: str) -> PhraseMatch | None:
        """Only inherit a stated relative choice, never a fixed ID or a write."""
        if isinstance(previous, Inspection) and previous.child:
            previous = previous.child

        if not previous or previous.choice or previous.values or previous.approximate:
            return None

        step = self._steps[previous.ref]

        if (
            previous._names_record() or not step.action_target or not selection_only(step)
            or step.requires != {Fact.of("selected", **{parent: WILDCARD})}
            or not any(
                f" {word} " in f" {previous.phrase} "
                for word in ("latest", "newest", "most recent")
            )
        ):
            return None

        return previous

    def _owned_targets(
        self, head: list[str], field: list[str], subject: str, *, read_only: bool,
    ) -> Iterator[PhraseMatch]:
        """Resolve the remaining words as 'its ...' under the verified kind of record."""
        for verb in dict.fromkeys((" ".join(head).casefold(), "show")):
            words = [*verb.split(), "its", *field]

            for variant in (words, *_references(words, subject)):
                for hit in self._find(variant) or self._qualified(" ".join(variant), variant):
                    step = self._steps[hit.ref]

                    if (
                        not hit.values and not hit.choice and not hit._names_record()
                        and step.requires == {Fact.of("selected", **{subject: WILDCARD})}
                        and selection_only(step)
                        and (
                            (_read_only(step) and not step.results_in)
                            or (not read_only and step.action_target)
                        )
                    ):
                        yield hit

    def _possessive(
        self, tokens: list[str], previous: PhraseMatch | None = None,
    ) -> tuple[PhraseMatch, ...]:
        """Keep every word except the possessive ending and require one complete interpretation."""
        possessive = _owner_index(tokens)
        i = possessive if possessive is not None else _compact_owner_index(tokens)
        of_owner = _of_owner(tokens) if i is None else None

        if i is None and of_owner is None:
            return ()

        text = " ".join(tokens)

        if of_owner is not None:
            head, field, records = of_owner
        else:
            if i is None:
                raise ValueError("A token position is required when no owner is given.")

            head = _trim(tokens[:i], _PREFIXES, start=True)
            records = [tokens[i][:-2] if possessive is not None else tokens[i]]
            field = _trim(tokens[i + 1 :], _ENDINGS, start=False)

        record = records[-1]
        name = _identifier(record)
        verb = " ".join(head).casefold()

        if verb not in _OPEN + _READ or not name.strip() or name == WILDCARD:
            return ()

        key = tuple(w.casefold() for w in (*head, "", *field))
        choices = [
            Inspection(ref, text, phrase, {slot: name})
            for (ref, slot), phrase in self._owners.get(key, {}).items() if len(records) == 1
        ]
        # A single authored slot is sufficient. An alternative route can instead
        # select the named record and follow the declared selection requirements.
        selection = head if verb in _OPEN else ["open"]
        selection_words = [*selection, record]

        if len(records) == 2:
            selection_words.extend(("from", records[0]))

        for hit in self._one(selection_words):
            owner = self._list_head(hit) or hit
            pick = self._steps[owner.ref]
            parent = selection_kind(pick.results_in)

            if (
                not parent or owner.values.get(parent) != name or len(owner.values) != len(records)
                or not pick.action_target or pick.user_input
                or pick.results_in != {Fact.of("selected", **{parent: f"<{parent}>"})}
                or parent in self._free
            ):
                continue

            prior = self._prior_selection(previous, parent)

            for child in ((None, prior) if prior else (None,)):
                kind = selection_kind(self._steps[child.ref].results_in) if child else parent

                if not kind:
                    continue

                found: dict[str, PhraseMatch] = {}

                for target in self._owned_targets(head, field, kind, read_only=child is not None):
                    found.setdefault(target.ref, target)

                choices.extend(
                    Inspection(
                        t.ref, text, t.phrase, {}, record=owner, child=child, qualifier=t.qualifier,
                    )
                    for t in found.values()
                )

        return (choices[0],) if len(choices) == 1 else ()

    # wanna-split: ignore[WS201] # the loop is the whole helper
    def _selection_hits(self, subject: str, tokens: list[str]) -> tuple[PhraseMatch, ...]:
        """Find selections of ``subject`` that the tokens refer to without naming a value."""
        hits: dict[str, PhraseMatch] = {}

        for variant in _references(tokens, subject):
            for hit in self._one(variant):
                target = self._steps[hit.ref]

                if (
                    not hit.values
                    and not hit.choice
                    and selection_only(target)
                    and selection_kind(target.requires) == subject
                ):
                    hits.setdefault(hit.ref, replace(hit, text=" ".join(tokens)))

        return tuple(hits.values())

    def _reference(self, previous: PhraseMatch, tokens: list[str]) -> tuple[PhraseMatch, ...]:
        if (
            isinstance(previous, Inspection) and previous.record
            and len(tokens) == 1 and _identifier(tokens[0]).isdecimal()
        ):
            options = self._reference(previous.record, tokens)

            if len(options) == 1 and isinstance(options[0], ShortSelection):
                return (replace(previous, text=tokens[0], record=options[0]),)

            return ()

        if (
            _owner_index(tokens) is not None or _compact_owner_index(tokens) is not None
            or _of_owner(tokens)
        ):
            return self._possessive(tokens, previous)

        step = self._steps[previous.ref]
        subject = selection_kind(step.results_in or step.requires)

        if not subject:
            return ()

        # Only a named selection can lend its verb and ID prefix to the
        # next number. Require the same width and preserve every typed digit.
        if (
            len(tokens) == 1 and not previous.approximate and not previous.choice
            and step.action_target and not step.user_input and subject not in self._free
            and step.results_in == {Fact.of("selected", **{subject: f"<{subject}>"})}
            and (value := previous.values.get(subject))
        ):
            prefix = value.rstrip("0123456789")
            short = _identifier(tokens[0])

            if (
                prefix.isalpha() and len(short) == len(value) - len(prefix)
                and short.isascii() and short.isdecimal()
            ):
                literal = PhraseMatch(
                    previous.ref, short, previous.phrase, {**previous.values, subject: short}
                )

                return (ShortSelection(
                    previous.ref, short, previous.phrase,
                    {**previous.values, subject: prefix + short}, literal=literal,
                ),)

        return self._selection_hits(subject, tokens)

    def _second(self, tokens: list[str], rank: _RankSteps) -> tuple[PhraseMatch, ...]:
        """A high rank alone cannot authorize a step. Require one entire verified clause."""
        if not tokens or not all(tokens):
            return ()

        plain = _trim(tokens, _PREFIXES, start=True)
        words = _trim(plain, _ENDINGS, start=False)
        patterns = self._evidence.get((words[0].casefold(), len(words)))

        if not patterns:
            return ()

        text = " ".join(tokens)
        found: dict[tuple[str, tuple[tuple[str, str], ...]], PhraseMatch] = {}

        for pattern in patterns:
            values = _capture(pattern.words, words, frozenset())

            if values is None:
                continue

            # A courtesy word can belong to the message. Only a closing quote
            # establishes a boundary before a suffix on a free text argument.
            if self._free.intersection(values) and words != plain and words[-1][0] not in _QUOTES:
                continue

            key = pattern.ref, tuple(sorted(values.items()))
            found.setdefault(key, PhraseMatch(pattern.ref, text, pattern.phrase, values))

        # A cut-off or a tie must not silently remove another possible owner.
        if len(found) != 1:
            return tuple(found.values())

        # Rank only a fully matched command. Mask a value only where every
        # pattern agrees. The host still receives the original spelling.
        query = " ".join(
            word for i, word in enumerate(words) if not all(_slot(p.words[i]) for p in patterns)
        )
        candidate = next(iter(found.values()))

        return (candidate,) if candidate.ref in rank(query) else ()

    @traced("clew.phrases.match")
    def match(
        self,
        request: str,
        *,
        split: bool = True,
        state: ObservedState | None = None,
        rank: _RankSteps | None = None,
    ) -> tuple[PhraseMatch, ...] | None:
        """None is an unrelated miss. An empty tuple means the whole request must stop."""
        if len(request) > _MAX_LENGTH or any(c in request for c in "<>"):
            return ()

        if is_korean(request):
            found = self._korean.match(request)
            annotate(clew_language="ko", clew_matched=len(found or ()))
            hits = None if found is None else tuple(
                PhraseMatch(m.ref, m.text, m.phrase, m.values) for m in found
            )

            if not hits and self._nearest and (near := self._nearest(request)):
                # Two lines fit equally well, so the user decides.
                hits = near if hits is None else tuple(replace(m, approximate=True) for m in near)

            if hits is not None:
                return None if len(hits) > 1 and not split else hits

        tokens = _tokens(request.strip().rstrip(".?!").rstrip())

        if not tokens:
            return ()

        if hits := self._one(tokens):
            annotate(clew_candidates=len(hits))

            return hits if len(hits) == 1 else ()

        if not split:
            # A possessive may still need context from the preceding clause.
            return self._possessive(tokens) or None

        parts = list(_parts(tokens))

        if len(parts) == 1:
            if owner_match := self._possessive(tokens):
                return owner_match

            if rank and parts[0] and (extra := self._second(parts[0], rank)):
                return extra if len(extra) == 1 else ()

            return () if _owner_index(tokens) is not None else None

        if len(parts) > _MAX_PARTS or not all(parts):
            return ()

        choices = [self._one(part) for part in parts]

        if not choices[0]:
            choices[0] = self._possessive(parts[0])

        # In "pick a song, any song, and ..." the second phrase qualifies
        # the first. Never drop a different noun, a restriction or an action.
        if (
            len(choices[0]) == 1
            and (noun := choices[0][0].choice)
            and not choices[1]
            and tokens[len(parts[0]) - 1].endswith(",")
        ):
            qualifier = " ".join(parts[1]).casefold()

            if qualifier in {f"any {noun}", "you choose", "you pick", "your choice"}:
                del choices[1]
                del parts[1]

        direct = any(choices)

        for i in range(len(parts)):
            if not choices[i] and i and len(choices[i - 1]) == 1:
                previous = choices[i - 1][0]
                choices[i] = self._reference(previous, parts[i])

                if (
                    not choices[i] and len(parts[i]) == 1 and _identifier(parts[i][0]).isdecimal()
                    and (head := self._list_head(previous))
                    and (tail := self._reference(head, parts[i]))
                    and isinstance(tail[0], ShortSelection)
                ):
                    choices[i - 1], choices[i] = (head,), tail

            if not choices[i] and rank:
                choices[i] = self._second(parts[i], rank)

            if not choices[i] and _owner_index(parts[i]) is not None:
                return ()

        # One courtesy may surround the entire sequence as well as each
        # individual command. Only reconsider unmatched edges, after
        # checking for literal actions and references on the original text.
        outer = tokens if choices[0] else _trim(tokens, _PREFIXES, start=True)

        if not choices[-1]:
            outer = _trim(outer, _ENDINGS, start=False)

        if outer is not tokens:
            inner = [*outer[:-1], outer[-1].rstrip(".?!")]
            groups = [self._one(part) if part else () for part in _parts(inner)]

            if len(groups) >= 2 and all(
                len(g) == 1 and not self._free.intersection(g[0].values) for g in groups
            ):
                choices = groups

        annotate(clew_parts=len(choices), clew_matched=sum(bool(c) for c in choices))

        # When only the second search recognized a fragment, leave the whole
        # request to the existing planner, just as before this search.
        if not direct and not all(choices):
            return None

        # When no matching step has its parent selection, keep the entire
        # request together for the regular planner.
        if (
            state
            and any(not part for part in choices)
            and not any(m.choice for part in choices for m in part)
            and not any(self.in_scope(m, state) for part in choices for m in part)
        ):
            return None

        if any(len(c) != 1 for c in choices):
            return ()

        return tuple(c[0] for c in choices)

    def alternatives(
        self, clauses: Sequence[str], limit: int, rank: _RankSteps,
        *, banned: frozenset[str] = frozenset(),
    ) -> tuple[tuple[PhraseMatch, ...], ...]:
        """Offer complete, literal matches first. Approximate choices require a batch judge."""
        groups: list[tuple[PhraseMatch, ...]] = []

        for clause in clauses:
            tokens = _tokens(clause)
            hits = self._one(tokens)

            if not hits and is_korean(clause):
                hits = self.match(clause, split=False) or ()

            if not hits and groups and len(groups[-1]) == 1:
                hits = self._reference(groups[-1][0], tokens)

            if not hits and not groups:
                hits = self._possessive(tokens)

            if not hits:
                hits = self._second(tokens, rank)

            if _owner_index(tokens) is not None and len(hits) != 1:
                return ()

            options = tuple(
                m for m in hits if not any(p.ref in banned for p in phrase_components(m))
            )

            if not options and _owner_index(tokens) is None:
                options = self._nearby(clause, tokens, limit, banned)

            if not options or len(options) > limit:
                return ()

            groups.append(options)

        return tuple(groups)

    @cached_property
    def _examples(self) -> dict[tuple[str, ...], list[tuple[str, str, set[str]]]]:
        """Build only for hosts using approximate matching. Keep typed IDs separate."""
        examples: dict[tuple[str, ...], list[tuple[str, str, set[str]]]] = defaultdict(list)

        for ref, step in self._steps.items():
            for phrase in step.phrases:
                if "<" not in phrase and (grams := _trigrams(phrase)):
                    examples[_literals(phrase.split())].append((ref, _normal(phrase), grams))

        return dict(examples)

    def _nearby(
        self, text: str, tokens: list[str], limit: int, banned: frozenset[str]
    ) -> tuple[PhraseMatch, ...]:
        # Only literal captures can supply a slot or delegate a choice. In particular,
        # never treat a quoted message as part of an approximate command.
        if not tokens or any(w[0] in _QUOTES for w in tokens):
            return ()

        query = _trigrams(text)

        if not query:
            return ()

        best: dict[str, tuple[float, str]] = {}

        for ref, phrase, grams in self._examples.get(_literals(tokens), ()):
            if ref in banned:
                continue

            shared = len(query & grams)
            score = shared * shared / (len(query) * len(grams))

            if score >= _MIN_SIMILARITY**2 and (ref not in best or score > best[ref][0]):
                best[ref] = score, phrase

        ranked = sorted((-score, ref, phrase) for ref, (score, phrase) in best.items())

        # The ordinary matcher has already handled known polite additions. An extra word
        # can now be a condition or a negation. A missing word can be the action itself.
        if ranked and _only_added_words(_normal(text).split(), ranked[0][2].split()):
            return ()

        return tuple(
            PhraseMatch(ref, text, phrase, {}, approximate=True)
            for _, ref, phrase in ranked[:limit]
        )

    def in_scope(self, match: PhraseMatch, state: ObservedState) -> bool:
        """Does the current screen supply the kinds of selections the step needs?"""
        # A parent explicitly supplied by the user can be looked up by
        # the host. Never discard it by retrying an unsuccessful lookup.
        available = set(state.selection) | set(match.values)
        available.update(k for f in state.facts if f.name == "selected" for k, _ in f.args)

        return all(
            k in available
            for f in self._steps[match.ref].requires
            if f.name == "selected"
            for k, _ in f.args
        )


def phrase_components(match: PhraseMatch) -> tuple[PhraseMatch, ...]:
    """List a match together with the record and child matches it is made of."""
    if isinstance(match, Inspection) and match.record:
        return (match.record, match.child, match) if match.child else (match.record, match)

    return (match,)


def selected_ids(state: ObservedState, kind: str) -> set[str]:
    """Prefer a host's stable identifier over the short name in a selected fact."""
    if kind in state.selection:
        return {state.selection[kind]}

    return {v for f in state.facts if f.name == "selected" for k, v in f.args if k == kind}


def _record_frames(phrases: Sequence[str]) -> dict[str, set[str]]:
    """Group the final words of record phrases by the wording that precedes them."""
    frames: dict[str, set[str]] = defaultdict(set)

    for phrase in phrases:
        head, _, tail = phrase.rpartition(" ")

        if (
            "<" not in phrase
            and tail.isalpha()
            and tail not in _PROTECTED
            and head.endswith(
                (
                    " this",
                    " the current",
                    " the selected",
                    " the latest",
                    " the newest",
                    " the most recent",
                )
            )
        ):
            frames[head].add(tail)

    return frames


def _record_names(step: Step, phrases: Sequence[str]) -> Iterator[tuple[str, str]]:
    """Reuse a record name only after two independent pairs in this same step.

    If the examples use both 'song' and 'track' after 'open the newest'
    and 'open the latest', they can also do so after 'show the newest'.
    Preserve the full prefix, including which record the user asked for.
    """
    if not selection_only(step):
        return

    noun = selection_kind(step.results_in or step.requires)

    if not noun:
        return

    frames = _record_frames(phrases)

    for alias in {other for names in frames.values() for other in names if other != noun}:
        if sum({noun, alias} <= names for names in frames.values()) < 2:
            continue

        for head, names in frames.items():
            for source, target in ((noun, alias), (alias, noun)):
                if source in names and target not in names:
                    yield f"{head} {target}", f"{head} {source}"


def _record_contexts(
    steps: Mapping[StepKey, Step], owners: Mapping[str, set[StepKey]]
) -> dict[tuple[StepKey, str, str, str], set[str]]:
    """Collect the ways each step names a record between the same surrounding words."""
    # The key includes the step, so evidence must come from one operation.
    contexts: dict[tuple[StepKey, str, str, str], set[str]] = defaultdict(set)

    for key, step in steps.items():
        subject = selection_kind(step.requires)
        destination = selection_kind(step.results_in)

        if not subject or step.user_input:
            continue

        for raw in step.phrases:
            phrase = _normal(raw)

            if "<" in phrase or len(owners[phrase]) != 1:
                continue

            words = phrase.split()

            for group, forms in (
                ("selected", ("this", "the selected", "the current")),
                ("latest", ("the latest", "the newest", "the most recent")),
            ):
                noun = destination if destination and group == "latest" else subject

                if words.count(noun) != 1:
                    continue

                i = words.index(noun)

                for form in forms:
                    start = i - len(form.split())

                    if start < 1 or words[start:i] != form.split():
                        continue

                    before, after = " ".join(words[:start]), " ".join(words[i + 1 :])
                    contexts[key, group, before, after].add(f"{form} {noun}")

    return contexts


def _alternative_forms(
    contexts: Mapping[tuple[StepKey, str, str, str], set[str]],
) -> tuple[dict[tuple[StepKey, str], set[str]], dict[tuple[str, str], set[str]]]:
    """Pair forms seen in one context, per step and per group across steps."""
    same: dict[tuple[StepKey, str], set[str]] = defaultdict(set)
    shared: dict[tuple[str, str], set[str]] = defaultdict(set)

    for (key, group, _, _), forms_seen in contexts.items():
        for source in forms_seen:
            same[key, source].update(forms_seen - {source})
            shared[group, source].update(forms_seen - {source})

    return same, shared


def _fragments(
    steps: Mapping[StepKey, Step], owners: Mapping[str, set[StepKey]]
) -> dict[StepKey, set[tuple[str, str]]]:
    """Swap one way of naming a record, supported by two matching authored contexts.

    "Read the notes on this version" and "... on the selected version" license
    the same change in "any feedback on this version". Never exchange a current
    selection for the most recent record. Do not derive further rules from guesses.
    """
    variants: dict[StepKey, set[tuple[str, str]]] = defaultdict(set)
    contexts = _record_contexts(steps, owners)
    same, shared = _alternative_forms(contexts)

    for (key, group, before, after), originals in contexts.items():
        for source in originals:
            replacements = same[key, source]

            if selection_only(steps[key]):
                replacements = replacements | shared[group, source]

            for other in replacements:
                candidate = f"{before} {other} {after}".strip()

                if candidate not in owners:
                    variants[key].add((candidate, f"{before} {source} {after}".strip()))

    return variants


def selection_kind(facts: frozenset[Fact]) -> str | None:
    """Return the one kind of thing the selection facts name, or None if not exactly one."""
    kinds = {k for fact in facts if fact.name == "selected" for k, _ in fact.args}

    return next(iter(kinds)) if len(kinds) == 1 else None


def _references(tokens: list[str], subject: str) -> Iterator[list[str]]:
    """Try the ordinary ways of spelling one reference. Preserve all other words."""
    words = [w.casefold() for w in tokens]

    if words.count("its") + words.count("it") != 1:
        return

    if words[-1] == "it":
        yield [*tokens[:-1], "this", subject]

        yield [*tokens[:-1], "the", "selected", subject]
    elif "its" in words:
        i = words.index("its")

        if i == 0 or i == len(words) - 1:
            return

        head, tail = tokens[:i], tokens[i + 1 :]

        yield [*head, "the", *tail]

        yield [*head, "this", subject + "'s", *tail]

        for prep in ("on", "for"):
            yield [*head, "the", *tail, prep, "this", subject]


def selection_only(step: Step) -> bool:
    """A named selection or an inspection, with no other declared action."""
    if _read_only(step) and not step.results_in:
        return True

    if len(step.results_in) != 1 or step.user_input:
        return False

    result = next(iter(step.results_in))

    return result.name == "selected" and len(result.args) == 1 and result.args[0][1] == WILDCARD


def _heads(phrase: str, step: Step) -> Iterator[str]:
    if selection_only(step) and phrase.startswith("show the "):
        yield "show me " + phrase.removeprefix("show ")

    for verbs in (_OPEN, _PLAY, _READ if _read_only(step) else ()):
        for head in sorted(verbs, key=len, reverse=True):
            if phrase.startswith(head + " "):
                tail = phrase[len(head) + 1 :]

                if tail.split()[0] not in _PARTICLES:
                    for replacement in verbs:
                        if replacement != head:
                            yield f"{replacement} {tail}"

                break


def _pairs(phrases: Sequence[str]) -> Iterator[str]:
    """Two examples establish an exchange. Only another authored line can use it."""

    def valid(head: list[str]) -> bool:
        return (
            1 <= len(head) <= 3
            and head[0].isalpha()
            and head[0] not in _PROTECTED
            and all(word in _PARTICLES for word in head[1:])
        )

    exchanges: dict[str, set[str]] = defaultdict(set)
    prefixes: set[str] = set()
    split = [phrase.split() for phrase in phrases]

    for words in split:
        prefixes.update(" ".join(words[:i]) for i in range(1, len(words)))

    for a, b in combinations(split, 2):
        common = 0

        while common < min(len(a), len(b)) and a[-common - 1] == b[-common - 1]:
            common += 1

        if not common or (common == 1 and not a[-1].startswith("<")):
            continue

        if valid(a[:-common]) and valid(b[:-common]):
            x, y = " ".join(a[:-common]), " ".join(b[:-common])
            exchanges[x].add(y)
            exchanges[y].add(x)

    for old, heads in exchanges.items():
        for source in phrases:
            if not source.startswith(old + " "):
                continue

            tail = source[len(old) + 1 :]

            # Never infer "select <id>" from "select track <id>", or shorten
            # a scoped command to a prefix of another example.
            if tail.split()[0] in _PARTICLES or _slot(tail):
                continue

            for new in heads:
                candidate = new + " " + tail

                if candidate not in prefixes:
                    yield candidate


def _questions(step: Step, phrases: Sequence[str]) -> Iterator[str]:
    if not _read_only(step):
        return

    fields = {_normal(step.look or "").removeprefix("the user looks at ")}

    for phrase in phrases:
        for head in ("show me ", "show ", "check ", "read ", "tell me "):
            if phrase.startswith(head):
                fields.add(phrase.removeprefix(head))

                break

    for name in sorted(fields):
        if name and "<" not in name:
            for lead in ("what is", "what's", "what are", "tell me"):
                yield lead + " " + name

            yield f"what does {name} say"


@traced("clew.phrases.suggest")
def suggest_phrases(step: Step) -> list[str]:
    """Return candidates for author review. Never change the scenario or the live index."""
    original = tuple(_normal(p) for p in step.phrases if p.strip())
    proposed = set(_pairs(original))

    # This wider dictionary is for review only. It may change the intended meaning.
    for phrase in original:
        for family in (
            ("play", "watch", "screen"),
            ("open", "pick", "switch to", "select", "choose"),
            ("write", "add", "leave", "log", "record", "post"),
            ("show", "display", "list", "bring up"),
            ("start", "launch", "begin"),
        ):
            for head in family:
                if phrase.startswith(head + " "):
                    proposed.update(verb + phrase[len(head) :] for verb in family)

    result = sorted(proposed.difference(original))
    annotate(clew_step=step.id, clew_count=len(result))

    return result


def _parts(tokens: list[str]) -> Iterator[list[str]]:
    part: list[str] = []
    previous = ""
    punctuation = (",", ".", ";", "?", "!")

    for token in tokens:
        lower = token.casefold()

        if lower in _JOIN or token in punctuation:
            if part:
                yield part
                part = []
            elif not (previous == "punctuation" or (previous == "and" and lower == "then")):
                yield []

            previous = lower if lower in _JOIN else "punctuation"
        elif token.endswith(punctuation):
            yield [*part, token.rstrip(",.;?!")]
            part = []
            previous = "punctuation"
        else:
            part.append(token)
            previous = ""

    yield part


@traced("clew.phrases.withdrawal")
def is_withdrawal(message: str) -> bool:
    """Check a chat reply for an explicit stop before interpreting it as a slot or correction."""
    cancelled = _withdrawn(message)
    annotate(clew_cancelled=cancelled)

    return cancelled


def split_clauses(request: str) -> tuple[str, ...]:
    """Keep every clause for a single decision, respecting quotes and the local size limits."""
    if len(request) > _MAX_LENGTH or any(c in request for c in "<>"):
        return ()

    parts = tuple(_parts(_tokens(request.strip().rstrip(".?!").rstrip())))

    if len(parts) > _MAX_PARTS or not all(parts):
        return ()

    return tuple(" ".join(part) for part in parts)


def _trigrams(text: str) -> set[str]:
    value = " " + _normal(text) + " "

    return {value[i : i + 3] for i in range(len(value) - 2)}


def _only_added_words(left: list[str], right: list[str]) -> bool:
    """Does one wording merely add words to the other without replacing any?"""
    if len(left) == len(right):
        return False

    short, long = (left, right) if len(left) < len(right) else (right, left)
    remaining = iter(long)

    return all(word in remaining for word in short)


def _identifier(token: str) -> str:
    """Unwrap a backtick span only where the grammar expects a record or number."""
    return token.strip("`") if token.startswith("`") and token.endswith("`") else token


def _owner_index(words: Sequence[str]) -> int | None:
    """Recognize a possessive after the verb, outside quoted text."""
    for i in range(1, len(words) - 1):
        word = words[i]

        if len(word) <= 2 or not word.casefold().endswith(("'s", "\u2019s")):
            continue

        if word[0] in _QUOTES and not word.startswith("`"):
            continue

        head = _trim(list(words[:i]), _PREFIXES, start=True)

        if i == 1 or " ".join(head).casefold() in _OPEN + _READ + _PLAY:
            return i

        # An intervening word can also be part of a full name or ID. Don't
        # drop an explicit reference just because it needs a longer lookup.
        if word[0].isupper() or _literals([word]) or head[0].casefold() in _OPEN + _READ:
            return i

    return None


def _compact_owner_index(words: list[str]) -> int | None:
    """Recognize an ID followed by an ordered selection, with or without a restriction."""
    without_suffix = _trim(words, _ENDINGS, start=False)
    plain = _trim(without_suffix, _PREFIXES, start=True)

    if len(plain) < 4:
        return None

    for size in (3, 4):
        if len(plain) <= size or plain[1 - size].casefold() not in _ORDER_WORDS:
            continue

        record = _identifier(plain[-size])

        if (
            " ".join(plain[:-size]).casefold() in _OPEN + _READ
            and record.isascii() and record[:1].isalpha() and any(map(str.isdigit, record))
            and all(c.isalnum() or c in "_-" for c in record)
        ):
            return len(without_suffix) - size

    return None


def has_named_owner(request: str) -> bool:
    """Protect clauses from rewrites that could silently lose their named record."""
    return any(
        _owner_index(part) is not None
        or _compact_owner_index(part) is not None
        or _of_owner(part) is not None
        for part in _parts(_tokens(request))
    )


def _of_owner(words: list[str]) -> tuple[list[str], list[str], list[str]] | None:
    """Recognize a field followed by a container and explicit record ID."""
    words = _trim(_trim(words, _PREFIXES, start=True), _ENDINGS, start=False)
    lowered = [word.casefold() for word in words]

    if lowered.count("of") != 1:
        return None

    separator = lowered.index("of")
    record = words[separator + 1 :]

    if len(record) != 2 or not re.fullmatch(
        r"[a-z][a-z0-9_-]*[0-9][a-z0-9_-]*", _identifier(record[-1]), re.I,
    ):
        return None

    for end in range(min(3, separator - 1), 0, -1):
        if " ".join(lowered[:end]) in _OPEN + _READ:
            start = end + (lowered[end] == "the")

            if start < separator:
                return words[:end], words[start:separator], record

    return None


def _owner_pattern(words: tuple[str, ...]) -> tuple[tuple[str, ...], str] | None:
    """Index both '<person>'s report' and 'the report by <person>' by the same words."""
    if not words or sum(w.count("<") for w in words) != 1:
        return None

    if (i := _owner_index(words)) is not None:
        name = _slot(words[i][:-2])

        if name:
            return (*words[:i], "", *words[i + 1 :]), name

    if len(words) < 4 or words[-2] not in {"for", "of", "by", "on"}:
        return None

    name = _slot(words[-1])

    if name:
        for n in range(min(3, len(words) - 3), 0, -1):
            if " ".join(words[:n]) in _OPEN + _READ:
                start = n + 1 if words[n] == "the" else n
                field = words[start:-2]

                if field:
                    return (*words[:n], "", *field), name

    return None


def _selection(step: Step, phrase: str) -> str | None:
    """Infer a record type only from an explicit, single-record selection."""
    words = phrase.split()

    if (
        len(words) != 3
        or words[0] not in _SELECT
        or not words[1].isalpha()
        or _slot(words[2]) != words[1]
        or step.user_input
        or not step.action_target
        or len(step.results_in) != 1
    ):
        return None

    result = next(iter(step.results_in))

    if result.name == "selected" and result.args == ((words[1], words[2]),):
        return words[1]

    return None


def _selection_verbs(
    steps: Mapping[StepKey, Step], owners: Mapping[str, set[StepKey]]
) -> dict[str, set[str]]:
    """Require a pair such as 'select album <album>' and 'pick album <album>'.

    Another step may reuse 'pick' only with its own explicit noun and typed
    selection. Never transfer a verb to a bare ID, a write or a personal step.
    """
    verbs: dict[str, set[str]] = defaultdict(set)

    for key, step in steps.items():
        heads = {
            phrase.split()[0]
            for raw in step.phrases
            if owners[phrase := _normal(raw)] == {key} and _selection(step, phrase)
        }

        for verb in heads:
            verbs[verb].update(heads - {verb})

    return verbs


def _choice_phrases(noun: str) -> Iterator[str]:
    article = "an" if noun[0] in "aeiou" else "a"
    plural = noun + ("es" if noun.endswith(("s", "x", "sh", "ch")) else "s")

    if noun.endswith("y") and len(noun) > 1 and noun[-2] not in "aeiou":
        plural = noun[:-1] + "ies"

    for verb in _SELECT:
        for which in (article, "any", "some"):
            yield f"{verb} {which} {noun}"

        yield f"{verb} one of the {plural}"


def _capture(
    pattern: tuple[str, ...], tokens: list[str], free: frozenset[str]
) -> dict[str, str] | None:
    extra = len(tokens) - len(pattern)

    if extra < 0:
        return None

    captures: dict[str, str] = {}
    pos = 0

    for word in pattern:
        token = tokens[pos]
        pos += 1
        name = _slot(word)

        if not name:
            if word != token.casefold():
                return None

            continue

        if token.startswith("`"):
            if not token.endswith("`"):
                return None  # A possessive must go through the owner checks.

            value = _identifier(token)
        elif token[0] in _QUOTES:
            value = token[1:-1]
        else:
            if name in free and extra:
                values = tokens[pos - 1 : pos + extra]

                if any(
                    w[0] in _QUOTES
                    or w.casefold() in _JOIN
                    or w.endswith((",", ".", ";", "?", "!"))
                    for w in values
                ):
                    return None

                pos += extra
                extra = 0
                value = " ".join(values)
            else:
                if token.casefold() in _JOIN:
                    return None

                value = token

        if not value.strip() or any(c in value for c in "<>\r\n") or value == "*":
            return None

        if captures.setdefault(name, value) != value:
            return None

    return captures if pos == len(tokens) else None


def ranked_selection(ref: str, step: Step, kind: str, request: str) -> PhraseMatch | None:
    """Check the original words against the action chosen by ranked search.

    An empty capture means the action has a trailing argument but we cannot
    read it as one name. The planner must withhold example defaults then too.
    """
    text = request.strip().rstrip(".?!")
    parsed = _tokens(text)
    # A broken quote can still identify the command, never its value.
    tokens = _trim(parsed or text.split(), _PREFIXES, start=True)
    literal = tuple(t.casefold() for t in tokens)

    for phrase in _instructions(step):
        words = tuple(phrase.split())

        if len(words) < 3 or words[-2:] != (kind, f"<{kind}>"):
            continue

        verb = words[:-3] if words[-3] == "the" else words[:-2]

        for head in ((*verb, kind), (*verb, "the", kind)):
            if literal[:len(head)] != head or len(tokens) <= len(head):
                continue

            pattern = (*head, words[-1])
            values = None

            if parsed:
                values = _capture(pattern, tokens, frozenset()) or _capture(
                    pattern, _trim(tokens, _ENDINGS, start=False), frozenset()
                )

            return PhraseMatch(ref, request, phrase, values or {})

    return None


def _brief(step: Step, phrase: str) -> Iterator[str]:
    """Short commands still need the same operation, subject and modifiers."""
    words = phrase.split()
    subject = selection_kind(step.requires)

    if (
        len(words) >= 3
        and words[1] == "its"
        and subject
        and _read_only(step)
        and words[0] in _READ
        and "<" not in phrase
    ):
        yield " ".join([words[0], subject, *words[2:]])

        return

    if len(words) < 3 or words[1] not in {"the", "a", "an"}:
        return

    verb, tail = words[0], words[2:]

    if verb in _PROTECTED or not tail[0].isalpha():
        return

    if "<" in phrase:
        # Keep a literal operation and object before a final argument. The
        # normal resolver must still validate the value and destination.
        if len(tail) >= 3 and _slot(tail[-1]) and phrase.count("<") == 1:
            yield " ".join([verb, *tail])

        return

    yield " ".join([verb, *tail])

    if (
        len(tail) == 2
        and tail[0] in {"latest", "newest", "selected", "current"}
        and tail[1] in {subject, selection_kind(step.results_in)}
    ):
        yield f"{verb} {tail[1]} {tail[0]}"

    if not _read_only(step) or verb not in _READ:
        return

    for head in ("read", "show", "check"):
        yield " ".join([head, *tail])

    if not subject or len(tail) < 4 or tail[-1] != subject:
        return

    # "Read the notes on this version" can be shortened to "read version
    # notes". Never drop a modifier such as newest or a named owner.
    for ending in (
        ["this", subject],
        ["the", "current", subject],
        ["the", "selected", subject],
        ["the", "latest", subject],
        ["the", "newest", subject],
    ):
        if tail[-len(ending) :] != ending:
            continue

        field = tail[: -len(ending)]

        if len(field) > 1 and field[-1] in {"of", "on", "for"}:
            for head in ("read", "show", "check"):
                if ending[1] in {"latest", "newest"}:
                    yield " ".join([head, ending[1], subject, *field[:-1]])

                    yield " ".join([head, subject, *field[:-1], ending[1]])
                else:
                    yield " ".join([head, subject, *field[:-1]])

                yield " ".join([head, *ending[:-1], subject + "'s", *field[:-1]])


def _evidence(step: Step, phrases: tuple[str, ...]) -> Iterator[tuple[str, str]]:
    """Require all words, including scope, polarity, time and values, to agree."""
    if not phrases:
        return

    for text in _instructions(step):
        if not _JOIN.intersection(text.split()):
            yield text, text

            for variant in _brief(step, text):
                yield variant, text

    parent = selection_kind(step.requires)
    selection = selection_kind(step.results_in)

    for phrase in phrases:
        if _JOIN.intersection(phrase.split()):
            continue

        # A named option can be selected by its full label. Require both
        # an authored pair and a declared selection under the current parent.
        if (
            parent
            and selection
            and len(step.results_in) == 1
            and not step.user_input
            and phrase.startswith("select the ")
            and phrase.endswith(" " + selection)
            and "<" not in phrase
            and "choose " + phrase.removeprefix("select ") in phrases
        ):
            target = phrase.removeprefix("select ")

            yield f"go to {target}", phrase

            yield f"go to {target} for this {parent}", phrase

        if (
            parent
            and selection
            and len(step.results_in) == 1
            and f"<{selection}>" in phrase
            and phrase.startswith(("open ", "select ", "pick "))
        ):
            for variant in (phrase, *_heads(phrase, step)):
                yield f"{variant} for this {parent}", phrase

        for variant in _brief(step, phrase):
            yield variant, phrase
