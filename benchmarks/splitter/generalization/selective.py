"""Experiment with withholding unpromising AI splits. No change to shipped matching."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict, Unpack

if TYPE_CHECKING:
    from collections.abc import Sequence

    from clew.config import Matching
    from clew.model import ObservedState, Step
    from clew.planning import Plan


from copy import copy
from dataclasses import replace
from functools import cached_property

from clew import Planner
from clew._phrase_text import ENDINGS as _ENDINGS
from clew._phrase_text import PREFIXES as _PREFIXES
from clew._phrase_text import PROTECTED as _PROTECTED
from clew._phrase_text import literals as _literals
from clew._phrase_text import tokens as _tokens
from clew._phrase_text import trim as _trim
from clew.index import tokenize
from clew.phrases import PhraseIndex, _only_added_words, _trigrams, split_clauses


class PlanningOptions(TypedDict, total=False):
    """The keyword options of `plan_request`."""
    trace: bool
    ui_preferences: Sequence[str] | None
    matching: Matching


class SplitCheck:
    """Observe whether classic would ask a splitter. Never turn a refusal into a retry."""

    called = False

    def itemize(self, request: str) -> list[str]:
        """Record that a split was asked for and return no intents."""
        self.called = True

        return []


class SelectivePlanner(Planner):
    """Test only classic requests in a library with authored phrases.

    A negative decision can only withhold a call. It never turns a guess
    into a plan or changes the request seen by classic.
    """

    @cached_property
    def _phrase_index(self) -> PhraseIndex:
        # Keep the recorded experiment on its original literal and phrase search.
        return PhraseIndex(self.lib.steps, self.text_slots)

    @cached_property
    def vocabulary(self) -> dict[str, set[str]]:
        """Search terms of each step's phrases, action and look text."""
        return {
            "/".join(key): terms(" ".join((*s.phrases, s.action or "", s.look or "")).split())
            for key, s in self.lib.steps.items()
        }

    def evidence(self, request: str, state: ObservedState) -> bool:
        """Tell whether the request shares enough words with a step to justify a split."""
        ranked = self._rank_steps(request, state)

        if not ranked:
            return False

        tokens = _tokens(request.strip().rstrip(".?!").rstrip())

        if not tokens:
            return False

        words = " ".join(trim(tokens)).casefold().split()
        positions = [terms([word]) for word in words]
        query = terms(request.split())

        for ref in ranked:
            vocab = self.vocabulary[ref]

            if len(vocab & query) < 2:
                continue

            hits = [i for i, group in enumerate(positions) if group & vocab]

            # Two adjacent words following an unknown command can just name
            # the object, as in "delete the review note".
            if len(hits) >= 2 and (len(hits) > 2 or hits[0] == 0 or hits[-1] - hits[0] > 1):
                break
        else:
            return False

        grams = _trigrams(request)
        similar = False

        if self._phrases is None:
            raise RuntimeError("The planner has no phrase index.")

        for ref, phrase, other in self._phrases._examples.get(_literals(tokens), ()):
            # An extra condition or negation must not disappear in the split.
            example = phrase.split()

            if ref in ranked and len(words) > len(example) and _only_added_words(words, example):
                return False

            if len(grams & other) ** 2 >= 0.4**2 * len(grams) * len(other):
                similar = True

        return similar

    def allows(self, request: str, plan: Plan) -> bool:
        """Allow every plan."""
        return True

    def fallback(
        self, request: str, state: ObservedState, **kwargs: Unpack[PlanningOptions]
    ) -> Plan | None:
        """Plan the request with the normal planner."""
        return super().plan_request(request, state, **kwargs)

    def plan_request(
        self, request: str, state: ObservedState, **kwargs: Unpack[PlanningOptions]
    ) -> Plan:
        """Plan a classic request locally before allowing an AI split."""
        if (
            self.itemizer is None
            or self._phrases is None
            or kwargs.get("ui_preferences")
            or kwargs.get("matching", "classic") != "classic"
        ):
            return super().plan_request(request, state, **kwargs)

        # A shallow copy shares the read-only index. Never toggle the original
        # planner's plugins while another session may be using them.
        local = copy(self)
        check = SplitCheck()
        local.itemizer = check
        proposal = Planner.plan_request(local, request, state, **kwargs)

        if not check.called:
            return proposal

        if self.evidence(request, state):
            result = self.fallback(request, state, **kwargs)

            if result and self.allows(request, result):
                return result

        return self._local((), state, request, kwargs.get("trace", False))


