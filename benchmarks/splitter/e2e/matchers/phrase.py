"""Embed only "verb object" (ids, filler and free text dropped) against each step's "verb object".

The whole-intent embedding is diluted by ids and filler ("Can you please ..."); two short
phrases compare more sharply. Accepted if the phrase cosine >= min_phrase; then both gates.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np
from numpy.typing import NDArray

from ._core import Core, Matcher, Pick, StepInfo, parse_intent, run_gates
from ._params import PHRASE


class Phrase(Matcher):
    """Matcher that retrieves steps by phrase embedding similarity."""
    name = "phrase"
    DEFAULTS: ClassVar[dict[str, object]] = dict(PHRASE)

    def _cands(self, intent: str) -> list[tuple[StepInfo, float]]:
        core = self.core
        sims = _phrase_similarities(core, intent)
        order = [i for i in np.argsort(-sims, kind="stable") if sims[i] >= self.p["min_phrase"]]

        return [(core.steps[i], float(sims[i])) for i in order]

    def pick(self, intent: str) -> Pick:
        """Return the gated choice, with the cost of embedding the phrase."""
        out = run_gates(self.core, intent, self._cands(intent), self.p, verb=True, obj=True)
        out.ms = core_ms(self.core, intent)

        return out


# Stays here because it needs Phrase at import.
Matcher_ = Phrase  # colint: ignore[STY-004]


def _phrase_similarities(core: Core, intent: str) -> NDArray[np.float32]:
    """Compare the intent's "verb object" phrase with that of every step."""
    phrase = parse_intent(intent).phrase or intent
    q = core.embed([phrase])[0]
    sims: NDArray[np.float32] = core.embed([s.phrase for s in core.steps]) @ q

    return sims


def core_ms(core: Core, intent: str) -> float:
    """Return the cost of embedding the intent's parsed phrase."""
    phrase = parse_intent(intent).phrase or intent

    return core.embed_cost([phrase])
