"""Try to finish an unmatched sequence without executing or discarding a clause."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from clew._commands import CommandIndex
    from clew.model import ObservedState
    from clew.phrases import PhraseIndex, PhraseMatch, PhraseResolution
    from clew.planning import Plan, Planner


from copy import copy
from dataclasses import replace
from itertools import pairwise

from clew._phrase_text import PROTECTED as _PROTECTED
from clew._phrase_text import READ as _READ
from clew._phrase_text import instructions as _instructions
from clew._phrase_text import literals as _literals
from clew._phrase_text import normal as _normal
from clew._phrase_text import read_only as _read_only
from clew._phrase_text import tokens as _tokens
from clew.phrases import selection_kind, split_clauses


def _context(
    index: PhraseIndex, previous: PhraseMatch | None, tokens: list[str]
) -> tuple[PhraseMatch, ...]:
    """A contextual paraphrase can only supply a review proposal."""
    text = " ".join(tokens)

    if previous and text.casefold().startswith("get its ") and not _literals(tokens):
        # Require the ordinary reference check to prove that this step selects
        # a child of the preceding record. Keep the full remainder verbatim.
        options = index._reference(previous, ["open", *tokens[1:]])

        if (
            len(options) == 1
            and selection_kind(index._steps[options[0].ref].results_in) == tokens[-1].casefold()
        ):
            return (replace(options[0], text=text, approximate=True),)

    # An explicit read can restate a question the step already knows.
    # Keep its subject, scope, and wording anchored in that one step.
    if not tokens or tokens[0].casefold() not in _READ or len(tokens) < 6:
        return ()

    nearby = index._nearby(text, tokens, 2, frozenset())

    if len(nearby) != 1:
        return ()

    candidate = nearby[0]
    step = index._steps[candidate.ref]
    words = [w.casefold() for w in tokens[1:]]
    authored = candidate.phrase.split()

    # A direct question can lose its auxiliary in indirect speech. Preserve
    # word order, allowing at most one different word from the same step.
    if authored[1:2] == ["did"]:
        del authored[1]

    if (
        not _read_only(step)
        or step.results_in
        or len(words) != len(authored)
        or words[:2] != authored[:2]
        or words[-3:] != authored[-3:]
        or sum(a != b for a, b in zip(words, authored, strict=True)) > 1
        or [w for w in words if w in _PROTECTED] != [w for w in authored if w in _PROTECTED]
    ):
        return ()

    known = set(_normal(" ".join(step.phrases)).split())

    return nearby if known.issuperset(words) else ()


def _same_view(index: PhraseIndex | CommandIndex, first: PhraseMatch, second: PhraseMatch) -> bool:
    """Only an explicit look at the same surface can precede a closer look."""
    overview, detail = index._steps[first.ref], index._steps[second.ref]
    words = _normal(first.text)

    return (
        not first.approximate
        and not first.values
        and not first.choice
        and _read_only(overview)
        and _read_only(detail)
        and not overview.results_in
        and not detail.results_in
        and overview.explanation_target is not None
        and overview.explanation_target == detail.explanation_target
        and overview.requires == detail.requires
        and words.startswith(("look at ", "peek at "))
        and words in _instructions(overview)
    )


def _validate(
    planner: Planner,
    matches: list[PhraseMatch],
    clauses: tuple[str, ...],
    request: str,
    state: ObservedState,
    trace: bool,
) -> Plan:
    # A host can label an overview with a readable field even when the
    # user only asked to look at its panel. Keep that metadata on the step.
    index = planner._phrases

    if index is None:
        raise RuntimeError("The planner has no phrase index.")

    overviews = {
        id(first) for first, second in pairwise(matches) if _same_view(index, first, second)
    }
    resolver = planner.resolve_phrase

    if not overviews or resolver is None:
        return planner._local(matches, state, request, trace, clauses)

    fields: dict[str, str] = {}

    def resolve(match: PhraseMatch, current: ObservedState) -> PhraseResolution | None:
        checked = resolver(match, current)

        if checked and id(match) in overviews and checked.answer and not checked.before:
            fields[match.ref] = checked.answer

            return replace(checked, answer=None)

        return checked

    local = copy(planner)
    local.resolve_phrase = resolve
    proposal = local._local(matches, state, request, trace, clauses)

    if proposal.gaps or not fields:
        return proposal

    steps = tuple(
        replace(step, answer=fields[step.ref]) if step.ref in fields else step
        for step in proposal.steps
    )

    return replace(proposal, steps=steps, requires_review=True)


def match_sequence(
    planner: Planner,
    request: str,
    state: ObservedState,
    *,
    trace: bool = False,
    recognize: Callable[[Planner, str, ObservedState], tuple[PhraseMatch, ...]] | None = None,
) -> Plan | None:
    """Preserve firm matches and try only the missing parts. A tie stops the whole plan."""
    index = planner._phrases
    clauses = split_clauses(request)

    if index is None or len(clauses) < 2:
        return None

    matches: list[PhraseMatch] = []

    for clause in clauses:
        tokens = _tokens(clause)

        # A reference to a delegated selection must not also name another
        # record, even when a literal ID occurs in an authored example.
        if matches and matches[0].choice and _literals(tokens):
            return None

        previous = matches[-1] if matches else None
        options = index._one(tokens)

        if not options and previous:
            options = index._reference(previous, tokens)

        if not options:
            options = index._second(tokens, lambda text: planner._rank_steps(text, state))

        if not options:
            options = _context(index, previous, tokens)

        if not options and recognize:
            options = recognize(planner, clause, state)

        if len(options) != 1:
            return None

        matches.append(options[0])

    plan = _validate(planner, matches, clauses, request, state, trace)

    return None if plan.gaps else plan
