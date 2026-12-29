"""Compare alternatives to the measured hybrid without changing the installed modes."""

from __future__ import annotations

from typing import TYPE_CHECKING, Unpack

if TYPE_CHECKING:
    from collections.abc import Callable

    from clew.model import ObservedState
    from clew.phrases import PhraseMatch
    from clew.planning import Plan, Planner


from clew.phrases import split_clauses

from .action_check import check_actions
from .meaning_match import recognize, recognize_structural
from .multi_match import match_sequence
from .selective import HybridPlanner, PlanningOptions


class MatchingTrial(HybridPlanner):
    """A hybrid planner with switchable experimental matching."""
    check_steps = False
    sequences = False
    wording: Callable[[Planner, str, ObservedState], tuple[PhraseMatch, ...]] | None = None

    def plan_request(
        self, request: str, state: ObservedState, **kwargs: Unpack[PlanningOptions]
    ) -> Plan:
        """Plan classically, then try the trial's matching if the plan is weak."""
        plan = super().plan_request(request, state, **kwargs)

        if (
            not self._phrases
            or kwargs.get("matching", "classic") != "classic"
            or kwargs.get("ui_preferences")
            or plan.requires_review
            or (not plan.gaps and all("phrase" in s.scores for s in plan.steps))
        ):
            return plan

        trace = kwargs.get("trace", False)

        if self.check_steps and not plan.gaps:
            plan = check_actions(self, request, state, plan, trace=trace)

        if not plan.gaps:
            return plan

        clauses = split_clauses(request)
        recognize_clause = type(self).wording

        if self.sequences and len(clauses) > 1:
            return (
                match_sequence(self, request, state, trace=trace, recognize=recognize_clause)
                or plan
            )

        if recognize_clause and len(clauses) == 1:
            matches = recognize_clause(self, request, state)

            if len(matches) == 1:
                return self._local(matches, state, request, trace)

        return plan


class Actions(MatchingTrial):
    """Trial that checks steps."""
    check_steps = True


class Sequences(MatchingTrial):
    """Trial that matches sequences."""
    sequences = True


class Wording(MatchingTrial):
    """Trial with wording recognition."""
    wording = staticmethod(recognize)


class WordingSequences(Wording):
    """Wording recognition with sequences."""
    sequences = True


class WordingActions(Wording):
    """Wording recognition with step checks."""
    check_steps = True


class ActionSequences(Actions):
    """Step checks with sequences."""
    sequences = True


class Structural(Actions):
    """Structural wording with step checks and sequences."""
    sequences = True
    wording = staticmethod(recognize_structural)


class Combined(Structural):
    """`Structural` with the full wording recognizer."""
    wording = staticmethod(recognize)


# Stays here because it needs ActionSequences and Actions at import.
TRIALS = {  # colint: ignore[STY-004]
    "actions": Actions,
    "sequences": Sequences,
    "wording": Wording,
    "wording_sequences": WordingSequences,
    "wording_actions": WordingActions,
    "action_sequences": ActionSequences,
    "structural": Structural,
    "combined": Combined,
}
