"""text -> splitter -> (optional spelling fix per intent) -> matcher, and its scoring.

The matcher gives a step id or REFUSE.

Plug-ins are chosen by name:
  splitter  a module in benchmarks/splitter/splitters/ with split(text) -> list[str] | None
            (gemma_baseline replays the recorded Gemma split and its recorded latency)
  spelling  "none", or a module with fix(text) -> object with .text; "fixer" is
            benchmarks/splitter/spelling/fixer.py (skipped with a note if it cannot be imported)
  matcher   a module in e2e/matchers/ (see matchers.registry())

Per gold intent the pipeline answer is a step ref ("scenario/step") or None (REFUSE). Outcomes:
  step_ok         gold has steps and the answer is one of them
  wrong_step      gold has steps and the answer is a different step
  refuse_ok       gold is REFUSE and nothing ran
  wrongly_ran     gold is REFUSE but a step was chosen (the number that matters most)
  wrongly_refused gold has steps but nothing ran
  ask_right / ask_wrong / ask_unsupported   the matcher asked the user to confirm its best step
  (gold has it /
                  gold has other steps / gold is REFUSE): not a run and not a silent refusal,
                  reported apart
When the splitter gives as many intents as the gold, they are matched by position (Gemma
paraphrases its intents). Otherwise a gold intent is matched to the split intent that holds most
of its words (>= half); several gold
intents may share one split intent (a merge). A gold intent with no matching split intent counts
as not run. A split intent matching no gold intent that ran a step counts as wrongly ran ("extra").
"""

from __future__ import annotations

import importlib
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from ..step_gold_builders import (
        StepGold,
    )
    from .matchers._core import Matcher

from .. import harness
from ..cases import CASES, Case
from ..step_gold import GOLD, NEAR_MISS
from ..step_gold_paraphrase import PARA_GOLD, PARAPHRASE
from ..typos import make_variants

SET_NAMES = ("dev", "near-miss", "typo-dev", "paraphrase")
HOLDOUT_SET_NAMES = ("holdout", "near-miss-holdout", "typo-holdout", "paraphrase-holdout")
SPELLERS = {"none": None, "fixer": "benchmarks.splitter.spelling.fixer"}

OUTCOMES = (
    "step_ok",
    "wrong_step",
    "refuse_ok",
    "wrongly_ran",
    "wrongly_refused",
    "ask_right",
    "ask_wrong",
    "ask_unsupported",
)


# ------------------------------------------------------------------------------ cases


@dataclass(frozen=True)
class EvalCase:
    """One request with its gold split and the accepted steps per intent."""
    id: str
    text: str
    intents: tuple[str, ...]  # gold split
    accept: tuple[tuple[str, ...], ...]  # per intent; () = REFUSE


# ------------------------------------------------------------------------------ pipeline


@dataclass
class IntentOut:
    """What the pipeline answered for one split intent."""
    text: str  # as the splitter gave it
    fixed: str  # after the spelling fixer (same as text when off)
    step: str | None
    why: str = ""
    ask: bool = (
        False  # the matcher is not sure: `step` is a suggestion to confirm, nothing runs yet
    )


@dataclass
class Out:
    """The pipeline's answers and timings for one request."""
    intents: list[IntentOut]
    split_failed: bool
    ms: float
    split_ms: float = 0.0
    spell_ms: float = 0.0
    match_ms: float = 0.0


class _Correction(Protocol):
    @property
    def text(self) -> str: ...


class Pipeline:
    """A splitter, optional spelling fixer and matcher run in sequence."""
    def __init__(self, splitter: str, matcher: Matcher, spelling: str = "none") -> None:
        """Load the named splitter and speller."""
        self.splitter_name, self.spelling_name, self.matcher = splitter, spelling, matcher
        self._split, self._fix = _splitter(splitter), _speller(spelling)
        self._recorded_ms: dict[str, float] = {}

        if splitter == "gemma_baseline":
            # NOTE: `gemma_baseline` reads recorded results on import; only that splitter needs
            # them.
            from ..splitters import gemma_baseline

            self._recorded_ms = {t: r["ms"] for t, r in gemma_baseline._ROWS.items()}

    @property
    def label(self) -> tuple[str, str, str]:
        """Return the splitter name, whether spelling is on, and the matcher name."""
        return self.splitter_name, "on" if self._fix else "off", self.matcher.name

    def run(self, text: str) -> Out:
        """Split the text and match each intent, timing each stage."""
        t0 = time.perf_counter()
        parts = self._split(text)
        split_ms = (
            self._recorded_ms[text] if self._recorded_ms else (time.perf_counter() - t0) * 1000
        )
        outs, spell_ms, match_ms = [], 0.0, 0.0

        for part in parts or []:
            t1 = time.perf_counter()
            fixed = self._fix(part).text if self._fix else part
            spell_ms += (time.perf_counter() - t1) * 1000
            t2 = time.perf_counter()
            pick = self.matcher.pick(fixed)
            # retrieval features are cached across runs; charge their recorded compute time
            match_ms += (time.perf_counter() - t2) * 1000 + pick.ms
            outs.append(IntentOut(part, fixed, pick.step, pick.why, getattr(pick, "ask", False)))

        return Out(
            outs, parts is None, split_ms + spell_ms + match_ms, split_ms, spell_ms, match_ms
        )


