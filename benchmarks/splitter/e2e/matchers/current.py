"""The baseline retrieval as clewkit's planner scores steps today, with no checks on top.

Builds nothing of its own: `Core.candidates` is `_retrieve` restricted to step docs (keyword BM25
normalized + meaning cosine, default weights and thresholds); the best accepted step wins, else
REFUSE.
"""

from typing import ClassVar

from ._core import DEFAULT_RETRIEVAL, Matcher, Pick


class Current(Matcher):
    """Take the strongest candidate from retrieval, with no gates."""
    name = "current"
    DEFAULTS: ClassVar[dict[str, object]] = dict(DEFAULT_RETRIEVAL)

    def pick(self, intent: str) -> Pick:
        """Return the strongest candidate, or refuse if there is none."""
        cands = self.core.candidates(intent, self.p)
        f = self.core.feat(intent)

        if not cands:
            return Pick(None, "no accepted step", f.ms)

        step, strength = cands[0]

        return Pick(step.ref, f"strength {strength:.2f}", f.ms)


# Stays here because it needs Current at import.
Matcher_ = Current  # colint: ignore[STY-004]
