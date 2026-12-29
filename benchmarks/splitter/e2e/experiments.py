"""Paraphrase-matching experiments: how well does a signal separate "right step" from "wrong step"?

    HF_HUB_OFFLINE=1 uv run --with wordfreq --with lemminflect --with nltk python -m
    benchmarks.splitter.e2e.experiments auc [--model NAME]

Dev sets only (dev, near-miss, typo-dev, paraphrase). The unit is a pair (intent, step) whose
object already fits the
step and whose verb does not already pass: exactly the pairs where PASS / ASK / REFUSE is still
open. A signal is
good when the pairs whose step is in the gold accept set score above the others (AUC). Never
reads a holdout.
"""

from __future__ import annotations

import argparse
import re
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nltk.corpus import Synset, _WordNet

import json
import os
import random

import numpy as np

from ..spelling.fixer import fix
from . import pipeline
from .matchers._core import (
    _ID_LIKE,
    Core,
    Parsed,
    StepInfo,
    _frame,
    _strip_slots,
    parse_intent,
    verb_score,
)
from .matchers.flex import Flex, context_score, object_fit, verb_level, with_id_candidates
from .matchers.flex_plus import FlexPlus

Intent = tuple[str, tuple[str, ...], str]
OpenPair = tuple[str, tuple[str, ...], str, StepInfo, Parsed]
Memory = tuple[str, str, str, str]
Summary = dict[str, int | float]

PAIRS_FILE = "pairs.json"

_WN: _WordNet | None = None

FAIL: set[str] = set()


def fixed_intents(sets: Sequence[str] = pipeline.SET_NAMES) -> list[Intent]:
    """Unique (spell-fixed intent, accept, set) of the gold intents of each dev set."""
    out, seen = [], set()

    for name in sets:
        for c in pipeline.load_set(name):
            for text, acc in zip(c.intents, c.accept, strict=False):
                f = fix(text).text

                if (f, acc) not in seen:
                    seen.add((f, acc))
                    out.append((f, acc, name))

    return out


def auc(pos: Sequence[float], neg: Sequence[float]) -> float:
    """Probability that a positive score beats a negative one, counting ties as half."""
    positives, negatives = np.asarray(pos, float), np.asarray(neg, float)

    if not len(positives) or not len(negatives):
        return float("nan")

    return float(
        (
            (positives[:, None] > negatives[None, :])
            + 0.5 * (positives[:, None] == negatives[None, :])
        ).mean()
    )


def _choose_pairs(intents: Sequence[Intent]) -> list[tuple[str, list[str], str]]:
    """Pick the pairs the default model leaves open because the verb does not match."""
    core = Core()
    m = Flex(core)
    out: list[tuple[str, list[str], str]] = []

    # wanna-split: ignore[WS201]  # the helper is already just this selection
    for text, acc, _name, step, parsed in open_pairs(m, intents, any_verb=True):
        if verb_score(core, parsed.verb, step, m.p["verb_template"]) >= 1.0:
            continue

        out.append((text, list(acc), step.ref))

    return out


def fixed_pairs(path: str, intents: Sequence[Intent]) -> list[tuple[str, tuple[str, ...], str]]:
    """(intent, accept, step ref) pairs, chosen once with the default model.

    Every model scores the same pairs: the object and ids fit the step and the verb is not the
    step's own word.
    """
    if os.path.exists(path):
        return [(t, tuple(a), r) for t, a, r in json.load(open(path))]

    out = _choose_pairs(intents)

    with open(path, "w") as stream:
        json.dump(out, stream)

    return [(t, tuple(a), r) for t, a, r in out]


def open_pairs(matcher: Flex, intents: Sequence[Intent], any_verb: bool = False) -> list[OpenPair]:
    """Pairs still open after the object and id checks.

    Each is (intent, accept, set, step, parsed, base level).
    """
    core, p = matcher.core, matcher.p
    out = []

    for text, acc, name in intents:
        parsed = parse_intent(text)
        cands = with_id_candidates(core, text, matcher._cands(text))

        for step, _ in cands:
            lvl, _vf = verb_level(core, parsed, step, p)

            if lvl == 2 and not any_verb:
                continue

            os_, _ = object_fit(core, parsed.object_words, step, p, parsed.question)

            if os_ < p["tau_obj"]:
                continue

            out.append((text, acc, name, step, parsed))

    return out


# ------------------------------------------------------------------------------ signals


