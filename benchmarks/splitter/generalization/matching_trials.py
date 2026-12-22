"""Compare alternatives to the measured hybrid without changing the installed modes."""

from clew.phrases import split_clauses

from .action_check import check_actions
from .meaning_match import recognize, recognize_structural
from .multi_match import match_sequence
from .selective import HybridPlanner


class MatchingTrial(HybridPlanner):
    check_steps = False
    sequences = False
    wording = None

    def plan_request(self, request, state, **kwargs):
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
    check_steps = True


class Sequences(MatchingTrial):
    sequences = True


class Wording(MatchingTrial):
    wording = staticmethod(recognize)


class WordingSequences(Wording):
    sequences = True


class WordingActions(Wording):
    check_steps = True


class ActionSequences(Actions):
    sequences = True


class Structural(Actions):
    sequences = True
    wording = staticmethod(recognize_structural)


class Combined(Structural):
    wording = staticmethod(recognize)


TRIALS = {
    "actions": Actions,
    "sequences": Sequences,
    "wording": Wording,
    "wording_sequences": WordingSequences,
    "wording_actions": WordingActions,
    "action_sequences": ActionSequences,
    "structural": Structural,
    "combined": Combined,
}
