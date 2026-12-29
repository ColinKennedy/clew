"""Typo-tolerant retrieval: char 2+3-gram TF-IDF in place of BM25, then both gates.

BM25 only matches whole stemmed words, so "paly" or "shotlist" score nothing. Character n-grams
still overlap. Accepted if n-gram cosine >= min_ngram or meaning cosine >= min_meaning.
Strength mixes the n-gram cosine and the normalized meaning cosine (weights w_keyword/w_meaning).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

import numpy as np

if TYPE_CHECKING:
    from numpy.typing import NDArray

from ._core import Matcher, Pick, StepInfo, run_gates
from ._params import NGRAM


class NGram(Matcher):
    """Matcher that retrieves by character n-grams and gates on verb and object."""
    name = "ngram"
    DEFAULTS: ClassVar[dict[str, object]] = dict(NGRAM)

    def _ranked(self, intent: str) -> tuple[list[int], NDArray[np.float64]]:
        """Order the accepted steps by strength, and give every step's strength."""
        # wanna-split: ignore[WS213] # the helper is already just this scoring
        core, p = self.core, self.p
        g = core.ngram_scores(intent)
        f = core.feat(intent)
        sem = f.sem[core.step_docs] if f.sem is not None else np.zeros(len(g))
        sem_norm = np.clip((sem - p["meaning_floor"]) / (1 - p["meaning_floor"]), 0.0, 1.0)
        accepted = (g >= p["min_ngram"]) | (sem >= p["min_meaning"])
        strength = (p["w_keyword"] * g + p["w_meaning"] * sem_norm) / (
            (p["w_keyword"] + p["w_meaning"]) or 1.0
        )
        order = [i for i in np.argsort(-strength, kind="stable") if accepted[i]]

        return order, strength

    def _cands(self, intent: str) -> list[tuple[StepInfo, float]]:
        core = self.core
        order, strength = self._ranked(intent)

        return [(core.steps[i], float(strength[i])) for i in order]

    def pick(self, intent: str) -> Pick:
        """Return the gated choice for the intent."""
        out = run_gates(self.core, intent, self._cands(intent), self.p, verb=True, obj=True)
        out.ms = self.core.feat(intent).ms

        return out


# Stays here because it needs NGram at import.
Matcher_ = NGram  # colint: ignore[STY-004]