def masked(text: str) -> str:
    """The user's words without the polite frame and the identifiers.

    For example "pull up the shot list".
    """
    toks = _frame(text)

    return " ".join(w for w, _ in toks if not _ID_LIKE.fullmatch(w)).strip()


def _step_sentences(step: StepInfo) -> list[str]:
    """List the step's sentences, id and scenario-qualified id as plain phrases."""
    scen, sid = step.ref.split("/", 1)
    out: list[str] = []

    for sent in (step.action, step.look):
        if sent:
            out.append(" ".join(_strip_slots(re.sub(r"^the user\s+", "", sent)).split()))

    out.append(sid.replace("-", " ").replace("_", " "))
    out.append(f"{scen.replace('_', ' ')}: {sid.replace('-', ' ')}")

    return out


def phrasings(core: Core, step: StepInfo) -> list[str]:
    """What the step says about itself.

    Its sentences, its id, its scenario, and "verb + own object" per verb.
    """
    cache = core._phr_cache
    got = cache.get(step.ref)

    if got is None:
        out = _step_sentences(step)
        got = cache[step.ref] = [o for o in dict.fromkeys(out) if o]

    return got


def sim_max(core: Core, text: str, extra: list[str], step: StepInfo) -> float:
    """Highest similarity of the masked text to any phrasing of the step."""
    a = masked(text)

    return max(core.cos(a, ph) for ph in [*phrasings(core, step), *extra])


def _wn() -> _WordNet:
    global _WN

    if _WN is None:
        # NOTE: `nltk` is not a project dependency; only this code path needs it.
        from nltk.corpus import wordnet

        _WN = wordnet

    return _WN


def wn_synsets(verb: str, top: int | None = None) -> list[Synset]:
    """WordNet verb synsets, falling back to the first word of a phrasal verb."""
    wn = _wn()
    got = wn.synsets(verb.replace(" ", "_"), pos="v")

    if not got and " " in verb:
        got = wn.synsets(verb.split()[0], pos="v")

    return got[:top] if top else got


def wn_scores(verb: str, step_verbs: Sequence[str]) -> dict[str, float]:
    """Best over the step's verbs: shared synset, shared among the first 3 senses, wup, path."""
    out = {"share": 0.0, "share3": 0.0, "wup": 0.0, "wup3": 0.0, "path3": 0.0, "hyp": 0.0}
    a_all, a3 = wn_synsets(verb), wn_synsets(verb, 3)

    for sv in step_verbs:
        b_all, b3 = wn_synsets(sv), wn_synsets(sv, 3)

        if set(a_all) & set(b_all):
            out["share"] = 1.0

        if set(a3) & set(b3):
            out["share3"] = 1.0

        for x in a_all:
            for y in b_all:
                w = x.wup_similarity(y) or 0.0
                out["wup"] = max(out["wup"], w)

        for x in a3:
            for y in b3:
                out["wup3"] = max(out["wup3"], x.wup_similarity(y) or 0.0)
                out["path3"] = max(out["path3"], x.path_similarity(y) or 0.0)

        # related through a hypernym or a verb group of the first senses
        rel = set()

        for x in a3:
            rel |= {x, *x.hypernyms(), *x.verb_groups(), *x.similar_tos(), *x.also_sees()}

        reb = set()

        for y in b3:
            reb |= {y, *y.hypernyms(), *y.verb_groups(), *y.similar_tos(), *y.also_sees()}

        if rel & reb:
            out["hyp"] = 1.0

    return out


