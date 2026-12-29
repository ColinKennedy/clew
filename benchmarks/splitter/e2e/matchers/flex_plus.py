"""flex plus extra paraphrase signals, each switchable (experiments; see `e2e/experiments.py`).

Every option only changes `verb_level`: after flex's own PASS / ASK / REFUSE, a signal may lift
REFUSE to ASK (or
ASK to PASS). The object, id and tie-break rules of flex are untouched, so a signal can only let
more verbs through
for steps whose object and identifiers already fit.

  wn        WordNet: the user's verb (or phrasal verb) and a step verb share a synset or a close
  hypernym path.
  sim       whole-intent similarity: the intent with ids masked against the step's own phrasings
  (max, not one doc).
  learn     phrasings the user confirmed earlier (`memory`: list of (masked phrasing, verb, step
  ref)).
  mem_verb  a verb the user confirmed for a step of this kind counts as that step's verb.
"""

from __future__ import annotations

from typing import ClassVar

from . import flex as _flex
from ._core import Core, Parsed, Pick, StepInfo, parse_intent, stem
from ._params import FLEX
from .flex import Flex, _cover, _own_verb, id_relation, intent_ids, object_fit, with_id_candidates

PLUS = {
    **FLEX,
    "wn": False,
    "wn_key": "wup",
    "wn_thr": 0.9,
    "wn_level": 1,
    "sim": False,
    "sim_pass": 2.0,
    "sim_ask": 0.9,
    "learn": False,
    "learn_pass": 0.95,
    "learn_ask": 0.9,
    "mem_verb": False,
}


class FlexPlus(Flex):
    """`Flex` that also uses WordNet and remembered phrasings to judge the verb."""
    name = "flex_plus"
    DEFAULTS: ClassVar[dict[str, object]] = dict(PLUS)

    def __init__(self, core: Core | None = None, **params: object) -> None:
        """Start with an empty memory of confirmed phrasings."""
        super().__init__(core, **params)
        self.memory: list[tuple[str, str, str]] = []  # (masked phrasing, verb, step ref)

    # -------------------------------------------------------------- signals
    def _wn(self, verb: str, step: StepInfo) -> float:
        cache = self.core._wn_cache
        key = (verb, step.ref)

        if key not in cache:
            # NOTE: `experiments` imports this module's package, so a top-level import is circular.
            from ..experiments import wn_scores

            try:
                cache[key] = wn_scores(verb, step.verbs)
            except LookupError:
                cache[key] = {}

        return cache[key].get(self.p["wn_key"], 0.0)

    def _level(self, parsed: Parsed, step: StepInfo, intent: str) -> tuple[int, float]:
        p, core = self.p, self.core
        lvl, fit = _flex.verb_level(core, parsed, step, p)

        if lvl == 2:
            return lvl, fit

        if p["wn"]:
            s = self._wn(parsed.verb, step)

            if s >= p["wn_thr"] and p["wn_level"] > lvl:
                lvl, fit = p["wn_level"], max(fit, 0.8)

        if p["sim"] or p["learn"]:
            # NOTE: `experiments` imports this module's package, so a top-level import is circular.
            from ..experiments import masked, phrasings

            a = masked(intent)
            phr = phrasings(core, step) if p["sim"] else []
            s = max((core.cos(a, x) for x in phr), default=0.0)

            if p["sim"]:
                if s >= p["sim_pass"] and lvl < 2:
                    lvl, fit = 2, s
                elif s >= p["sim_ask"] and lvl < 1:
                    lvl, fit = 1, s

            if p["learn"]:
                for text, _verb, ref in self.memory:
                    if ref != step.ref:
                        continue

                    c = core.cos(a, text)

                    if c >= p["learn_pass"] and lvl < 2:
                        lvl, fit = 2, c
                    elif c >= p["learn_ask"] and lvl < 1:
                        lvl, fit = 1, c

        if p["mem_verb"] and lvl < 2:
            mine = tuple(stem(w) for w in parsed.verb.split())

            for _text, verb, ref in self.memory:
                if (
                    mine
                    and ref in self._same_kind(step)
                    and tuple(stem(w) for w in verb.split()) == mine
                ):
                    lvl, fit = 2, 0.9

                    break

        return lvl, fit

    def _same_kind(self, step: StepInfo) -> set[str]:
        """Steps whose verb class equals this step's.

        Look steps share one class, value-setting steps another.
        """
        core = self.core
        cache = core._kind_cache
        got = cache.get(step.ref)

        if got is None:
            got = cache[step.ref] = {
                s.ref
                for s in core.steps
                if s.verb_kind == step.verb_kind
                and core._shape(s) == core._shape(step)
                and set(s.verbs) & set(step.verbs)
            }

        return got

    # -------------------------------------------------------------- pick
    def pick(self, intent: str) -> Pick:
        """Return the gated choice, using this matcher's own verb level."""
        core, p = self.core, self.p
        parsed = parse_intent(intent)
        ids = intent_ids(intent)
        cands = with_id_candidates(core, intent, self._cands(intent))
        why = "no accepted step" if not cands else ""
        best: dict[int, tuple[tuple[float, float, bool, bool, float], str, float]] = {}

        for step, strength in cands:
            lvl, vf = self._level(parsed, step, intent)

            if lvl == 0:
                continue

            os_, _who = object_fit(core, parsed.object_words, step, p, parsed.question)

            if os_ < p["tau_obj"]:
                continue

            key = (
                round(min(vf, os_), 1),
                round(_cover(core, parsed, step), 1),
                _own_verb(step, parsed.verb),
                id_relation(core, ids, step) == "hit",
                strength,
            )

            if lvl not in best or key > best[lvl][0]:
                best[lvl] = (key, step.ref, strength)

        if 2 in best:
            out = Pick(best[2][1], f"strength {best[2][2]:.2f}")
        elif 1 in best:
            out = Pick(best[1][1], "ask: verb not close, object fits", ask=True)
        else:
            out = Pick(None, why)

        out.ms = core.feat(intent).ms

        return out
