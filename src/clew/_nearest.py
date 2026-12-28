"""Match a Korean request to the most similar example line.

``clew._korean`` explains every word of a request with example lines. This covers a request that no
line explains fully, such as one with a different verb ending or an extra word. It is off until
``RankingConfig.refused_requests`` lists what the app cannot do.

Two texts are compared by the groups of one to three letters they share, which needs no model. If
``RankingConfig.example_model`` names an embedding model and its files are on this computer, the
model compares their meaning too. A request then runs without asking only if both find the same
steps. If the files are missing, letters decide alone.

Neither can reliably tell "mute it" from "don't mute it", so three checks come first:

- a name or ID in the command must fit the example's slots,
- a word such as "not", "all", "if", "undo" or "tomorrow" must also be in the example,
- "show me ..." cannot match a step that changes something, and "change ..." cannot match a step
  that only shows it.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property

import numpy as np
from numpy.typing import NDArray

from clew import _korean
from clew._phrase_text import literals, normal, read_only
from clew.config import RankingConfig
from clew.index import ExampleVectors
from clew.model import Scenario, Step
from clew.phrases import PhraseMatch, selection_kind, selection_only
from clew.ranking import StepKey
from clew.telemetry import annotate, traced

__all__ = ["Nearest", "prepare"]

_SLOT = re.compile(r"<([^<>\s]+)>")
_LATIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_MAX_COMMANDS = 6
_NAME, _TEXT = "#", "@"
"""Stand for a record name and for the user's own words, so that only the wording is compared."""

_Letters = Mapping[str, float]

"""The nearest line, its score, and how far that is above the nearest refused request."""


@dataclass(frozen=True)
class _Line:
    ref: str
    phrase: str
    letters: _Letters | None
    """None for an English line. Only a model can compare it with a Korean request."""
    sample: str
    """The phrase with a sample value in each slot, because a model reads a real name better."""
    names: tuple[str, ...]
    """Records the author wrote out. A request must name the same ones."""
    slots: tuple[str, ...]
    free: str | None
    """The slot that takes the user's own words."""
    owner: str | None
    """The kind of record the step needs selected, if the line has no slot for it."""
    shapes: Mapping[str, frozenset[str]]
    changes: bool
    shows: bool
    scope: frozenset[str]


@dataclass(frozen=True)
class _Fit:
    """A line whose names, scope and kind of action fit the command."""

    row: int
    """The position of the line in the library."""
    line: _Line
    values: Mapping[str, str]
    plain: bool
    """The name only says what to select first, so the wording is compared without it."""


# Stays here because it needs _Fit at import.
_Nearest = tuple[_Fit, float, float]  # colint: ignore[STY-004]


@dataclass(frozen=True)
class _Command:
    text: str
    names: tuple[str, ...]
    fits: tuple[_Fit, ...]
    quoted: bool
    """False when free text would be taken from a command without quotes."""


@dataclass(frozen=True)
class _Reading:
    """The nearest line for one command."""

    match: PhraseMatch
    score: float
    lead: float
    exact_text: bool


@dataclass(frozen=True)
class _Cutoffs:
    run: float
    run_lead: float
    ask: float
    ask_lead: float


@dataclass(frozen=True)
class _Decision:
    matches: tuple[PhraseMatch, ...]
    sure: bool

    def agrees(self, other: _Decision) -> bool:
        """Both found the same steps with the same values."""
        return [(m.ref, m.values) for m in self.matches] == [
            (m.ref, m.values) for m in other.matches
        ]