def auc_report(
    core: Core, verb_template: str, pairs_in: Sequence[Intent], label: str
) -> dict[str, float]:
    """Score each similarity feature by how well it separates right from wrong pairs."""
    by_ref = {s.ref: s for s in core.steps}
    pairs = [(t, a, "", by_ref[r], parse_intent(t)) for t, a, r in pairs_in]
    feats: dict[str, tuple[list[float], list[float]]] = {
        k: ([], [])
        for k in (
            "base",
            "ctx",
            "sim",
            "wn_share",
            "wn_share3",
            "wn_wup",
            "wn_wup3",
            "wn_path3",
            "wn_hyp",
            "base+wup",
            "base+ctx",
            "base+ctx+wup",
            "to-X",
        )
    }

    t_sim = t_ctx = 0.0
    best: dict[tuple[str, tuple[str, ...]], dict[str, float]] = {}

    for text, acc, _name, step, parsed in pairs:
        y = 0 if not acc else 1

        if y and step.ref not in acc:
            continue

        vals = {}
        vals["base"] = verb_score(core, parsed.verb, step, verb_template)
        t0 = time.perf_counter()
        vals["ctx"] = context_score(core, parsed.verb, step)
        t_ctx += time.perf_counter() - t0
        t0 = time.perf_counter()
        vals["sim"] = sim_max(core, text, [], step)
        t_sim += time.perf_counter() - t0

        try:
            w = wn_scores(parsed.verb, step.verbs)
        except LookupError:
            w = {k: 0.0 for k in ("share", "share3", "wup", "wup3", "path3", "hyp")}

        for k, v in w.items():
            vals[f"wn_{k}"] = v

        vals["base+wup"] = (vals["base"] + vals["wn_wup"]) / 2
        vals["base+ctx"] = (vals["base"] + vals["ctx"]) / 2
        vals["base+ctx+wup"] = (vals["base"] + vals["ctx"] + vals["wn_wup"]) / 3
        vals["to-X"] = max(core.cos(f"to {parsed.verb}", f"to {sv}") for sv in step.verbs)

        for k, v in vals.items():
            cur = best.setdefault((text, acc), {})
            cur[k] = max(cur.get(k, -1.0), v)

    for (_text, acc), vals in best.items():
        for k, v in vals.items():
            feats[k][1 if acc else 0].append(v)

    res = {}
    print(f"{label}: {len(pairs)} open pairs")

    for k, (neg, pos) in feats.items():
        res[k] = auc(pos, neg)

    n_pos, n_neg = len(feats["base"][1]), len(feats["base"][0])
    print(
        f"  intents with an open step: {n_pos} supported (best of "
        f"the right steps), {n_neg} unsupported (best of any step)"
    )

    for k, v in res.items():
        print(f"  AUC {k:10s} {v:.3f}")

    return res


# ------------------------------------------------------------------------------ end-to-end rows


def _confirmed_phrasings(core: Core, mode: str) -> list[Memory]:
    """Collect the masked phrasing, verb and step of each gold intent that `mode` accepts."""
    base = Flex(core)
    out: list[Memory] = []
    seen: set[tuple[str, str]] = set()

    # wanna-split: ignore[WS201]  # the helper is already just this collection loop
    for name in pipeline.SET_NAMES:
        for c in pipeline.load_set(name):
            grp = c.id.split("~")[0]

            for text, acc in zip(c.intents, c.accept, strict=False):
                if not acc or (grp, text) in seen:
                    continue

                seen.add((grp, text))
                f = fix(text).text

                if mode == "ask":
                    pk = base.pick(f)

                    if not (pk.ask and pk.step in acc):
                        continue

                    if pk.step is None:
                        raise RuntimeError("The picker asked to confirm but named no step.")

                    steps = [pk.step]
                else:
                    steps = list(acc)

                out += [(grp, masked(f), parse_intent(f).verb, st) for st in steps]

    return out


def memory_pool(core: Core, matcher: Flex, mode: str) -> list[Memory]:
    """Phrasings users would have confirmed, taken from the gold of the dev cases.

    Each is (group, masked phrasing, verb, step). Mode "all": every supported gold intent (an upper
    bound). Mode "ask": only those the plain matcher asks about and asks right (what a confirmation
    actually yields). The group is the original case id (typo variants share it).
    """
    out = _confirmed_phrasings(core, mode)

    return out


def _print_failures(name: str, scores: Sequence[pipeline.CaseScore]) -> None:
    """Print each distinct failing intent of the outcomes in `FAIL`, then the extra intents."""
    seen = set()

    for sc in scores:
        for k, o in enumerate(sc.outcomes):
            if o in FAIL and (sc.case.intents[k], o) not in seen:
                seen.add((sc.case.intents[k], o))
                i = sc.out.intents[min(k, len(sc.out.intents) - 1)]
                print(
                    f"    [{name}] {o}: {i.fixed!r} verb={parse_intent(i.fixed).verb!r} -> "
                    f"{sc.answers[k]} "
                    f"gold={[a.split('/')[1] for a in sc.case.accept[k]] or 'REFUSE'}"
                )

        for e in sc.extras:
            print(f"    [{name}] EXTRA {e.fixed!r} -> {e.step}")


