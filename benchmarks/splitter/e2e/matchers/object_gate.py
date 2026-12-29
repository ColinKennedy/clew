"""`verb_gate`, plus the object words must be found in the step.

Every content word of the intent's object (and value) must appear in the step text (same stem,
or one typo away), or be close to one of its words by embedding cosine. Identifiers, stopwords
and everything after "and" / "about" are ignored (free text and second objects).
"frame rate" fails against "frame range"; "trailer" fails against "version".
"""

from typing import ClassVar

from ._core import Matcher, Pick, run_gates
from ._params import OBJECT_GATE


class ObjectGate(Matcher):
    """Gate the default candidates on both verb and object."""
    name = "object_gate"
    DEFAULTS: ClassVar[dict[str, object]] = dict(OBJECT_GATE)

    def pick(self, intent: str) -> Pick:
        """Return the gated choice for the intent."""
        cands = self.core.candidates(intent, self.p)
        out = run_gates(self.core, intent, cands, self.p, verb=True, obj=True)
        out.ms = self.core.feat(intent).ms

        return out


# Stays here because it needs ObjectGate at import.
Matcher_ = ObjectGate  # colint: ignore[STY-004]