class Nearest:
    """The example lines of a library, compared with Korean requests."""

    def __init__(
        self, steps: Mapping[StepKey, Step], scenarios: Mapping[str, Scenario],
        free: Collection[str], config: RankingConfig, vectors: ExampleVectors | None = None,
    ) -> None:
        """``free`` names the slots that take the user's own words. ``vectors`` adds a model."""
        self._config = config
        self._vectors = vectors
        self._lines = [
            _line(f"{key}/{name}", step, phrase, scenarios[key].examples, free, korean=korean)
            for (key, name), step in steps.items()
            for korean, phrase in (
                *((False, phrase) for phrase in step.phrases),
                *((True, phrase) for language, phrase in step.examples if language == "ko"),
            )
        ]
        self._known = {
            word.casefold() for line in self._lines
            for word in _LATIN.findall(_SLOT.sub("", line.phrase))
        }.difference(*(line.names for line in self._lines))
        self._refused = [
            _letters(text)
            for request in config.refused_requests for part in _korean.commands(request)
            for text in self._wordings(part, self._names(part))
        ]

    @cached_property
    def _line_vectors(self) -> tuple[NDArray[np.float32], NDArray[np.float32]] | None:
        """The model's numbers for every line and refused request, or None without the model."""
        if self._vectors is None:
            return None

        lines = self._vectors.lines([line.sample for line in self._lines])
        refused = self._vectors.lines(self._config.refused_requests)

        return None if lines is None or refused is None else (lines, refused)

    def prepare(self, requests: Iterable[str] = ()) -> bool:
        """Read every line, and any known requests, with the model now. False without it."""
        texts = [
            text for request in requests if _korean.is_korean(request)
            for part in _korean.commands(request)
            for text in (part, *(_korean.without(part, name) for name in self._names(part)))
        ]

        return (
            self._vectors is not None and self._line_vectors is not None
            and self._vectors.lines(texts) is not None
        )

    @traced("clew.phrases.nearest")
    def match(self, request: str) -> tuple[PhraseMatch, ...] | None:
        """One line per command, or None. An unsure reading is marked for the user to approve."""
        commands = self._commands(request)

        if not commands:
            return None

        config = self._config
        annotate(clew_commands=len(commands))

        if not all(command.fits for command in commands):
            annotate(clew_decision="refused")

            return None

        letters = self._decide(commands, self._by_letters, _Cutoffs(
            config.near_run, config.near_run_lead, config.near_ask, config.near_ask_lead,
        ), "")
        found, sure = letters, letters is not None and letters.sure

        if self._vectors is not None:
            read = self._by_meaning(commands)
            annotate(clew_model=self._vectors.embedder.model_name if read else "unavailable")

            if read:
                meaning = self._decide(commands, read, _Cutoffs(
                    config.example_model_run, config.example_model_run_lead,
                    config.example_model_ask, config.example_model_ask_lead,
                ), "meaning_")
                found = meaning or letters
                sure = (
                    letters is not None and meaning is not None and meaning.agrees(letters)
                    and (letters.sure or meaning.sure)
                )

        annotate(clew_decision="refused" if found is None else "run" if sure else "ask")

        if found is None:
            return None

        return found.matches if sure else tuple(
            replace(match, approximate=True) for match in found.matches
        )

    def _decide(
        self, commands: Sequence[_Command], nearest: Callable[[_Command], _Nearest | None],
        cutoffs: _Cutoffs, name: str,
    ) -> _Decision | None:
        """The nearest lines, or None when any command is too far from one."""
        readings = self._read(commands, nearest)

        if readings is None:
            return None

        score, lead = min(r.score for r in readings), min(r.lead for r in readings)
        annotate(**{f"clew_{name}score": round(score, 3), f"clew_{name}lead": round(lead, 3)})

        if score < cutoffs.ask or lead < cutoffs.ask_lead:
            return None

        return _Decision(
            tuple(r.match for r in readings),
            score >= cutoffs.run and lead >= cutoffs.run_lead
            and all(r.exact_text for r in readings),
        )

    @staticmethod
    def _read(
        commands: Sequence[_Command], nearest: Callable[[_Command], _Nearest | None]
    ) -> list[_Reading] | None:
        readings = []

        for command in commands:
            found = nearest(command)

            if found is None:
                return None

            fit, score, lead = found
            readings.append(_Reading(
                PhraseMatch(fit.line.ref, command.text, fit.line.phrase, fit.values),
                score, lead, fit.line.free is None or command.quoted,
            ))

        return readings

    def _by_letters(self, command: _Command) -> _Nearest | None:
        """The line that shares the most letters."""
        named, plain = (_letters(text) for text in self._wordings(command.text, command.names))
        scored = [
            (_similarity(plain if fit.plain else named, fit.line.letters), fit)
            for fit in command.fits if fit.line.letters is not None
        ]

        if not scored:
            return None

        score, fit = max(scored, key=lambda item: item[0])
        letters = plain if fit.plain else named

        return fit, score, score - max(_similarity(letters, other) for other in self._refused)

    def _by_meaning(
        self, commands: Sequence[_Command]
    ) -> Callable[[_Command], _Nearest] | None:
        """Find the line with the nearest meaning, or None if the model is not available."""
        texts = {
            command.text: _korean.without(command.text, command.names[0])
            if len(command.names) == 1 else command.text for command in commands
        }

        if self._vectors is None or self._line_vectors is None:
            return None

        lines, refused = self._line_vectors
        found = self._vectors.requests([*texts, *texts.values()])

        if found is None:
            return None

        vectors = dict(zip(texts, zip(found[:len(texts)], found[len(texts):], strict=True),
                           strict=True))

        def nearest(command: _Command) -> _Nearest:
            scored = [
                (float(lines[fit.row] @ vectors[command.text][fit.plain]), fit)
                for fit in command.fits
            ]
            score, fit = max(scored, key=lambda item: item[0])

            return fit, score, score - float(max(refused @ vectors[command.text][fit.plain]))

        return nearest

    def _commands(self, request: str) -> list[_Command] | None:
        parts = _korean.commands(request)

        if len(parts) > _MAX_COMMANDS or not self._refused:
            return None

        return [self._command(part) for part in parts]

    def _names(self, command: str) -> tuple[str, ...]:
        """IDs, and any English word that no example uses. Such a word may be a name."""
        words = [w.rstrip(".-") for w in _LATIN.findall(command)]
        ids = set(literals(words))

        return tuple(w for w in words if w.casefold() in ids or w.casefold() not in self._known)

    def _wordings(self, command: str, names: Sequence[str]) -> tuple[str, str]:
        """The command with its name replaced, and with a single name left out."""
        words = _korean.topic(command)

        if words is not None:
            command = command.replace(words[0], _TEXT)

        plain = _korean.without(command, names[0]) if len(names) == 1 else command

        return _replace_names(command, names), _replace_names(plain, names)

    def _command(self, text: str) -> _Command:
        """Keep only the lines that the fixed rules allow for this command."""
        words = _korean.topic(text)
        quoted = words is not None and words[1]
        names = self._names(text.replace(words[0], "") if words else text)
        scope, looks = _korean.scope(text), _korean.only_looks(text)
        changes = _korean.changes(text)
        fits = []

        for row, line in enumerate(self._lines):
            if (line.free is not None and words is None) or (quoted and line.free is None):
                continue

            if scope - line.scope or (looks and line.changes) or (changes and line.shows):
                continue

            values = _capture(line, names)
            owner = _capture_owner(line, names) if values is None else None

            if values is None and owner is None:
                continue

            free = {line.free: words[0]} if line.free and words else {}
            fits.append(_Fit(row, line, {**(values or owner or {}), **free}, values is None))

        return _Command(text, names, tuple(fits), quoted)


