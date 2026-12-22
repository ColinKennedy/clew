"""Flex confidence for the hybrid router. Subclasses the worktree's FlexGateMatcher in this run
dir only."""

from __future__ import annotations

from pathlib import Path

from clew.gates import _ID_LIKE, _TOKEN, FlexGateMatcher, FlexPick

from clew.config import RankingConfig
from clew.planning import Planner

HERE = Path(__file__).resolve().parent


class ConfFlex(FlexGateMatcher):
    """Same decisions as FlexGateMatcher. Also records, for a PASS, min(verb fit, object fit) of
    the winning step."""

    def __post_init__(self):
        super().__post_init__()
        self.conf: dict[str, float] = {}

    def _pick(self, intent):  # copy of FlexGateMatcher._pick with the PASS confidence recorded
        p = self.params
        parsed = self._flex_parsed.get(intent)
        if parsed is None:
            parsed = self._flex_parsed[intent] = self.parser.parse(intent)
        words = tuple(str(w) for w in parsed["object_words"])
        verb = str(parsed["verb"])
        ids = [t for t in _TOKEN.findall(intent) if _ID_LIKE.fullmatch(t)]
        cands = self._candidates(intent)
        if ids:
            cands = [(s, st) for s, st in cands if self._id_relation(ids, s) != "clash"]
            have = {s.key for s, _ in cands}
            cands += [
                (s, 0.0)
                for s in self.steps
                if s.key not in have and self._id_relation(ids, s) == "hit"
            ]
        why = "" if cands else "no accepted step"
        best = {}
        for step, strength in cands:
            level, fit = self._verb_level(parsed, step)
            if level == 0:
                why = f"verb {verb!r} vs {step.verb!r} ({step.key[0]}/{step.key[1]})"
                continue
            obj = self._object_fit(words, step, bool(parsed["question"]))
            if obj < p.tau_obj:
                why = f"object does not fit {step.key[0]}/{step.key[1]}: {obj:.2f}"
                continue
            rank = (
                round(min(fit, obj), 1),
                round(self._cover(words, step), 1),
                self._own_verb(step, verb),
                self._id_relation(ids, step) == "hit",
                strength,
            )
            if level not in best or rank > best[level][0]:
                best[level] = (rank, step.key, min(fit, obj))
        if 2 in best:
            self.conf[intent] = float(best[2][2])
            return FlexPick(best[2][1])
        if 1 in best:
            return FlexPick(best[1][1], ask=True, why="verb not close, object fits")
        return FlexPick(None, why=why)


def make_router(scenarios: Path | None = None, index: Path | None = None) -> ConfFlex:
    from .clew_parser import RulesParser

    planner = Planner.from_paths(
        scenarios or HERE / "scenarios",
        index or HERE / "index",
        config=RankingConfig(capability_checks=False, max_judge_calls=0, matcher_flex=True),
        itemizer=None,
        intent_parser=RulesParser(),
    )
    gates = planner.gates
    gates.__class__ = ConfFlex
    gates.conf = {}
    return gates


def route(gates: ConfFlex, intents: list[str]):
    """('pass', min confidence) when every intent is a flex PASS; else ('ask'|'refuse', 0)."""
    if not intents:
        return "none", 0.0
    confs = []
    for intent in intents:
        pick = gates.pick(intent)
        if pick.key is None:
            return "refuse", 0.0
        if pick.ask:
            return "ask", 0.0
        confs.append(gates.conf[intent])
    return "pass", min(confs)
