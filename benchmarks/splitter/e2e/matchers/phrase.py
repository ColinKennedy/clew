"""Embed only "verb object" (ids, filler and free text dropped) against each step's "verb object".

The whole-intent embedding is diluted by ids and filler ("Can you please ..."); two short
phrases compare more sharply. Accepted if the phrase cosine >= min_phrase; then both gates.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from ._core import Core, Matcher, Pick, StepInfo, parse_intent, run_gates
from ._params import PHRASE


class Phrase(Matcher):
    name = "phrase"
    DEFAULTS: ClassVar[dict[str, object]] = dict(PHRASE)

    def _cands(self, intent: str) -> list[tuple[StepInfo, float]]:
        core = self.core
        phrase = parse_intent(intent).phrase or intent
        q = core.embed([phrase])[0]
        sims = core.embed([s.phrase for s in core.steps]) @ q
        order = [i for i in np.argsort(-sims, kind="stable") if sims[i] >= self.p["min_phrase"]]
        return [(core.steps[i], float(sims[i])) for i in order]

    def pick(self, intent: str) -> Pick:
        out = run_gates(self.core, intent, self._cands(intent), self.p, verb=True, obj=True)
        out.ms = core_ms(self.core, intent)
        return out


def core_ms(core: Core, intent: str) -> float:  # colint: ignore[API-002]  # noqa: E501 - calling the object is this function's job
    phrase = parse_intent(intent).phrase or intent
    return core.embed_cost([phrase])


Matcher_ = Phrase
