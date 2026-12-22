"""Experiment with withholding unpromising AI splits. No change to shipped matching."""

from copy import copy
from dataclasses import replace
from functools import cached_property

from clew import Planner
from clew.index import tokenize
from clew.phrases import (
    _ENDINGS,
    _PREFIXES,
    _PROTECTED,
    PhraseIndex,
    _literals,
    _only_added_words,
    _tokens,
    _trigrams,
    _trim,
    split_clauses,
)


def terms(words):
    return set(tokenize(" ".join(w for w in words if w.casefold() not in _PROTECTED)))


def trim(tokens):
    return _trim(_trim(tokens, _PREFIXES, start=True), _ENDINGS, start=False)


class SplitCheck:
    """Observe whether classic would ask a splitter. Never turn a refusal into a retry."""

    called = False

    def itemize(self, request):
        self.called = True
        return []


class SelectivePlanner(Planner):
    """Test only classic requests in a library with authored phrases.

    A negative decision can only withhold a call. It never turns a guess
    into a plan or changes the request seen by classic.
    """

    @cached_property
    def _phrase_index(self):
        # Keep the recorded experiment on its original literal and phrase search.
        return PhraseIndex(self.lib.steps, self.text_slots)

    @cached_property
    def vocabulary(self):
        return {
            "/".join(key): terms(" ".join((*s.phrases, s.action or "", s.look or "")).split())
            for key, s in self.lib.steps.items()
        }

    def evidence(self, request, state):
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
        for ref, phrase, other in self._phrases._examples.get(_literals(tokens), ()):
            # An extra condition or negation must not disappear in the split.
            example = phrase.split()
            if ref in ranked and len(words) > len(example) and _only_added_words(words, example):
                return False
            if len(grams & other) ** 2 >= 0.4 ** 2 * len(grams) * len(other):
                similar = True
        return similar

    def allows(self, request, plan):
        return True

    def fallback(self, request, state, **kwargs):
        return super().plan_request(request, state, **kwargs)

    def plan_request(self, request, state, **kwargs):
        if (
            self.itemizer is None or self._phrases is None or kwargs.get("ui_preferences")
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
    def signatures(self):
        return {
            "/".join(key): {
                (phrase.split()[0].casefold(), tuple(sorted(tokenize(phrase))))
                for phrase in step.phrases if phrase.split() and "<" not in phrase
            }
            for key, step in self.lib.steps.items()
        }

    def evidence(self, request, state):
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

    def allows(self, request, plan):
        if not any(s.step and s.step.action for s in plan.steps):
            return True
        tokens = _tokens(request.strip().rstrip(".?!"))
        matches = self._phrases._nearby(request, tokens, len(self.lib.steps), frozenset())
        return not matches or any(
            self._phrases._steps[m.ref].action or not self._phrases._steps[m.ref].look
            for m in matches
        )


class LocalSplitPlanner(CautiousPlanner):
    """Use classic ranking and tie-breaking on locally split text."""

    def allows(self, request, plan):
        return not plan.gaps and super().allows(request, plan)

    def fallback(self, request, state, **kwargs):
        tokens = _tokens(request.strip().rstrip(".?!"))
        clauses = split_clauses(" ".join(trim(tokens)))
        if not clauses:
            return None
        result = self.plan(clauses, state, request=request, **kwargs)
        return replace(result, request=request)


class TieDetector:
    """Record whether ordinary ranking would have needed a judge."""

    tied = False

    def judge(self, intent, candidates):
        self.tied = True
        return []


class HybridPlanner(LocalSplitPlanner):
    """Use classic's entire fallback on any tie in the local plan."""

    def fallback(self, request, state, **kwargs):
        probe = copy(self)
        detector = TieDetector()
        probe.judge = detector
        result = LocalSplitPlanner.fallback(probe, request, state, **kwargs)
        if detector.tied:
            return Planner.plan_request(self, request, state, **kwargs)
        return result


class DelegatedPlanner(HybridPlanner):
    """Test a separate, review-only fallback after an explicit delegated choice."""

    def plan_request(self, request, state, **kwargs):
        result = super().plan_request(request, state, **kwargs)
        if (
            not result.gaps or not self._phrases or not self.batch_judge
            or kwargs.get("matching", "classic") != "classic" or kwargs.get("ui_preferences")
        ):
            return result
        clauses = split_clauses(request)
        if len(clauses) < 2:
            return result
        groups = self._phrase_options(clauses, state, ())
        if not groups or not any(m.choice and not m.approximate for m in groups[0]):
            return result
        options = dict(kwargs, matching="batched")
        reviewed = Planner.plan_request(self, request, state, **options)
        return reviewed if reviewed.requires_review and not reviewed.gaps else result
