"""Find a single declared operation when an entire example did not match.

Keep distinct answer fields separate even when the host implements several
of them with one step. A rank is a retrieval check, never permission to act.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache

from clew._phrase_text import ENDINGS as _ENDINGS
from clew._phrase_text import PREFIXES as _PREFIXES
from clew._phrase_text import PROTECTED as _PROTECTED
from clew._phrase_text import QUOTES as _QUOTES
from clew._phrase_text import READ as _READ
from clew._phrase_text import RankSteps as _RankSteps
from clew._phrase_text import instructions as _instructions
from clew._phrase_text import literals as _literals
from clew._phrase_text import normal as _normal
from clew._phrase_text import read_only as _read_only
from clew._phrase_text import tokens as _tokens
from clew._phrase_text import trim as _trim
from clew.index import tokenize
from clew.model import Fact, Step
from clew.phrases import (
    PhraseIndex,
    PhraseMatch,
    selection_kind,
    split_clauses,
)
from clew.telemetry import traced

_QUESTIONS = ("what is", "what are", "what's", "whats", "what's in", "whats in")
_READ_HEADS = tuple(
    sorted((*_READ, *_QUESTIONS, "scroll through", "dig into"), key=len, reverse=True)
)
_CHANGE = frozenset({"set", "put", "move", "make", "mark", "change", "switch"})
_BEGIN = frozenset({"start", "begin"})
_NAVIGATION = ("hop over to", "get into", "look up")


@dataclass(frozen=True)
class _Change:
    """One fixed field value on exactly the record that the action requires."""

    ref: str
    kind: str
    record: str
    field: str
    label: tuple[str, ...]
    phrases: tuple[str, ...]
    operations: frozenset[str]
    activities: frozenset[str]
    names: frozenset[str] = frozenset()

    @classmethod
    def from_step(cls, ref: str, step: Step, free: frozenset[str]) -> _Change | None:
        if (
            not step.action
            or not step.action_target
            or step.user_input
            or len(step.results_in) != 1
            or step.slots & free
        ):
            return None

        effect = next(iter(step.results_in))
        args = dict(effect.args)
        value = args.pop(effect.name, "")

        if len(args) != 1 or not value.replace("_", "").isalpha():
            return None

        kind, record = next(iter(args.items()))

        if (
            record == "*" or selection_kind(step.requires) != kind
            or Fact.of("selected", **{kind: record}) not in step.requires
        ):
            return None

        label = value.casefold().replace("_", " ")
        authored = tuple(_normal(p) for p in step.phrases if p.strip())
        phrases = tuple(
            p for p in authored if _sets_value(p, label, kind, record, effect.name)
        )

        if not phrases:
            return None

        verbs = frozenset(v for p in authored if (v := _operation(p, kind, record)))
        # "start the <owner>" and "begin <activity> on the <owner>" express
        # the same result only when both are examples for this exact step.
        activities = frozenset(
            parts[1] for p in authored
            if (parts := p.split()) and len(parts) == 5 and parts[0] in _BEGIN
            and parts[2:] == ["on", "the", kind]
            and parts[1].isalpha() and parts[1] not in _PROTECTED
        ) if verbs & _BEGIN else frozenset()

        return cls(
            ref, kind, record, effect.name, tuple(label.split()), phrases, verbs, activities,
        )

    def match(self, words: list[str], text: str) -> PhraseMatch | None:
        """Account for every word around an intact value, including any typed ID."""
        head = words[0].casefold()

        if head not in _CHANGE | self.operations and not any(
            p.startswith(head + " ") for p in self.phrases
        ):
            return None

        if (pos := next((i for i, w in enumerate(words) if w.casefold() == "so"), -1)) >= 0:
            # A purpose can only repeat this same activity, never grant
            # permission for a new action or a second record.
            purpose = [w.casefold() for w in words[pos:]]

            if (
                len(purpose) != 5 or purpose[:3] != ["so", "i", "can"]
                or purpose[3] not in self.operations or purpose[4] not in self.activities
            ):
                return None

            words = words[:pos]

        target = ""
        tail = []

        for raw in words[1:]:
            if any(c.isdigit() for c in raw) or "_" in raw:
                if target or not all(c.isalnum() or c in "_-" for c in raw):
                    return None

                target = raw
                tail.append("<id>")
            else:
                tail.extend(raw.casefold().split("-"))

        bindings = {}
        sources = self.phrases

        if target:
            if self.record == f"<{self.kind}>":
                bindings[self.kind] = target
            elif self.record == target:
                sources = tuple(p for p in sources if target.casefold() in p.split())
            else:
                return None
        else:
            sources = tuple(p for p in sources if not _literals(p.split()) and "<" not in p)

        if not sources:
            return None

        if not self._requested(head, tuple(tail), bool(target)):
            return None

        return PhraseMatch(self.ref, text, sources[0], bindings)

    def _requested(self, head: str, tail: tuple[str, ...], named: bool) -> bool:
        if head in self.operations:
            if tail and self._owner(tail, named):
                return True

            if (
                len(tail) >= 3 and tail[1] == "on" and head in _BEGIN
                and any(tail[0] in (act, act.removesuffix("e") + "ing") for act in self.activities)
            ):
                return self._owner(tail[2:], named)

        if any(self._label(tail, named, (activity,)) for activity in self.activities):
            return True

        if head == "mark" and any(
            self._label(tail, named, (verb.removesuffix("e") + "ed",))
            for verb in self.operations if len(verb) >= 4
        ):
            return True

        return self._label(tail, named, self.label)

    def _label(self, tail: tuple[str, ...], named: bool, label: tuple[str, ...]) -> bool:
        size = len(label)

        if tail[-size:] == label:
            subject = tail[:-size]

            if subject[-1:] in (("to",), ("into",), ("in",), ("as",), ("for",)):
                subject = subject[:-1]
        elif tail[:size] == label:
            subject = tail[size:]
        elif tail[-size - 1 : -1] == label and tail[-1] in {self.field, "state"}:
            subject = tail[: -size - 1]

            if subject[-2:] in (("in", "the"), ("into", "the")):
                subject = subject[:-2]
        else:
            return False

        if len(subject) == 2 and not named:
            if subject[-1] == self.kind and len(subject[0]) == 3 and _echo(subject[0], "the"):
                return True

            if subject[0] == self.kind and _echo(subject[1], self.field):
                return True

        if subject[-1:] == (self.field,):
            subject = subject[:-1]

            if subject in {("its",), ("the",)}:
                return not named

        return self._owner(subject, named)

    def _owner(self, subject: tuple[str, ...], named: bool) -> bool:
        if named:
            return subject in {("<id>",), (self.kind, "<id>")}

        if len(subject) == 1 and subject[0] in self.names:
            return True

        return subject in {
            (), ("it",), ("this", "one"), (self.kind,), ("the", self.kind), ("this", self.kind),
            ("the", "selected", self.kind), ("the", "current", self.kind),
        }


class CommandIndex(PhraseIndex):
    """Extend the existing second search without changing precedence or host validation."""

    @cached_property
    def _commands(self) -> dict[tuple[str, str], dict[str, PhraseMatch]]:
        return self._compile(tuple(self._steps.items()))

    @staticmethod
    @lru_cache(maxsize=8)
    @traced("clew.phrases.compile_commands")
    def _compile(
        catalog: tuple[tuple[str, Step], ...],
    ) -> dict[tuple[str, str], dict[str, PhraseMatch]]:
        """Cache only authored data across planners. Hosts receive fresh matches."""
        index: dict[tuple[str, str], dict[str, PhraseMatch]] = defaultdict(dict)
        qualifiers = _qualifiers(catalog)

        for ref, step in catalog:
            read = _read_only(step) and not step.results_in

            if read and selection_kind(step.requires) and not step.slots:
                for line in _instructions(step):
                    index["look", line][ref] = PhraseMatch(ref, "", line, {})

            # A selection instruction with its one ID left blank can be
            # offered for review. Never remove a condition or other argument.
            kind = selection_kind(step.results_in)

            if (
                kind and step.action_target and step.action and step.phrases
                and step.results_in == {Fact.of("selected", **{kind: f"<{kind}>"})}
            ):
                for line in _instructions(step):
                    words = line.split()

                    if words.count(f"<{kind}>") == 1 and kind in words:
                        words.remove(f"<{kind}>")
                        form = " ".join(words)

                        if "<" not in form:
                            index["unbound", form][ref] = PhraseMatch(ref, "", line, {})

            for source in step.phrases:
                phrase = _normal(source)
                hit = PhraseMatch(ref, "", phrase, {})

                if read:
                    for field in _fields(step, phrase):
                        index["read", field][ref] = hit

                    for name, review in _short_fields(step, phrase, qualifiers):
                        index["read", name].setdefault(
                            ref, PhraseMatch(ref, "", phrase, {}, approximate=review),
                        )
                else:
                    for form in _abbreviations(step, phrase):
                        index["brief", form][ref] = hit

                    for form in _transfer(step, phrase):
                        index["action", form][ref] = hit

        return index

    def _one(self, tokens: list[str]) -> tuple[PhraseMatch, ...]:
        if direct := super()._one(tokens):
            return direct

        if not tokens or not all(tokens):
            return ()

        words = _trim(_trim(tokens, _PREFIXES, start=True), _ENDINGS, start=False)

        if len(words) < 2 or any(w[0] in _QUOTES for w in words):
            return ()

        text = " ".join(tokens)
        query = " ".join(words).casefold().replace("\u2019", "'")

        for head in _NAVIGATION:
            if query.startswith(head + " "):
                tail = words[len(head.split()):]

                return self._navigate(text, tail)

        field = _field(query.lstrip("."))

        if not field:
            hits = {
                ref: replace(hit, text=text, values={})
                for ref, hit in self._commands.get(("action", query), {}).items()
            }

            for change in self._changes:
                if match := change.match(words, text):
                    hits[match.ref] = match

            return tuple(hits.values())

        candidates = self._commands.get(("read", field))

        if not candidates:
            simple = field.removesuffix(" rn").removesuffix(" right now").removesuffix(" the")
            label = simple if simple != field else _repeated_field(field)

            if label is not None:
                candidates = self._commands.get(("read", label))

        if not candidates:
            return ()

        return tuple(replace(hit, text=text, values={}) for hit in candidates.values())

    def _selects_named_record(self, hit: PhraseMatch) -> bool:
        """Whether the hit only selects one record that the command itself names."""
        step = self._steps[hit.ref]
        kind = selection_kind(step.results_in)

        return bool(
            kind and step.action_target and not step.user_input and kind not in self._free
            and step.results_in == {Fact.of("selected", **{kind: f"<{kind}>"})}
            and kind in hit.values and kind in hit.phrase.split()
        )

    # wanna-split: ignore[WS201] # the loop is the whole method; a helper would only rename it
    def _navigate(self, text: str, tail: list[str]) -> tuple[PhraseMatch, ...]:
        """Preserve the whole object of a named navigation command."""
        hits: dict[tuple[str, tuple[tuple[str, str], ...]], PhraseMatch] = {}

        for head in ("open", "select"):
            for hit in self._find([head, *tail]):
                if not self._selects_named_record(hit):
                    continue

                key = hit.ref, tuple(sorted(hit.values.items()))
                hits.setdefault(key, replace(hit, text=text))

        return tuple(hits.values())

    def _repeated_id_choices(self, tokens: list[str]) -> list[PhraseMatch]:
        """Select by the final ID token, reading the command without its repeated noun."""
        owner = tokens[1].casefold()
        choices = [
            hit for hit in self._find([*tokens[:2], tokens[-1]])
            if hit.values == {owner: tokens[-1]}
            and self._steps[hit.ref].results_in == {
                Fact.of("selected", **{owner: f"<{owner}>"})
            }
        ]

        return choices

    def _second(self, tokens: list[str], rank: _RankSteps) -> tuple[PhraseMatch, ...]:
        if hits := super()._second(tokens, rank):
            return hits

        if not tokens or not all(tokens):
            return ()

        text = " ".join(tokens)
        words = _trim(_trim(tokens, _PREFIXES, start=True), _ENDINGS, start=False)
        query = _normal(" ".join(words))

        if (
            len(tokens) == 4 and _literals(tokens[3:])
            and _echo(tokens[2].casefold(), tokens[1].casefold())
        ):
            # Require the complete selection command, a repeated noun and
            # the original final ID. The host checks that exact ID as usual.
            choices = self._repeated_id_choices(tokens)

            if choices and (len(choices) > 1 or choices[0].ref in rank(query)):
                return tuple(replace(hit, text=text) for hit in choices)

        if self._free and len(tokens) >= 4:
            # Preserve every token of a free-text argument. Only a missing
            # article before the entire object may be supplied.
            originals = [
                hit for article in ("a", "an", "the")
                for hit in self._find([tokens[0], article, *tokens[1:]])
                if self._free.intersection(hit.values)
                and hit.phrase.startswith(f"{tokens[0].casefold()} {article} ")
            ]

            if originals:
                if len(originals) == 1 and originals[0].ref not in rank(query):
                    return ()

                return tuple(replace(hit, text=text) for hit in originals)

        candidates = self._commands.get(("brief", query))

        if not candidates:
            return ()

        matches = tuple(replace(hit, text=text, values={}) for hit in candidates.values())

        if len(matches) == 1 and matches[0].ref not in rank(query):
            return ()

        return matches

    @cached_property
    def _vocabulary(self) -> frozenset[str]:
        return self._terms(tuple(self._steps.values()))

    @staticmethod
    @lru_cache(maxsize=8)
    def _terms(steps: tuple[Step, ...]) -> frozenset[str]:
        return frozenset(
            word
            for step in steps
            if step.phrases
            for phrase in (*step.phrases, step.action or "", step.look or "")
            for word in tokenize(phrase)
        )

    def overlaps(self, request: str) -> bool:
        """An incomplete request for a known action cannot authorize its nearest neighbour."""
        return not self._vocabulary.isdisjoint(tokenize(request))

    def missing_selection(self, request: str) -> tuple[PhraseMatch, ...]:
        """Allow a person to supply one missing ID, preserving all following actions."""
        parts = split_clauses(request)

        if not parts:
            return ()

        entries = self._commands.get(("unbound", _normal(parts[0])), {})

        if len(entries) != 1:
            return ()

        first = next(iter(entries.values()))
        step = self._steps[first.ref]
        kind = selection_kind(step.results_in)

        if not kind or kind in self._free or (len(parts) > 1 and not step.user_input):
            return ()

        matches = [replace(first, text=parts[0])]

        for part in parts[1:]:
            hits = self._one(_tokens(part))

            if len(hits) != 1 or hits[0].values:
                return ()

            following = self._steps[hits[0].ref]

            if not step.results_in.issubset(following.requires):
                return ()

            matches.append(hits[0])

        return tuple(matches)

    def named_read(self, request: str) -> tuple[PhraseMatch, str] | None:
        """An exact inspection written for a different ID can only be handed to the host."""
        parts = split_clauses(request)

        if len(parts) < 2:
            return None

        picks = self._one(_tokens(parts[0]))

        if len(picks) != 1 or len(picks[0].values) != 1:
            return None

        pick = picks[0]
        kind, value = next(iter(pick.values.items()))
        step = self._steps[pick.ref]

        if (
            kind in self._free or not step.action_target or step.user_input
            or step.results_in != {Fact.of("selected", **{kind: f"<{kind}>"})}
        ):
            return None

        # Match the whole tail, including conjunctions within the read target.
        words = _tokens(request.strip().rstrip(".?!").rstrip())
        tail = words[len(_tokens(parts[0])):]

        if not tail or tail[0].casefold() not in {"and", "then"}:
            return None

        text = " ".join(tail[1:])
        options = self._commands.get(("look", _normal(text)), {})

        if len(options) != 1:
            return None

        read = self._steps[next(iter(options))]

        if len(read.requires) != 1 or selection_kind(read.requires) != kind:
            return None

        fixed = next(iter(read.requires)).kwargs[kind]

        if fixed in {"*", value} or "<" in fixed:
            return None

        return pick, text

    def _nearby(
        self, text: str, tokens: list[str], limit: int, banned: frozenset[str],
    ) -> tuple[PhraseMatch, ...]:
        """The judge may choose a reading. It cannot invent an absent result or field."""
        nearby = super()._nearby(text, tokens, limit, banned)

        if not nearby:
            return ()

        words = _trim(_trim(tokens, _PREFIXES, start=True), _ENDINGS, start=False)
        query = _normal(" ".join(words))
        options = []

        for hit in nearby:
            step = self._steps[hit.ref]

            if any(f.name != "selected" for f in step.results_in):
                # A literal command or a complete outcome has already had its turn.
                continue

            if _read_only(step) and (step.requires or step.results_in or step.slots):
                # A read on a specific record must keep the requested field.
                # A standalone display can still suggest a topic for review.
                field = _field(query)

                if not field and query.split()[:1] != hit.phrase.split()[:1]:
                    continue

                content = set((field or query).split()) - _PROTECTED

                if content.isdisjoint((_field(hit.phrase) or hit.phrase).split()):
                    continue

            options.append(hit)

        return tuple(options)

    # API-002: cleaning the raw request is this method's job.
    def outcome(self, text: str, ranked: set[str]) -> PhraseMatch | None:  # colint: ignore[API-002]
        """An unambiguous result constrains ranked planning even for pre-split intents.

        Do not introduce captures into a ranked plan. A host must validate
        those via the phrase route. Multiple readings still need ranking.
        """
        words = _tokens(text.strip().rstrip(".?!").rstrip())
        hits = self._one(words) or self._second(words, lambda _: ranked)

        if (
            len(hits) != 1 or hits[0].values or hits[0].choice or hits[0].approximate
            or hits[0].qualifier
        ):
            return None

        hit = hits[0]
        step = self._steps[hit.ref]

        if _read_only(step) and not step.results_in:
            return hit

        if len(step.results_in) == 1 and selection_kind(step.results_in):
            return hit

        return hit if any(c.ref == hit.ref for c in self._changes) else None

    @cached_property
    def _changes(self) -> tuple[_Change, ...]:
        return self._effects(tuple(self._steps.items()), self._free)

    @staticmethod
    @lru_cache(maxsize=8)
    def _effects(
        catalog: tuple[tuple[str, Step], ...], free: frozenset[str],
    ) -> tuple[_Change, ...]:
        names = _names(step for _, step in catalog)

        return tuple(
            replace(change, names=names.get((change.kind, change.record), frozenset()))
            for ref, step in catalog
            if (change := _Change.from_step(ref, step, free))
        )


def _qualifiers(catalog: tuple[tuple[str, Step], ...]) -> Counter[tuple[str, str]]:
    """Count the words that authored read phrases put before their record kind."""
    qualifiers: Counter[tuple[str, str]] = Counter()

    for _, step in catalog:
        if not _read_only(step) or not (owner := _single_owner(step)):
            continue

        for source in set(step.phrases):
            words = _normal(source).split()

            for i, word in enumerate(words[:-1]):
                if (
                    words[i + 1] == owner and word.isalpha()
                    and word not in _PROTECTED and word not in _READ
                ):
                    qualifiers[owner, word] += 1

    return qualifiers


def _echo(word: str, known: str) -> bool:
    """Check a repeated descriptor or the article next to a complete owner.

    Only call this after identifying the full object. Never try a
    different spelling of an ID, verb, result, scope or free-text argument.
    """
    if word == known:
        return True

    if (
        len(known) < 3 or not known.isalpha() or not word.isalpha() or word in _PROTECTED
        or known in _PROTECTED - {"the"} or word[0] != known[0]
    ):
        return False

    if len(word) == len(known) + 1:
        return any(word[:i] + word[i + 1 :] == known for i in range(1, len(word) - 1))

    if len(word) != len(known):
        return False

    diff = [i for i, (a, b) in enumerate(zip(word, known, strict=True)) if a != b]

    if len(diff) == 1:
        return diff[0] != len(word) - 1

    return (
        len(diff) == 2 and diff[0] + 1 == diff[1]
        and word[diff[0] : diff[1] + 1][::-1] == known[diff[0] : diff[1] + 1]
    )


def _repeated_field(field: str) -> str | None:
    """A complete descriptive label followed by a second copy."""
    words = field.split()
    size = len(words) // 2

    if size < 2 or _literals(words) or _PROTECTED.intersection(words[:size]):
        return None

    if len(words) % 2 and not _echo(words[size], "the"):
        return None

    differences = [(a, b) for a, b in zip(words[-size:], words[:size], strict=True) if a != b]

    if len(differences) > 1 or not all(_echo(a, b) for a, b in differences):
        return None

    return " ".join(words[:size])


def _operation(phrase: str, owner: str, record: str) -> str | None:
    """A verb explicitly applied to the owner, without a second object or condition."""
    verb, _, tail = phrase.partition(" ")

    if (
        verb.isalpha() and verb not in _PROTECTED and verb not in _READ
        and tail.removeprefix("the ") in (owner, f"{owner} {record.casefold()}")
    ):
        return verb

    return None


def _sets_value(phrase: str, label: str, kind: str, record: str, field: str) -> bool:
    """Require a positive command. A label in a condition is insufficient evidence."""
    if not phrase.endswith(" " + label):
        return False

    verb, *subject = phrase.removesuffix(" " + label).split()

    if verb not in _CHANGE | {"place", "send"}:
        return False

    if subject and subject[-1] in {"to", "into", "in", "as", "for"}:
        subject.pop()

    if subject and subject[-1] == field:
        subject.pop()

    name = record.casefold()

    return tuple(subject) in {
        (), ("it",), ("its",), ("the",), (kind,), ("the", kind), ("this", kind),
        (name,), (kind, name), ("the", kind, name),
    }


def _selection_examples(
    steps: Iterator[Step],
) -> tuple[dict[tuple[str, str], set[str]], dict[tuple[str, str], set[str]]]:
    """Collect the records and verbs that selection examples give each (kind, label)."""
    labels: dict[tuple[str, str], set[str]] = defaultdict(set)
    verbs: dict[tuple[str, str], set[str]] = defaultdict(set)

    for step in steps:
        if len(step.results_in) != 1 or not (kind := selection_kind(step.results_in)):
            continue

        record = next(iter(step.results_in)).kwargs[kind]

        if record == "*" or "<" in record:
            continue

        for phrase in step.phrases:
            words = _normal(phrase).split()

            if (
                len(words) == 4 and words[1] == "the" and words[3] == kind
                and words[0] in {"select", "choose", "pick", "open"}
                and words[2].isalpha() and words[2] not in _PROTECTED
            ):
                labels[kind, words[2]].add(record)
                verbs[kind, words[2]].add(words[0])

    return labels, verbs


def _agreed_names(
    labels: dict[tuple[str, str], set[str]], verbs: dict[tuple[str, str], set[str]]
) -> dict[tuple[str, str], set[str]]:
    """Keep the labels that name one record and appear with two or more verbs."""
    by_record: dict[tuple[str, str], set[str]] = defaultdict(set)

    for (kind, name), records in labels.items():
        if len(records) == 1 and len(verbs[kind, name]) >= 2:
            by_record[kind, next(iter(records))].add(name)

    return by_record


def _names(steps: Iterator[Step]) -> dict[tuple[str, str], frozenset[str]]:
    """A label belongs to a fixed record only when two selection examples agree."""
    labels, verbs = _selection_examples(steps)

    by_record = _agreed_names(labels, verbs)

    return {k: frozenset(v) for k, v in by_record.items()}


def _field(text: str) -> str | None:
    for head in _READ_HEADS:
        if text.startswith(head + " "):
            return text[len(head) + 1 :].removeprefix("the ")

    return None


def _fields(step: Step, phrase: str) -> Iterator[str]:
    """Keep whole field names. Replace only references to the same selected owner."""
    field = _field(phrase)

    if not field or "<" in field:
        return

    yield field
    owner = selection_kind(step.requires)

    if not owner:
        return

    for relation in ("for", "on", "of"):
        for subject in (f"this {owner}", f"the selected {owner}", f"the current {owner}"):
            suffix = f" {relation} {subject}"

            if field.endswith(suffix):
                label = field.removesuffix(suffix)

                if not label or _literals(label.split()):
                    continue

                yield label

                yield f"{owner} {label}"

                yield f"this {owner}'s {label}"

                yield f"its {label}"

                for prep in ("for", "on", "of"):
                    yield f"{label} {prep} this {owner}"

        # A typed ID can stand alone. Preserve the exact literal from the phrase.
        left, sep, right = field.rpartition(f" {relation} {owner} ")

        if sep and len(right.split()) == 1 and any(c.isdigit() for c in right):
            yield f"{left} {relation} {right}"

    # A list is an explicit request for the collection. Never infer plural
    # scope from a singular field or use a selection as a substitute.
    if field.startswith("list of "):
        rows = field.removeprefix("list of ")

        if rows.endswith("s") and rows.isalpha():
            for prep in ("in", "for"):
                for prefix in ("", "the ", "all ", "all the "):
                    yield f"{prefix}{rows} {prep} this {owner}"


def _abbreviations(step: Step, phrase: str) -> Iterator[str]:
    """A repeated subject can precede an already complete operation on it."""
    subject = selection_kind(step.requires)

    if (
        not subject or not step.action_target or not step.action or step.results_in
        or step.user_input or "<" in phrase or _literals(phrase.split())
    ):
        return

    head, _, body = phrase.partition(" ")

    if head in _PROTECTED or not body:
        return

    body = body.removeprefix("the ")

    if body == "it" and f"{head} this {subject}" in step.phrases:
        yield f"let it {head}"

    if body.split()[0] in {"latest", "newest"} and len(body.split()) == 2:
        modifier, alias = body.split()

        # Both names must refer to the same selected subject in this action.
        if alias == subject or {f"{head} this {alias}", f"{head} this {subject}"} <= set(
            step.phrases
        ):
            yield f"{head} {subject} {modifier}"

    if subject not in body.split():
        yield f"{head} {subject} {body}"

        yield f"{head} {subject} the {body}"


def _transfer(step: Step, phrase: str) -> Iterator[str]:
    """A handover needs an explicit recipient or purpose and matching declared result."""
    subject = selection_kind(step.requires)

    if not subject or not step.action_target or not step.action or step.user_input or "<" in phrase:
        return

    # Keep the entire object of the submission and its selected parent.
    # Never reverse the arguments of a command that accepts user text.
    if (
        not step.results_in and phrase.startswith(("submit a ", "submit an "))
        and phrase.endswith(f" for this {subject}") and not _literals(phrase.split())
    ):
        payload = phrase.removeprefix("submit ").removesuffix(f" for this {subject}")

        for word in ("", " off"):
            yield f"send this {subject}{word} for {payload}"

    if not phrase.startswith("send it for "):
        return

    change = _Change.from_step("", step, frozenset())

    if not change:
        return

    purpose = phrase.removeprefix("send it for ")
    label = " ".join(change.label)

    if not purpose.isalpha() or label.split()[-1] != purpose:
        return

    for owner in ("it", f"the {change.kind}", f"this {change.kind}"):
        yield f"hand {owner} over for {purpose}"

        yield f"send {owner} off to {label}"


def _single_owner(step: Step) -> str | None:
    owners = {k for fact in step.requires for k, _ in fact.args}

    return next(iter(owners)) if len(owners) == 1 else None


def _short_fields(
    step: Step, phrase: str, qualifiers: Counter[tuple[str, str]]
) -> Iterator[tuple[str, bool]]:
    """A short question may omit a repeated qualification of the same noun.

    Still require review unless it also names the exact display to inspect.
    """
    owner = _single_owner(step)
    content = (_field(phrase) or "").split()

    if not owner or "<" in phrase or _literals(content):
        return

    panel = _normal(step.look or "").removeprefix("the user looks at ").removeprefix("the ")

    for i, word in enumerate(content):
        if qualifiers[owner, word] < 2:
            continue

        if content[i + 1 : i + 2] == [owner]:
            short = content[:i] + content[i + 1 :]
        elif i == 0 and len(content) == 2:
            short = [owner, content[1]]
        else:
            continue

        if len(short) >= 2:
            label = " ".join(short)

            yield label, True

            if panel:
                yield f"{label} {panel}", False