def _letters(text: str) -> _Letters:
    """Weights of the one, two and three letter groups in a text. Spacing does not count."""
    joined = _korean.wording(text).replace(" ", "")
    groups = Counter(
        joined[i : i + size] for size in (1, 2, 3) for i in range(len(joined) - size + 1)
    )
    length = math.sqrt(sum(groups.values()))

    return {group: math.sqrt(count) / length for group, count in groups.items()}


def _similarity(one: _Letters, other: _Letters) -> float:
    """From 0 for no shared letters to 1 for the same wording."""
    return sum(weight * other[group] for group, weight in one.items() if group in other)


def _shape(name: str) -> str:
    """``sh0040`` and ``sh12`` look alike. ``ORBIT_sh0040_anim`` does not."""
    return re.sub(r"[a-z]+", "a", re.sub(r"[0-9]+", "0", name.casefold()))


def _replace_names(text: str, names: Iterable[str]) -> str:
    for name in sorted(names, key=len, reverse=True):
        text = re.sub(re.escape(name), _NAME, text, flags=re.IGNORECASE)

    return text


def _line(
    ref: str, step: Step, original: str, rows: Sequence[Mapping[str, str]],
    free: Collection[str], *, korean: bool,
) -> _Line:
    phrase = original if korean else normal(original)
    kind = selection_kind(step.requires)
    slots = tuple(_SLOT.findall(phrase))
    names = literals(_LATIN.findall(_SLOT.sub("", original)))
    text = _SLOT.sub(lambda slot: _TEXT if slot[1] in free else _NAME, phrase)
    sample = rows[0] if rows else {}

    return _Line(
        ref, phrase, _letters(_replace_names(text, names)) if korean else None,
        _SLOT.sub(lambda slot: sample.get(slot[1], slot[1]), phrase), names,
        tuple(s for s in slots if s not in free), next((s for s in slots if s in free), None),
        kind if kind and kind not in slots else None,
        {
            slot: frozenset(_shape(row[slot]) for row in rows if slot in row)
            for slot in {*slots, *([kind] if kind else [])}
        },
        not selection_only(step), read_only(step), _korean.scope(phrase),
    )


def prepare(
    library: Mapping[str, Scenario], config: RankingConfig, vectors: ExampleVectors,
    requests: Iterable[str] = (),
) -> bool:
    """Read a library's lines and refused requests with the model now. False without the model."""
    steps = {(key, step.id): step for key, scenario in library.items() for step in scenario.steps}

    return Nearest(steps, library, (), config, vectors).prepare(requests)


def _capture(line: _Line, names: Sequence[str]) -> dict[str, str] | None:
    """Give each name in the request to a slot, or None if any is left over or missing."""
    left = list(names)

    for name in line.names:
        same = next((n for n in left if n.casefold() == name), None)

        if same is None:
            return None

        left.remove(same)

    if len(left) != len(line.slots):
        return None

    values = {}

    for slot in line.slots:
        shapes = line.shapes[slot]
        value = next((n for n in left if not shapes or _shape(n) in shapes), None)

        if value is None:
            return None

        values[slot] = value
        left.remove(value)

    return values


def _capture_owner(line: _Line, names: Sequence[str]) -> dict[str, str] | None:
    """ "Mute channel C8" can use the example "mute the channel". The host selects C8 first."""
    if len(names) != 1 or line.names or line.slots or not line.owner:
        return None

    shapes = line.shapes[line.owner]

    return {line.owner: names[0]} if not shapes or _shape(names[0]) in shapes else None
