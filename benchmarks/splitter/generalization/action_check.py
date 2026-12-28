"""Check a ranked fallback against the actions the user actually requested."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from benchmarks.splitter.generalization.selective import HybridPlanner

    from clew.model import ObservedState, Step
    from clew.planning import Plan, PlannedStep, Planner


from clew import PhraseMatch
from clew._phrase_text import OPEN as _OPEN
from clew._phrase_text import PROTECTED as _PROTECTED
from clew._phrase_text import READ as _READ
from clew._phrase_text import literals as _literals
from clew._phrase_text import normal as _normal
from clew._phrase_text import read_only as _read_only
from clew._phrase_text import tokens as _tokens
from clew.index import tokenize
from clew.phrases import _PARTICLES, split_clauses

from .selective import trim

_SCOPE = set(tokenize(" ".join(_PROTECTED)))


def _vocabulary(step: Step) -> set[str]:
    return set(tokenize(" ".join((*step.phrases, step.action or "", step.look or ""))))


def _head(text: str) -> set[str]:
    return set(tokenize(text.split()[0]))


def _typo(word: str, other: str) -> bool:
    """An extra letter, substitution or transposition in a descriptive word."""
    if len(word) != len(other):
        return any(word[:i] + word[i + 1 :] == other for i in range(len(word)))

    diff = [i for i, (a, b) in enumerate(zip(word, other, strict=True)) if a != b]

    return len(diff) == 1 or (
        len(diff) == 2
        and diff[1] == diff[0] + 1
        and word[diff[0] : diff[1] + 1][::-1] == other[diff[0] : diff[1] + 1]
    )


def _minor_typo(clause: str, extra: set[str], step: Step) -> bool:
    if len(extra) != 1:
        return False

    raw = [w for w in clause.casefold().split() if extra.intersection(tokenize(w))]

    if len(raw) != 1 or not raw[0].isalpha():
        return False

    return any(
        _typo(raw[0], token)
        for phrase in step.phrases
        for token in phrase.casefold().split()[1:]
        if token == "the" or (len(token) >= 4 and token.isalpha() and token not in _PROTECTED)
    )


def _supports(planner: Planner, step: Step, clause: str, words: set[str]) -> bool:
    """A matching object alone cannot authorize a different operation or scope."""
    vocabulary = _vocabulary(step)
    shared = words & vocabulary

    if len(shared) < 2:
        return False

    head = _head(clause)
    extra = words - vocabulary - set(_PARTICLES)
    text = clause.casefold()
    noun_forms = {word for phrase in step.phrases for word in phrase.casefold().split()}

    # Require evidence for the plural in the examples themselves.
    if (
        _read_only(step)
        and "all" in extra
        and any(w in noun_forms and w.endswith("s") and w[:-1] in noun_forms for w in text.split())
    ):
        extra.discard("all")

    if extra & _SCOPE:
        return False

    # Search drops words such as "my" and "their". Require direct evidence
    # for protected qualifiers even when they contribute no search score.
    given = (set(text.split()) & _PROTECTED) - {"a", "an", "the", "all", "that"}

    if not given.issubset(noun_forms):
        return False

    verbs = {v for phrase in step.phrases for v in _head(phrase)}

    if _read_only(step):
        verbs.update(v for phrase in _READ for v in _head(phrase))
    elif step.results_in and all(f.name == "selected" for f in step.results_in):
        verbs.update(v for phrase in _OPEN for v in _head(phrase))

    outcomes = {
        term
        for f in step.results_in
        if f.name != "selected"
        for key, value in f.args
        if not any((key, value) in r.args for r in step.requires)
        for term in tokenize(value)
    }

    if outcomes and not shared & outcomes:
        return False

    if head & verbs:
        other = extra - head

        if (
            _read_only(step)
            and len(shared) >= 3
            and len(other) == 1
            and len(next(iter(other))) <= 2
        ):
            return True

        return not other or _minor_typo(clause, other, step)

    # A particle on its own cannot authorize an arbitrary leading verb.
    if not extra - head:
        if _read_only(step) and text.startswith("scroll through "):
            return True

        if shared & outcomes and "send" in verbs and text.startswith("hand "):
            return " over for " in text

    # A more specific action may reuse a sibling's verb. Require shared
    # object terms and a distinguishing term from the requested variant.
    if step.action and step.action_target and not step.results_in:
        # Keep unrecognized conditions, times and repetitions out. Only
        # these meaning-preserving changes may accompany a borrowed verb.
        normalized = text.removesuffix(" on purpose").replace(" fake ", " simulated ")

        if set(tokenize(normalized)) - vocabulary - _PARTICLES - head:
            return False

        for sibling in planner.lib.steps.values():
            if (
                sibling.action
                and sibling.action_target
                and sibling.action_target.widget == step.action_target.widget
                and sibling.requires == step.requires
                and not sibling.results_in
                and any(head & _head(p) for p in sibling.phrases)
            ):
                common = _vocabulary(sibling)

                if len(shared & common) >= 2 and shared - common:
                    return True

    return False


def _specific(
    planner: HybridPlanner | Planner, clause: str, steps: list[PlannedStep]
) -> PhraseMatch | None:
    """Prefer the requested result over executing an entire scenario."""
    words = set(tokenize(clause))
    candidates = [s for s in steps if s.step and _supports(planner, s.step, clause, words)]

    if len(candidates) != 1:
        return None

    # wanna-split: ignore[WS201]  # the None check must stay here to narrow `target.step`
    target = candidates[0]

    if target.step is None:
        raise RuntimeError("The matched candidate has no step.")

    literals = tuple(w for w in _literals(_tokens(clause)) if tokenize(w))
    # Never supply slots or identifiers from a different example.
    # A single step can act on the selected or the latest version. The
    # resolver uses the chosen example to decide which record to open.
    scope = (set(clause.casefold().split()) & _PROTECTED) - {"a", "an", "the", "all", "that"}
    examples = [
        phrase
        for phrase in target.step.phrases
        if "<" not in phrase
        and _literals(phrase.split()) == literals
        and scope.issubset(phrase.casefold().split())
    ]

    if not examples:
        return None

    def score(phrase: str) -> tuple[int, int]:
        terms = set(tokenize(phrase))

        return len(words & terms), -len(terms - words)

    phrase = max(examples, key=score)

    if literals and (set(tokenize(phrase)) - words) & _SCOPE:
        return None

    return PhraseMatch(target.ref, clause, _normal(phrase), {})


def check_actions(
    planner: HybridPlanner | Planner,
    request: str,
    state: ObservedState,
    plan: Plan,
    *,
    trace: bool = False,
) -> Plan:
    """Keep one result per clause and recheck prerequisites using the actual screen."""
    clauses = split_clauses(" ".join(trim(_tokens(request.strip().rstrip(".?!")))))

    if plan.gaps or plan.requires_review:
        return plan

    if (
        len(plan.steps) == 1
        and plan.steps[0].step
        and plan.steps[0].step.slots & planner.text_slots
    ):
        # A compressed request can omit an article. Require the ordinary
        # matcher and host to validate the complete wording and text slot.
        if len(clauses) == 1 and planner._phrases:
            verb, _, rest = clauses[0].partition(" ")

            for article in ("a", "an", "the"):
                hits = planner._phrases.match(f"{verb} {article} {rest}", state=state)

                if hits and len(hits) == 1 and hits[0].ref == plan.steps[0].ref:
                    return planner._local(hits, state, request, trace)

        return planner._local((), state, request, trace)

    matches = []

    if len(clauses) == len(plan.intents):
        for i, clause in enumerate(clauses):
            steps = [s for s in plan.steps if i in s.intent_indices and s.role.value == "match"]
            match = _specific(planner, clause, steps)

            if not match:
                break

            matches.append(match)
        else:
            # Even a correct step name can point at the wrong version or
            # omit the requested answer. Resolve it against the live data.
            return planner._local(matches, state, request, trace)

    return planner._local((), state, request, trace)