@dataclass
class CaseScore:
    """One case's output with an outcome per gold intent."""
    case: EvalCase
    out: Out
    outcomes: list[str]  # per gold intent
    answers: list[str | None]
    extras: list[IntentOut] = field(
        default_factory=list
    )  # split intents that ran a step with no gold intent

    @property
    def right(self) -> bool:
        """Whether every gold intent was right and nothing extra ran."""
        return all(o in ("step_ok", "refuse_ok") for o in self.outcomes) and not self.extras


def _gold_case(case: Case, gold: Mapping[str, StepGold]) -> EvalCase | None:
    if case.expected is None or any(i not in gold for i in case.expected):
        return None

    return EvalCase(
        case.id, case.text, tuple(case.expected), tuple(gold[i].accept for i in case.expected)
    )


def _carry(
    originals: list[Case], variants: list[Case], gold: Mapping[str, StepGold]
) -> list[EvalCase]:
    """Typo variants take the step gold of the original case's intents, index by index.

    typos.make_variants rebuilds each variant's expected intents from the same pieces as the
    original, so intent k of a variant is the damaged form of intent k of the original. A variant
    is skipped when the counts differ or the words of the pair do not overlap (cannot align).
    """
    by_id = {c.id: c for c in originals}
    out = []

    for v in variants:
        orig = by_id.get(v.id.split("~")[0])

        if (
            orig is None
            or v.expected is None
            or orig.expected is None
            or len(v.expected) != len(orig.expected)
        ):
            continue

        if any(i not in gold for i in orig.expected):
            continue

        ok = all(_overlap(a, b) >= 0.5 for a, b in zip(v.expected, orig.expected, strict=False))

        if ok:
            out.append(
                EvalCase(
                    v.id, v.text, tuple(v.expected), tuple(gold[i].accept for i in orig.expected)
                )
            )

    return out


def load_set(name: str) -> list[EvalCase]:
    """Dev sets, plus the holdout sets by name (only report.py --holdout asks for those)."""
    if name == "dev":
        return [e for c in CASES if (e := _gold_case(c, GOLD))]

    if name == "near-miss":
        return [e for c in NEAR_MISS if (e := _gold_case(c, GOLD))]

    if name == "paraphrase":
        return [e for c in PARAPHRASE if (e := _gold_case(c, PARA_GOLD))]

    if name == "typo-dev":
        return _carry(CASES, make_variants(CASES, seed=1, per_case=10), GOLD)

    if name in HOLDOUT_SET_NAMES:
        return _load_holdout(name)

    raise ValueError(f"unknown set {name!r}; choose from {SET_NAMES + HOLDOUT_SET_NAMES}")


def _load_holdout(name: str) -> list[EvalCase]:  # only used by `report.py --holdout`
    if name == "paraphrase-holdout":
        # NOTE: held-out data is loaded only on request, so development runs never see it.
        from ..step_gold_paraphrase_holdout import PARA_HOLDOUT, PARA_HOLDOUT_GOLD

        return [e for c in PARA_HOLDOUT if (e := _gold_case(c, PARA_HOLDOUT_GOLD))]

    # NOTE: held-out data is loaded only on request, so development runs never see it.
    from ..cases_holdout import HOLDOUT
    from ..step_gold_holdout import GOLD as HGOLD
    from ..step_gold_holdout import NEAR_MISS_HOLDOUT

    gold = {**GOLD, **HGOLD}

    if name == "holdout":
        return [e for c in HOLDOUT if (e := _gold_case(c, gold))]

    if name == "near-miss-holdout":
        return [e for c in NEAR_MISS_HOLDOUT if (e := _gold_case(c, gold))]

    return _carry(HOLDOUT, make_variants(HOLDOUT, seed=2, per_case=10), gold)


def _splitter(name: str) -> Callable[[str], list[str] | None]:
    return cast(
        "Callable[[str], list[str] | None]",
        importlib.import_module(f"benchmarks.splitter.splitters.{name}").split,
    )