class ReorderedPlanner(SelectivePlanner):
    """Also give classic requests with the same leading word and same search terms."""

    @cached_property
    def signatures(self) -> dict[str, set[tuple[str, tuple[str, ...]]]]:
        """Leading word and search terms of each step's phrases."""
        return {
            "/".join(key): {
                (phrase.split()[0].casefold(), tuple(sorted(tokenize(phrase))))
                for phrase in step.phrases
                if phrase.split() and "<" not in phrase
            }
            for key, step in self.lib.steps.items()
        }

    def evidence(self, request: str, state: ObservedState) -> bool:
        """Also accept a request matching a phrase's leading word and terms."""
        if super().evidence(request, state):
            return True

        tokens = _tokens(request.strip().rstrip(".?!"))

        if not tokens:
            return False

        signature = (tokens[0].casefold(), tuple(sorted(tokenize(request))))

        return any(
            signature in self.signatures[ref] and len(terms(tokens) & self.vocabulary[ref]) >= 2
            for ref in self._rank_steps(request, state)
        )


class CautiousPlanner(ReorderedPlanner):
    """Veto an AI action when the nearby authored phrases only describe looking."""

    def allows(self, request: str, plan: Plan) -> bool:
        """Veto an action plan when the nearby phrases only describe looking."""
        if not any(s.step and s.step.action for s in plan.steps):
            return True

        tokens = _tokens(request.strip().rstrip(".?!"))

        if self._phrases is None:
            raise RuntimeError("The planner has no phrase index.")

        matches = self._phrases._nearby(request, tokens, len(self.lib.steps), frozenset())

        return not matches or any(
            self._phrases._steps[m.ref].action or not self._phrases._steps[m.ref].look
            for m in matches
        )


class LocalSplitPlanner(CautiousPlanner):
    """Use classic ranking and tie-breaking on locally split text."""

    def allows(self, request: str, plan: Plan) -> bool:
        """Also require a plan without gaps."""
        return not plan.gaps and super().allows(request, plan)

    def fallback(
        self, request: str, state: ObservedState, **kwargs: Unpack[PlanningOptions]
    ) -> Plan | None:
        """Plan the locally split clauses, or return None if it cannot be split."""
        tokens = _tokens(request.strip().rstrip(".?!"))
        clauses = split_clauses(" ".join(trim(tokens)))

        if not clauses:
            return None

        result = self.plan(clauses, state, request=request, **kwargs)

        return replace(result, request=request)


class TieDetector:
    """Record whether ordinary ranking would have needed a judge."""

    tied = False

    def judge(self, intent: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
        """Record the tie and choose nothing."""
        self.tied = True

        return []


class HybridPlanner(LocalSplitPlanner):
    """Use classic's entire fallback on any tie in the local plan."""

    def fallback(
        self, request: str, state: ObservedState, **kwargs: Unpack[PlanningOptions]
    ) -> Plan | None:
        """Use the local result unless it met a tie."""
        probe = copy(self)
        detector = TieDetector()
        probe.judge = detector
        result = LocalSplitPlanner.fallback(probe, request, state, **kwargs)

        if detector.tied:
            return Planner.plan_request(self, request, state, **kwargs)

        return result


class DelegatedPlanner(HybridPlanner):
    """Test a separate, review-only fallback after an explicit delegated choice."""

    def plan_request(
        self, request: str, state: ObservedState, **kwargs: Unpack[PlanningOptions]
    ) -> Plan:
        """Offer a reviewed delegated plan when the local result has gaps."""
        result = super().plan_request(request, state, **kwargs)

        if (
            not result.gaps
            or not self._phrases
            or not self.batch_judge
            or kwargs.get("matching", "classic") != "classic"
            or kwargs.get("ui_preferences")
        ):
            return result

        clauses = split_clauses(request)

        if len(clauses) < 2:
            return result

        groups = self._phrase_options(clauses, state, ())

        if not groups or not any(m.choice and not m.approximate for m in groups[0]):
            return result

        options: PlanningOptions = {**kwargs, "matching": "batched"}
        reviewed = Planner.plan_request(self, request, state, **options)

        return reviewed if reviewed.requires_review and not reviewed.gaps else result


def terms(words: list[str]) -> set[str]:
    """Tokenize the words that are not protected."""
    return set(tokenize(" ".join(w for w in words if w.casefold() not in _PROTECTED)))


def trim(tokens: list[str]) -> list[str]:
    """Trim the leading prefixes and trailing endings from the tokens."""
    return _trim(_trim(tokens, _PREFIXES, start=True), _ENDINGS, start=False)
