"""`current` retrieval, then the intent's verb must fit the chosen step's verb.

The step verb is read from the Gherkin action ("the user chooses project ..." -> choose; a
look-only step -> "look at"). Same verb or stem always passes; otherwise the cosine of the two
verbs (in a short template such as "to {}") must reach a threshold, one for action steps and one
for look steps. A failing step is skipped for the next accepted one; none left -> REFUSE.
"""

from typing import ClassVar

from ._core import Matcher, Pick, run_gates
from ._params import VERB_GATE


class VerbGate(Matcher):
    """Gate the default candidates on the verb only."""
    name = "verb_gate"
    DEFAULTS: ClassVar[dict[str, object]] = dict(VERB_GATE)

    def pick(self, intent: str) -> Pick:
        """Return the gated choice for the intent."""
        cands = self.core.candidates(intent, self.p)
        out = run_gates(self.core, intent, cands, self.p, verb=True, obj=False)
        out.ms = self.core.feat(intent).ms

        return out


# Stays here because it needs VerbGate at import.
Matcher_ = VerbGate  # colint: ignore[STY-004]
