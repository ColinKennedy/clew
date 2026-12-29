"""Compare every splitter against the recorded Gemma baseline, case by case.

Exact wording is unfair to the baseline, which was built to rewrite requests into menu
labels. So this also scores a looser "intent kept" check: the right number of intents,
each one keeps the user's first word (the verb) and every identifier, and unclear
requests return None.

    uv run python -m benchmarks.splitter.compare [--set NAME] [--holdout] [--list N]
"""

from __future__ import annotations

import argparse

from . import harness
from .typos import level_of

BASELINE = "gemma_baseline"


def intent_kept(r: harness.Result) -> bool:
    """Tell whether a result has the expected intents and kept their IDs."""
    if r.error or not harness.valid_shape(r.got):
        return False

    exp, got = r.case.expected, r.got

    if exp is None or got is None:
        return exp is None and got is None

    if len(exp) != len(got):
        return False

    for e, g in zip(exp, got, strict=True):
        ew, gw = harness.words(e), harness.words(g)

        if ew and (not gw or ew[0] != gw[0]):
            return False

    return harness.ids_kept(r) is not False


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    p = argparse.ArgumentParser()
    p.add_argument(
        "--set",
        dest="set_name",
        choices=harness.SET_NAMES,
        default=None,
        help="case set to compare on (default dev)",
    )
    p.add_argument("--holdout", action="store_true", help="alias for --set holdout")
    p.add_argument(
        "--require-all",
        action="store_true",
        help=(
            "skip a splitter that lacks answers for some cases, instead of scoring "
            "on the common subset"
        ),
    )
    p.add_argument("--list", type=int, default=8, help="cases to list per win/loss group")

    return p.parse_args()


def _tier_cells(rs: list[harness.Result]) -> list[str]:
    """Format the kept rate of each tier 0-4, or a dash for a tier without cases."""
    tiers = []

    for t in range(5):
        sub = [r for r in rs if r.case.tier == t]
        tiers.append(f"{100 * sum(map(intent_kept, sub)) / len(sub):5.1f}" if sub else "  -  ")

    return tiers


def _print_summary(results: dict[str, list[harness.Result]]) -> None:
    """Print each splitter's exact and kept rates, overall and by tier."""
    print(f"{'splitter':16} {'exact':>6} {'kept':>6}  kept by tier 0-4")

    # wanna-split: ignore[WS208]  # the helper is already just this table
    for name, rs in results.items():
        tiers = _tier_cells(rs)
        exact = 100 * sum(map(harness.is_exact, rs)) / len(rs)
        kept = 100 * sum(map(intent_kept, rs)) / len(rs)
        print(f"{name:16} {exact:6.1f} {kept:6.1f}  {' '.join(tiers)}")


def main() -> None:
    """Run every splitter on a case set and compare each with the baseline."""
    args = _parse_args()

    set_name = args.set_name or ("holdout" if args.holdout else "dev")
    cases = harness.load_cases(set_name)
    levels = harness.level_order(cases)
    found = harness.discover()
    results, unanswered, missing = {}, {}, {}

    for name, fn in sorted(found.items()):
        rs = harness.run(fn, cases)
        results[name] = rs

        if harness.no_answers(rs):
            missing[name] = {
                i for i, r in enumerate(rs) if r.error and r.error.startswith("KeyError")
            }

    if args.require_all:
        for name in missing:  # recorded splitter without this set's texts
            unanswered[name] = len(missing[name])
            del results[name]

        print(f"{set_name}: {len(cases)} cases")
    else:
        drop = set().union(*missing.values()) if missing else set()
        keep = [i for i in range(len(cases)) if i not in drop]

        if not keep:
            for name in missing:
                unanswered[name] = len(missing[name])
                del results[name]

            keep = list(range(len(cases)))

        if len(keep) < len(cases):
            print(f"scored on {len(keep)} of {len(cases)} cases (baseline recorded subset)")
            results = {n: [rs[i] for i in keep] for n, rs in results.items()}
            cases = [cases[i] for i in keep]
            levels = harness.level_order(cases)

        print(f"{set_name}: {len(cases)} cases")

    base = results.get(BASELINE)
    _print_summary(results)

    if levels:
        print(
            "\nkept by level (n: "
            + ", ".join(f"{lv}={sum(1 for c in cases if level_of(c.id) == lv)}" for lv in levels)
            + ")"
        )
        print(f"{'splitter':16} " + " ".join(f"{lv[:14]:>14}" for lv in levels))

        for name, rs in results.items():
            groups = harness.by_level(rs)
            cells = []

            for lv in levels:
                sub = groups.get(lv, [])
                cells.append(
                    f"{100 * sum(map(intent_kept, sub)) / len(sub):14.1f}" if sub else f"{'-':>14}"
                )

            print(f"{name:16} " + " ".join(cells))

    for name, why in harness.SKIPPED.items():
        print(f"{name:16} skipped: {why}")

    for name, n in unanswered.items():
        print(
            f"{name:16} skipped for set {set_name}: no "
            f"recorded answer for {n} of {len(cases)} cases"
        )

    if base is None:
        return

    for name, rs in results.items():
        if name == BASELINE:
            continue

        wins = [
            (r, b) for r, b in zip(rs, base, strict=True) if intent_kept(r) and not intent_kept(b)
        ]
        losses = [
            (r, b) for r, b in zip(rs, base, strict=True) if intent_kept(b) and not intent_kept(r)
        ]
        print(f"\n{name} vs baseline: better on {len(wins)}, worse on {len(losses)}")

        for label, group in (("better", wins), ("worse", losses)):
            for r, b in group[: args.list]:
                print(f"  [{label}] {r.case.id}: {r.case.text!r}")
                print(
                    f"      expected {r.case.expected}\n      "
                    f"{name}: {r.got}\n      baseline: {b.got}"
                )


if __name__ == "__main__":
    main()