def _speller_module(name: str) -> str:
    """Look up the module that implements the named fixer."""
    module = SPELLERS[name]

    if module is None:
        raise ValueError(f"Spelling fixer {name!r} has no module.")

    return module


def _speller(name: str) -> Callable[[str], _Correction] | None:
    if name == "none":
        return None

    if name not in SPELLERS:
        raise ValueError(f"unknown spelling fixer {name!r}; choose from {sorted(SPELLERS)}")

    module = _speller_module(name)

    return cast("Callable[[str], _Correction]", importlib.import_module(module).fix)


def available_spellers() -> list[str]:
    """Spelling options that import and run here (the fixer may be missing a dependency)."""
    out = ["none"]

    for name in SPELLERS:
        if name == "none":
            continue

        try:
            fix = _speller(name)

            if fix is None:
                raise ValueError(f"Spelling fixer {name!r} could not be loaded.")

            fix("open shot sh0040")
        except Exception:
            continue

        out.append(name)

    return out


# ------------------------------------------------------------------------------ scoring


def _overlap(gold: str, out: str) -> float:
    g, o = set(harness.words(gold)), set(harness.words(out))

    return len(g & o) / len(g) if g else 0.0


def align(gold: tuple[str, ...], outs: list[IntentOut]) -> tuple[list[int | None], list[int]]:
    """(split-intent index per gold intent or None, split intents matched by no gold intent)."""
    if len(outs) == len(gold):  # same count: by position (a splitter may paraphrase, like Gemma)
        return list(range(len(gold))), []

    used: set[int] = set()
    matched: list[int | None] = []

    for g in gold:
        scores = [
            (_overlap(g, o.text), -abs(len(harness.words(o.text)) - len(harness.words(g))), -i)
            for i, o in enumerate(outs)
        ]
        best = max(range(len(outs)), key=lambda i: scores[i], default=None)

        if best is not None and scores[best][0] >= 0.5:
            matched.append(best)
            used.add(best)
        else:
            matched.append(None)

    return matched, [i for i in range(len(outs)) if i not in used]


def _grade_intents(
    case: EvalCase, matched: Sequence[int | None], out: Out
) -> tuple[list[str | None], list[str]]:
    """Give each expected intent the step that answered it and the grade of that answer."""
    outcomes, answers = [], []

    for k, m in enumerate(matched):
        ans = out.intents[m].step if m is not None else None
        asked = m is not None and out.intents[m].ask and ans is not None
        answers.append(ans)
        accept = case.accept[k]

        if asked:  # a suggestion to confirm: neither a run nor a silent refusal
            outcomes.append(
                ("ask_right" if ans in accept else "ask_wrong") if accept else "ask_unsupported"
            )
        elif accept:
            outcomes.append(
                "step_ok" if ans in accept else ("wrongly_refused" if ans is None else "wrong_step")
            )
        else:
            outcomes.append("refuse_ok" if ans is None else "wrongly_ran")

    return answers, outcomes


def score_case(case: EvalCase, out: Out) -> CaseScore:
    """Align a case's intents with the output and grade each."""
    matched, unmatched = align(case.intents, out.intents)
    answers, outcomes = _grade_intents(case, matched, out)

    extras = [
        out.intents[i]
        for i in unmatched
        if out.intents[i].step is not None and not out.intents[i].ask
    ]

    return CaseScore(case, out, outcomes, answers, extras)


def run_set(pipe: Pipeline, cases: list[EvalCase]) -> list[CaseScore] | None:
    """Score every case; None when the splitter has no recorded answer for this set."""
    scores = []

    for case in cases:
        try:
            out = pipe.run(case.text)
        except KeyError:
            return None

        scores.append(score_case(case, out))

    return scores


def summarize(scores: list[CaseScore]) -> dict[str, int | float]:
    """Count outcomes and latency over all scored cases."""
    n_step = sum(1 for s in scores for a in s.case.accept if a)
    n_refuse = sum(1 for s in scores for a in s.case.accept if not a)
    count = {k: sum(o == k for s in scores for o in s.outcomes) for k in OUTCOMES}
    extras = sum(len(s.extras) for s in scores)
    ms = sorted(s.out.ms for s in scores)

    return {
        "cases": len(scores),
        "n_step": n_step,
        "n_refuse": n_refuse,
        **count,
        "extra_ran": extras,
        "wrongly_ran_all": count["wrongly_ran"] + extras,
        "case_right": sum(s.right for s in scores),
        "p50_ms": ms[len(ms) // 2] if ms else 0.0,
    }