def run_config(
    core: Core,
    cfg: dict[str, object],
    label: str,
    *,
    pool: Sequence[Memory] | None = None,
    frac: float = 1.0,
    seed: int = 0,
    sets: Sequence[str] = pipeline.SET_NAMES,
    quiet: bool = False,
) -> dict[str, Summary]:
    """Score one matcher configuration on each case set, optionally with a memory pool."""
    m = FlexPlus(core, **cfg)
    pipe = pipeline.Pipeline("rules_fuzzy", m, "fixer")
    mem = None

    if pool is not None:  # colint: ignore[API-006] - empty is not None
        rng = random.Random(seed)
        mem = [e for e in pool if rng.random() < frac]

    res = {}

    for name in sets:
        scores = []

        for c in pipeline.load_set(name):
            if mem is not None:
                grp = c.id.split("~")[0]
                m.memory = [(t, v, st) for g, t, v, st in mem if g != grp]

            scores.append(pipeline.score_case(c, pipe.run(c.text)))

        res[name] = pipeline.summarize(scores)

        if FAIL:
            _print_failures(name, scores)

    if not quiet:
        print_row(label, res)

    return res


def _summary_cells(res: dict[str, Summary]) -> list[str]:
    """Format one result cell per case set."""
    cells = []

    for name, sm in res.items():
        cells.append(
            f"{name}: ok {100 * sm['step_ok'] / sm['n_step']:.1f}"
            f"% ran {sm['wrongly_ran']}+{sm['extra_ran']} "
            f"refused {sm['wrongly_refused']} wrong {sm['wrong_step']} ask "
            f"{sm['ask_right']}/{sm['ask_wrong']}/{sm['ask_unsupported']} "
            f"p50 {sm['p50_ms']:.0f}"
        )

    return cells


def print_row(label: str, res: dict[str, Summary]) -> None:
    """Print one table row of a configuration's results."""
    cells = _summary_cells(res)

    print(f"{label:28s} | " + " | ".join(cells), flush=True)


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["auc", "run"])
    ap.add_argument("--cfg", action="append", default=[], help="name:json overrides")
    ap.add_argument("--model")
    ap.add_argument(
        "--pool",
        choices=["all", "ask"],
        help="simulate learning: confirmed phrasings of the other cases",
    )
    ap.add_argument("--fracs", type=float, nargs="+", default=[1.0])
    ap.add_argument(
        "--fail", nargs="*", default=[], help="outcomes to list, e.g. wrongly_ran wrong_step"
    )
    ap.add_argument("--seeds", type=int, default=1)
    ap.add_argument("--sets", nargs="+", default=list(pipeline.SET_NAMES))

    return ap.parse_args()


def _run_configs(args: argparse.Namespace, core: Core) -> None:
    """Run every `--cfg` override, once per pool fraction and seed."""
    for spec in args.cfg or ["base:{}"]:
        name, _, js = spec.partition(":")
        cfg = json.loads(js or "{}")
        pool = memory_pool(core, Flex(core), args.pool) if args.pool else None

        if pool is not None:
            print(f"pool {args.pool}: {len(pool)} confirmed (phrasing, step) pairs")

        for frac in args.fracs if pool is not None else [1.0]:
            for seed in range(args.seeds if pool is not None and frac < 1.0 else 1):
                tag = f"{name}" + (
                    f" pool={args.pool} f={frac} s={seed}" if pool is not None else ""
                )
                run_config(
                    core,
                    cfg,
                    f"{args.model or 'bge-small'} {tag}",
                    pool=pool,
                    frac=frac,
                    seed=seed,
                    sets=args.sets,
                )


def main() -> None:
    """Run the chosen experiment command."""
    args = _parse_args()

    FAIL.update(args.fail)
    core = Core(model=args.model)

    if args.cmd == "run":
        _run_configs(args, core)

        return

    m = Flex(core)
    t0 = time.perf_counter()

    intents = fixed_intents()
    pairs = fixed_pairs(os.path.join(os.environ.get("TEMP", "."), "bench_pairs.json"), intents)
    t1 = time.perf_counter()
    core.embedder.embed_documents(["pull up the shot list", "show the notes"] * 8)
    print(f"embed 16 short texts: {(time.perf_counter() - t1) * 1000:.0f} ms")
    auc_report(core, m.p["verb_template"], pairs, args.model or "bge-small-en-v1.5")
    print(f"{time.perf_counter() - t0:.0f}s")


if __name__ == "__main__":
    main()
