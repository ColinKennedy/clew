"""verb_gate + object_gate with every threshold and the keyword/meaning weights tuned on dev.

The values live in _params.py; `python -m benchmarks.splitter.e2e.report --tune --write`
regenerates them. Objective: fewest wrongly-ran first, then most step-correct, among settings that
keep at least 85% of the step-correct count of untouched retrieval.
"""

from typing import ClassVar

from ._core import Matcher, Pick, run_gates
from ._params import TUNED


class Tuned(Matcher):
    """`ObjectGate` logic with the tuned parameters."""
    name = "tuned"
    DEFAULTS: ClassVar[dict[str, object]] = dict(TUNED)

    def pick(self, intent: str) -> Pick:
        """Return the gated choice for the intent."""
        cands = self.core.candidates(intent, self.p)
        out = run_gates(self.core, intent, cands, self.p, verb=True, obj=True)
        out.ms = self.core.feat(intent).ms

        return out


# Stays here because it needs Tuned at import.
Matcher_ = Tuned  # colint: ignore[STY-004]
