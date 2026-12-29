"""End-to-end intent matching report, tuning and verb-separation study.

    uv run python -m benchmarks.splitter.e2e.report                 # dev, near-miss, typo-dev
    tables
    uv run python -m benchmarks.splitter.e2e.report --tune [--write] # tune on dev, optionally
    rewrite _params.py
    uv run python -m benchmarks.splitter.e2e.report --verbs          # do verb embeddings
    separate verbs?
    uv run python -m benchmarks.splitter.e2e.report --failures wrongly_ran
    uv run python -m benchmarks.splitter.e2e.report --holdout        # the held-out sets (owner
    only)

Tuning only ever sees the dev sets. `--holdout` swaps in the holdout sets and refuses to tune.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence

    from .matchers._core import Core, Matcher

from . import pipeline
from .matchers import ORDER, _params, registry
from .matchers._core import get_core, parse_intent

PARAMS_FILE = Path(__file__).resolve().parent / "matchers" / "_params.py"

# default rows: (splitter, spelling, matcher)
BEFORE = ("gemma_baseline", "none", "current")

# ------------------------------------------------------------------------------ tables


Summary = dict[str, int | float]
Label = tuple[str, str, str]
Pool = list[tuple[str, tuple[str, ...], float]]

HEAD = [
    "step ok%",
    "refuse ok%",
    "wrongly ran(+extra)",
    "wrongly refused%",
    "wrong step",
    "ask r/w/u",
    "case right%",
    "p50 ms",
]

TEMPLATES = ["{}", "to {}", "the user {}s the item"]


def default_rows(
    spellers: list[str], splitters: list[str], matchers: list[str]
) -> list[tuple[str, str, str]]:
    """Build the (splitter, spelling, matcher) combinations to report by default."""
    rows = [BEFORE]

    for s in splitters:
        for m in matchers:
            if (s, "none", m) not in rows:
                rows.append((s, "none", m))

    if "fixer" in spellers:
        for s in splitters:
            if s == "gemma_baseline":
                continue

            for m in ("current", "tuned", "ngram", "flex"):
                if m in matchers:
                    rows.append((s, "fixer", m))

    return rows


def _pct(n: int | float, d: int | float) -> str:
    return "  -  " if not d else f"{100 * n / d:5.1f}"


def cells(sm: Summary | None) -> list[str]:
    """Format one row of the summary table, or `n/a` cells without a summary."""
    if sm is None:  # colint: ignore[API-006] - empty is not None
        return ["n/a"] * 8

    return [
        _pct(sm["step_ok"], sm["n_step"]),
        _pct(sm["refuse_ok"], sm["n_refuse"]),
        f"{sm['wrongly_ran']}"
        f"{'+' + str(sm['extra_ran']) if sm['extra_ran'] else ''}/{sm['n_refuse']}",
        _pct(sm["wrongly_refused"], sm["n_step"]),
        str(sm["wrong_step"]),
        f"{sm['ask_right']}/{sm['ask_wrong']}/{sm['ask_unsupported']}",
        _pct(sm["case_right"], sm["cases"]),
        f"{sm['p50_ms']:.0f}",
    ]


def print_table(title: str, rows: list[tuple[Label, Summary | None]], note: str = "") -> None:
    """Print the summary rows as an aligned table."""
    print(f"\n{title}{('  ' + note) if note else ''}")
    labels = [f"{s} | spell {'on' if sp != 'none' else 'off'} | {m}" for (s, sp, m), _ in rows]
    width = max(len(x) for x in [*labels, "splitter | spell | matcher"])
    cols = [cells(sm) for _, sm in rows]
    w = [max(len(h), *(len(c[i]) for c in cols)) for i, h in enumerate(HEAD)]
    print(
        "splitter | spell | matcher".ljust(width),
        *(h.rjust(w[i]) for i, h in enumerate(HEAD)),
        sep="  ",
    )

    for label, c in zip(labels, cols, strict=False):
        print(label.ljust(width), *(c[i].rjust(w[i]) for i in range(len(HEAD))), sep="  ")


def build_matchers(names: list[str]) -> dict[str, Matcher]:
    """Create the named matchers, exiting on an unknown name."""
    reg = registry()
    missing = [n for n in names if n not in reg]

    if missing:
        sys.exit(f"unknown matcher(s) {missing}; have {sorted(reg)}")

    return {n: reg[n]() for n in names}


def run_rows(
    rows: list[Label], sets: list[str], *, failures: str | None = None, show: int = 40
) -> None:
    """Run each combination on each case set and print tables and failures."""
    case_sets = {s: pipeline.load_set(s) for s in sets}
    matchers = build_matchers(sorted({m for _, _, m in rows}))
    results: dict[str, list[tuple[Label, Summary | None]]] = {s: [] for s in sets}
    shown: dict[tuple[str, str, str, str], list[pipeline.CaseScore]] = {}

    for splitter, spelling, mname in rows:
        pipe = pipeline.Pipeline(splitter, matchers[mname], spelling)

        for s in sets:
            scores = pipeline.run_set(pipe, case_sets[s])
            results[s].append(
                ((splitter, spelling, mname), pipeline.summarize(scores) if scores else None)
            )

            if failures and scores:
                shown[(splitter, spelling, mname, s)] = scores

    for s in sets:
        n = len(case_sets[s])
        sm = next((x for _, x in results[s] if x), None)
        note = (
            f"({n} cases, {sm['n_step'] + sm['n_refuse']} intents: "
            f"{sm['n_step']} with a step, {sm['n_refuse']} REFUSE)"
            if sm
            else ""
        )
        print_table(f"== {s}", results[s], note)

    if failures:
        print_failures(shown.items(), failures, show)


def print_failures(
    shown: Iterable[tuple[tuple[str, str, str, str], list[pipeline.CaseScore]]],
    kind: str,
    limit: int,
) -> None:
    """Print the distinct intents that ended with the `kind` outcome."""
    for (splitter, spelling, mname, s), scores in shown:
        seen, lines = set(), []

        for sc in scores:
            for k, (o, a) in enumerate(zip(sc.outcomes, sc.answers, strict=False)):
                if o != kind or (sc.case.intents[k], a) in seen:
                    continue

                seen.add((sc.case.intents[k], a))
                next((i for i in sc.out.intents if i.step == a), None)
                lines.append(
                    f"  {sc.case.intents[k]!r} -> {a}  gold={list(sc.case.accept[k]) or 'REFUSE'}"
                )

            if kind == "wrongly_ran":
                lines += [f"  EXTRA split {e.text!r} -> {e.step}" for e in sc.extras]

        if lines:
            print(
                f"\n-- {kind}: {splitter} | spell {spelling} | {mname} | {s}  ({len(lines)} unique)"
            )
            print("\n".join(lines[:limit]))

            if len(lines) > limit:
                print(f"  ... {len(lines) - limit} more")


# ------------------------------------------------------------------------------ tuning


def _unique_intents(name: str) -> dict[tuple[str, tuple[str, ...]], int]:
    """Collect the distinct (intent, accept set) pairs of one set, in order."""
    seen = {}

    for c in pipeline.load_set(name):
        for text, acc in zip(c.intents, c.accept, strict=False):
            seen[(text, acc)] = 1

    return seen


def tuning_pool() -> list[tuple[str, tuple[str, ...], float]]:
    """Unique (intent, accept set, weight) over dev, near-miss and typo-dev.

    Each set carries equal weight in total, so the many typo variants do not drown the clean cases.
    """
    pool = []

    for name in pipeline.SET_NAMES:
        seen = _unique_intents(name)

        w = 1.0 / len(seen)
        pool += [(t, a, w) for (t, a) in seen]

    return pool


def evaluate(matcher: Matcher, pool: Pool) -> tuple[float, float, float, float]:
    """Weighted totals of wrongly ran, step ok, wrongly refused and wrong step."""
    ran = ok = refused = wrong = 0.0

    for text, accept, w in pool:
        ans = matcher.pick(text).step

        if accept:
            if ans in accept:
                ok += w
            elif ans is None:
                refused += w
            else:
                wrong += w
        elif ans is not None:
            ran += w

    return ran, ok, refused, wrong


def coordinate_descent(
    cls: type[Matcher],
    base: dict[str, object],
    grid: Collection[tuple[str, Sequence[object]]],
    pool: Pool,
    floor: float,
    rounds: int = 3,
) -> tuple[dict[str, object], tuple[float, float, float]]:
    """Minimize wrongly-ran, then maximize step-correct, subject to step-correct >= floor."""
    cur = dict(base)

    def key(params: dict[str, object]) -> tuple[float, float, float]:
        ran, ok, refused, wrong = evaluate(cls(None, **params), pool)

        return (
            round(ran, 9) if ok >= floor else 99.0 + (floor - ok),
            -round(ok, 9),
            round(refused + wrong, 9),
        )

    best = key(cur)

    for _ in range(rounds):
        changed = False

        for name, values in grid:
            for v in values:
                if cur[name] == v:
                    continue

                trial = {**cur, name: v}
                k = key(trial)

                if k < best:
                    best, cur, changed = k, trial, True

        if not changed:
            break

    return cur, best


def frange(a: float, b: float, step: float) -> list[float]:
    """Numbers from `a` to `b` inclusive in steps of `step`."""
    n = round((b - a) / step)

    return [round(a + i * step, 4) for i in range(n + 1)]


def tune(write: bool, floor_share: float = 0.85) -> None:
    """Search matcher parameters on the dev intents, optionally writing them."""
    reg = registry()
    pool = tuning_pool()
    print(
        f"tuning on {len(pool)} unique dev intents (dev, near-miss, typo-dev; equal weight per set)"
    )
    cur = reg["current"]()
    ran0, ok0, _ref0, _wrong0 = evaluate(cur, pool)
    floor = floor_share * ok0
    print(
        f"current: wrongly ran {ran0:.3f}, step ok {ok0:.3f}"
        f" (weighted, max 3.0 total); floor {floor:.3f}"
    )

    verb_grid: dict[str, Sequence[object]] = {
        "verb_template": TEMPLATES,
        "tau_verb_action": frange(0.70, 0.97, 0.01),
        "tau_verb_look": frange(0.65, 0.97, 0.01),
    }
    p_verb, k = coordinate_descent(
        reg["verb_gate"], dict(_params.VERB_GATE), verb_grid.items(), pool, floor
    )
    print("verb_gate", {n: p_verb[n] for n in verb_grid}, k)
    p_obj, k = coordinate_descent(
        reg["object_gate"],
        {**p_verb, "tau_obj": 0.70},
        {"tau_obj": frange(0.55, 0.95, 0.01)}.items(),
        pool,
        floor,
    )
    print("object_gate", {"tau_obj": p_obj["tau_obj"]}, k)
    retr_grid: dict[str, Sequence[object]] = {
        "min_keyword": [0.8, 1.2, 1.6, 2.0, 3.0],
        "min_coverage": [0.5, 0.67, 0.8, 1.0],
        "min_meaning": [0.66, 0.70, 0.72, 0.74, 0.76, 0.78, 0.80, 0.85],
        "w_meaning": [0.0, 0.25, 0.5, 1.0, 2.0, 4.0],
    }
    base = {**p_obj, "w_keyword": 1.0, "w_meaning": 1.0}
    grid = {**retr_grid, **verb_grid, "tau_obj": frange(0.55, 0.95, 0.01)}
    p_tuned, k = coordinate_descent(reg["tuned"], base, grid.items(), pool, floor, rounds=4)
    print("tuned", p_tuned, k)
    ng = {**p_tuned, "min_ngram": 0.5}
    p_ng, k = coordinate_descent(
        reg["ngram"],
        ng,
        {
            "min_ngram": [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.1],
            "w_meaning": [0.0, 0.25, 0.5, 1.0, 2.0],
            "min_meaning": retr_grid["min_meaning"],
            "tau_obj": grid["tau_obj"],
            "tau_verb_action": verb_grid["tau_verb_action"],
            "tau_verb_look": verb_grid["tau_verb_look"],
        }.items(),
        pool,
        floor,
    )
    print("ngram", p_ng, k)
    ph = {**p_tuned, "min_phrase": 0.80}
    p_ph, k = coordinate_descent(
        reg["phrase"],
        ph,
        {
            "min_phrase": frange(0.70, 0.95, 0.01),
            "tau_obj": grid["tau_obj"],
            "tau_verb_action": verb_grid["tau_verb_action"],
            "tau_verb_look": verb_grid["tau_verb_look"],
        }.items(),
        pool,
        floor,
    )
    print("phrase", p_ph, k)

    if write:

        def fmt(items: Iterable[tuple[str, object]]) -> str:
            return "{" + ", ".join(f"{k!r}: {v!r}" for k, v in items) + "}"

        {
            k: p_tuned[k]
            for k in (
                "min_keyword",
                "min_coverage",
                "min_meaning",
                "meaning_floor",
                "w_keyword",
                "w_meaning",
            )
        }
        text = (
            '"""Parameter sets of the matchers. Regenerated by `report --tune '
            '--write`; edit by hand at your peril."""\n'
        )
        text += f"RETRIEVAL = {fmt(_params.RETRIEVAL.items())}  # clewkit's defaults\n"
        text += f"VERB_GATE = {fmt(p_verb.items())}\n"
        text += f"OBJECT_GATE = {fmt(p_obj.items())}\n"
        text += f"TUNED = {fmt(p_tuned.items())}\n"
        text += f"NGRAM = {fmt(p_ng.items())}\n"
        text += f"PHRASE = {fmt(p_ph.items())}\n"
        PARAMS_FILE.write_text(text, encoding="utf-8")
        print(f"wrote {PARAMS_FILE}")


# ------------------------------------------------------------------------------ verb separation


def _compare_templates() -> Core:
    """Print how well each template separates the verb pairs, and return the loaded core."""
    # NOTE: `numpy` is slow to load; only this code path needs it.
    import numpy as np

    core = get_core()
    step_verb = {s.ref: s.verb for s in core.steps}
    sets = [c for n in ("dev", "near-miss") for c in pipeline.load_set(n)]
    accepted_verbs, pairs_ok, refuse_intents = set(), set(), []

    for c in sets:
        for text, acc in zip(c.intents, c.accept, strict=False):
            v = parse_intent(text).verb

            if acc:
                accepted_verbs.add(v)
                pairs_ok |= {(v, step_verb[a]) for a in acc}
            else:
                refuse_intents.append((text, v))

    current = registry()["current"]()
    bad = set()

    for text, v in refuse_intents:
        if v.split()[0] in {a.split()[0] for a in accepted_verbs}:
            continue

        for step, _ in core.candidates(text, current.p):
            bad.add((v, step.verb))

    pairs_ok = {p for p in pairs_ok if p[0] != p[1]}
    bad = {p for p in bad if p not in pairs_ok}
    print(f"compatible pairs {len(pairs_ok)} (different words), incompatible pairs {len(bad)}")
    print("unsupported verbs seen:", ", ".join(sorted({v for v, _ in bad})))

    for tpl in TEMPLATES:
        ok = np.array([core.cos(tpl.format(a), tpl.format(b)) for a, b in sorted(pairs_ok)])
        no = np.array([core.cos(tpl.format(a), tpl.format(b)) for a, b in sorted(bad)])
        auc = float(np.mean([(x > y) + 0.5 * (x == y) for x in ok for y in no]))
        best = max(
            ((float(np.mean(np.r_[ok >= t, no < t])), t) for t in np.r_[ok, no]), key=lambda x: x[0]
        )
        print(
            f"\ntemplate {tpl!r}: compatible mean {ok.mean():.2f} "
            f"(min {ok.min():.2f}), incompatible mean {no.mean():.2f} "
            f"(max {no.max():.2f}); AUC {auc:.2f}; best single threshold "
            f"{best[1]:.2f} -> {100 * best[0]:.0f}% of pairs right"
        )

    return core


def _print_examples(core: Core) -> None:
    """Print the similarity of hand-picked compatible and incompatible verbs."""
    tpl = "to {}"
    print(f"\nexamples with template {tpl!r}")

    for a, bs in (
        ("choose", ["select", "pick"]),
        ("select", ["choose", "pick"]),
        ("pick", ["choose", "click"]),
        ("open", ["click", "select"]),
        ("show", ["look at"]),
        ("read", ["look at"]),
        ("check", ["look at"]),
        ("open", ["look at"]),
        ("bring up", ["click", "open"]),
    ):
        print(
            f"  compatible   {a:9}",
            "  ".join(f"{b}: {core.cos(tpl.format(a), tpl.format(b)):.2f}" for b in bs),
        )

    steps = ["choose", "select", "pick", "open", "click", "look at"]

    for a in ("archive", "delete", "close", "print", "rename", "export", "sort", "compare"):
        print(
            f"  incompatible {a:9}",
            "  ".join(f"{b}: {core.cos(tpl.format(a), tpl.format(b)):.2f}" for b in steps),
        )


def verb_study(show: int = 6) -> None:
    """Do embeddings of verbs separate compatible from incompatible intent/step verb pairs?

    Compatible pairs: (intent verb, verb of each gold-accepted step), from dev gold.
    Incompatible pairs: intents whose verb never appears in any gold-accepted intent (delete,
    archive, print, ...) against the verb of every step the unfiltered retrieval would take.
    """
    core = _compare_templates()
    _print_examples(core)


# ------------------------------------------------------------------------------ main


def _selected_rows(args: argparse.Namespace) -> list[tuple[str, str, str]]:
    """List the table rows the command line asks for."""
    # wanna-split: ignore[WS201] # the helper is already just this selection
    matchers = args.matchers or ORDER
    spellers = args.spelling or pipeline.available_spellers()
    rows = default_rows(spellers, args.splitters, matchers)

    if args.spelling and "none" not in args.spelling:
        rows = [r for r in rows if r[1] != "none" or r == BEFORE]

    return rows


def main(argv: Sequence[str] | None = None) -> int:
    """Run the report, tuning or verb study from the command line."""
    ap = argparse.ArgumentParser(
        prog="benchmarks.splitter.e2e.report",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "--holdout", action="store_true", help="score the holdout sets instead of the dev sets"
    )
    ap.add_argument("--sets", nargs="+", help="set names (default: dev near-miss typo-dev)")
    ap.add_argument(
        "--splitters", nargs="+", default=["gemma_baseline", "rules"], help="splitter module names"
    )
    ap.add_argument("--matchers", nargs="+", default=None, help=f"default: {' '.join(ORDER)}")
    ap.add_argument(
        "--spelling",
        nargs="+",
        choices=sorted(pipeline.SPELLERS),
        help="only these spelling options",
    )
    ap.add_argument(
        "--failures",
        choices=["wrongly_ran", "wrongly_refused", "wrong_step"],
        help="list these cases",
    )
    ap.add_argument("--tune", action="store_true", help="tune thresholds on the dev sets")
    ap.add_argument(
        "--floor",
        type=float,
        default=0.85,
        help="with --tune: keep at least this share of untouched retrieval's step-correct",
    )
    ap.add_argument("--write", action="store_true", help="with --tune: rewrite matchers/_params.py")
    ap.add_argument("--verbs", action="store_true", help="verb-embedding separation study")
    args = ap.parse_args(argv)

    if args.tune:
        if args.holdout:
            ap.error("--tune never runs on holdout")

        tune(args.write, args.floor)

        return 0

    if args.verbs:
        verb_study()

        return 0

    sets = args.sets or list(pipeline.HOLDOUT_SET_NAMES if args.holdout else pipeline.SET_NAMES)
    rows = _selected_rows(args)

    run_rows(rows, sets, failures=args.failures)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
