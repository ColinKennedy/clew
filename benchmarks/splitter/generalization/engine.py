"""Six optional treatments around the unchanged previous benchmark."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from types import SimpleNamespace

    from benchmarks.splitter.generalization.catalog import Record
    from latency import DataService

    from clew.ranking import Library


from dataclasses import dataclass

from ..fast_path.interpret import interpret
from ..fast_path.routes import FRAMES, Goal
from . import author
from .catalog import (
    INFERABLE,
    JOB,
    NOTE,
    alternatives,
    question_index,
    record_templates,
    reference,
)
from .phrases import infer, pad_trim, unique, words

VOCAB = "words"
COMBINE = "combine"
TRIM = "padding"
ASK = "questions"
IDS = "records"
REVIEW = "suggestions"
IDEAS = (VOCAB, COMBINE, TRIM, ASK, IDS, REVIEW)
ALL = frozenset(IDEAS)
METHODS = {
    "previous": None,
    "literal": frozenset(),
    **{k: frozenset({k}) for k in IDEAS},
    **{"without_" + k: ALL - {k} for k in IDEAS},
    "lean": ALL - {COMBINE, REVIEW},
    "all": ALL,
}


@dataclass(frozen=True)
class Decision:
    """The goals and records matched for a request, or a question to ask."""
    goals: tuple[Goal, ...] = ()
    records: tuple[Record, ...] = ()
    question: str = ""


class Matcher:
    """Compile once per library. No evaluation case or score enters a decision."""

    def __init__(
        self,
        lib: Library | SimpleNamespace,
        entries: dict[str, dict[str, int]],
        features: frozenset[str] | set[str] | None,
        sources: tuple[list[tuple[str, str]], list[tuple[str, str]]] | None,
    ) -> None:
        """Prepare the phrase tables for the enabled features."""
        self.entries = entries
        self.features = features

        if features is None:  # colint: ignore[API-006] - empty is not None
            return

        if sources is None:  # colint: ignore[API-006] - narrows the type
            raise ValueError("Features were requested without the sources to build them from.")

        authored, approved = sources
        self.evidence = infer(authored, INFERABLE) if COMBINE in features else []
        self.phrases = unique(
            [
                *authored,
                *((e.step, e.result) for e in self.evidence),
                *(approved if REVIEW in features else []),
            ]
        )
        self.records = record_templates(self.phrases.items()) if IDS in features else {}
        self.questions = question_index(lib.steps.values()) if ASK in features else {}
        self.notes = {
            p.removesuffix(" <body>")
            for p, s in self.phrases.items()
            if s == NOTE and p.endswith(" <body>")
        }

    def _literal(
        self, text: str, data: DataService | SimpleNamespace, selected: Mapping[str, str]
    ) -> tuple[Goal, None, str] | tuple[Goal, Record, str] | None:
        low = words(text)
        step = self.phrases.get(low)

        if step and step != NOTE and "<" not in text:
            return plain_goal(step, low), None, ""

        if self.records and (found := reference(text, self.records.items(), data, selected)):
            step, record = found

            # The record already binds the ID. Treating the demo's ID as
            # an additional prerequisite would open that shot twice.
            return Goal(step, 3, False, False), record, ""

        if self.questions and (query := self.questions.get(low)):
            name, field = query

            return plain_goal(name, low), None, field

        if self.features is not None and REVIEW in self.features and _editable(text):
            for head in self.notes:
                if low.startswith(head + " "):
                    goals = _base("Add a review note" + text[len(head) :], self.entries)

                    if len(goals) == 1 and goals[0].name == NOTE:
                        return goals[0], None, ""

        return None

    def _known_question(self, text: str, last: Goal) -> str:
        if self.questions:
            subject = _clean(_pieces(text)[-1])
            hit = self.questions.get(words(subject))

            if hit and hit[0] == last.name:
                return hit[1]

        return ""  # colint: ignore[API-004] - "no question", as in Decision.question

    def _single(
        self, text: str, data: DataService | SimpleNamespace, selection: Mapping[str, str]
    ) -> tuple[Goal, None, str] | tuple[Goal, Record, str] | None:
        goals = _base(text, self.entries)

        if len(goals) == 1:
            return goals[0], None, self._known_question(text, goals[0])

        text = _clean(text)

        if not text:
            return None

        if exact := self._literal(text, data, selection):
            return exact

        if self.features is None or VOCAB not in self.features:
            return None

        hits = set()

        for candidate, allowed in alternatives(text):
            if candidate.lower() == text.lower():
                continue

            found = self._literal(candidate, data, selection)

            if not found:
                base = _base(candidate, self.entries)

                if len(base) == 1:
                    found = (base[0], None, "")

            if found and found[0].name in allowed:
                hits.add(found)

        return next(iter(hits)) if len(hits) == 1 else None

    def match(
        self, request: str, data: DataService | SimpleNamespace, selection: Mapping[str, str]
    ) -> Decision:
        """Match a request using the direct entries and the enabled features."""
        direct = _base(request, self.entries)

        if self.features is None:
            return Decision(direct)

        if direct:
            return Decision(direct, question=self._known_question(request, direct[-1]))

        if len(request) > 1000 or any(c in request for c in "<>"):
            return Decision()

        current = dict(selection)
        records = []
        goals: list[Goal] = []
        question = ""

        if TRIM in self.features and not _editable(request):
            request = pad_trim(request)

        parts = _pieces(request)

        if not parts or len(parts) > 6:
            return Decision()

        for part in parts:
            if TRIM in self.features and not _editable(part):
                part = pad_trim(part)

            got = self._single(part, data, current)

            if not got:
                return Decision()

            goal, record, field = got

            if question or (goals and goal.name == NOTE and any(g.name == NOTE for g in goals)):
                return Decision()

            if record:
                records.append(record)

                if record.kind == "project":
                    current = dict(project=record.project)
                elif record.kind == "shot":
                    current = dict(project=record.project, shot=record.shot)
                else:
                    current["task"] = record.key

            if (
                goals
                and goal.name in ("send-task-for-review", "start-task")
                and (
                    {"it", "its"}.intersection(words(part).split())
                    and goals[-1].name not in ("pick-task", "choose-animation-task")
                )
            ):
                return Decision()

            if goal.name == JOB and any(g.name == JOB for g in goals):
                return Decision()

            goals.append(goal)
            question = field

        return Decision(tuple(goals), tuple(records), question)


def plain_goal(step: str, phrase: str) -> Goal:
    """Build a goal for a step named by a plain phrase."""
    return Goal(
        step,
        3,
        any(w in phrase.split() for w in ("latest", "newest")) or "most recent" in phrase,
        "sh0040" in phrase,
        answer="range" if step == FRAMES else "",
    )


def _base(text: str, entries: dict[str, dict[str, int]]) -> tuple[Goal, ...]:
    clauses, _ = interpret(text, entries)

    return tuple(max(c, key=lambda g: g.strength) for c in clauses)


def _clean(text: str) -> str:
    text = text.strip().rstrip(".?!")

    for pre in (
        "please ",
        "could you ",
        "can you ",
        "would you ",
        "will you ",
        "let's ",
        "i'd like to ",
        "i want to ",
        "i need to ",
    ):
        if text.casefold().startswith(pre):
            text = text[len(pre) :].strip()

            break

    if text.casefold().endswith(" please"):
        text = text[:-7].rstrip(" ,")

    return text


def _pieces(text: str) -> list[str]:
    # Leave quotes and double imperatives to the reference matcher if it can
    # understand them. Never split a note body to rescue a partial instruction.
    if any(c in text for c in '"“”\u2018\u2019') or " '" in text:
        return [text]

    for separator in (
        ", and then ",
        " and then ",
        ", then ",
        " then ",
        ", and ",
        " and ",
        "; ",
        ". ",
        ", ",
    ):
        text = text.replace(separator, "\n")

    return text.splitlines()


def _editable(text: str) -> bool:
    # Treat an unquoted note topic as opaque. A conversational ending may be
    # part of the requested note itself.
    return bool({"note", "comment", "feedback"}.intersection(text.casefold().split()))


def sources() -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Return the authored and approved phrase sources."""
    authored = author.source()

    return authored, author.approved(authored)
