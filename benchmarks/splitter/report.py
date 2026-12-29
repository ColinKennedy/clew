"""Score the intent splitters.

python -m benchmarks.splitter.report [--set NAME] [--holdout] [--splitter NAME] [--failures N]
"""

from __future__ import annotations

import argparse

from . import harness
from .typos import level_of as harness_level


def _p(v: float | None) -> str:
    return "  -  " if v is None else f"{v * 100:5.1f}"


def main(argv: list[str] | None=None) -> int:
    """Score the splitters on a case set and print the results."""
    ap = argparse.ArgumentParser(prog="benchmarks.splitter.report")
    ap.add_argument(
        "--set",
        dest="set_name",
        choices=harness.SET_NAMES,
        default=None,
        help="case set to score (default dev)",
    )
    ap.add_argument("--holdout", action="store_true", help="alias for --set holdout")
    ap.add_argument("--splitter", help="only this splitter module name")
    ap.add_argument(
        "--failures", type=int, default=0, metavar="N", help="show first N failures per splitter"
    )
    args = ap.parse_args(argv)

    set_name = args.set_name or ("holdout" if args.holdout else "dev")
    cases = harness.load_cases(set_name)
    levels = harness.level_order(cases)
    splitters = harness.discover()

    if args.splitter:
        splitters = {k: v for k, v in splitters.items() if k == args.splitter}

        if not splitters:
            ap.error(f"no splitter named {args.splitter!r}")

    print(f"{set_name} set: {len(cases)} cases (values are percent)")
    print(
        f"{'splitter':<14}{'t0':>6}{'t1':>6}{'t2':>6}{'t3':>6}{'t4':>6}{'exact':>7}{'words':>7}{'ids':>6}{'det':>6}{'p50ms':>8}"
    )
    all_results = {}
    skipped = {}

    for name, fn in sorted(splitters.items()):
        results = harness.run(fn, cases)

        if harness.no_answers(results):
            skipped[name] = harness.no_answers(results)

            continue

        all_results[name] = results
        s = harness.score(results)
        tiers = "".join(f"{_p(s[t]['exact']):>6}" if t in s else f"{'-':>6}" for t in range(5))
        tot = s["total"]
        print(
            f"{name:<14}{tiers}{_p(tot['exact']):>7}{_p(tot['words']):>7}{_p(tot['ids']):>6}"
            f"{_p(tot['deterministic']):>6}{tot['p50_ms']:>8.3f}"
        )

    for name, n in skipped.items():
        print(f"{name:<14} skipped: no recorded answer for {n} of {len(cases)} cases in this set")

    if levels:
        print(
            "\nexact by level (percent), n per level: "
            + ", ".join(
                f"{lv}={sum(1 for c in cases if harness_level(c.id) == lv)}" for lv in levels
            )
        )
        print(f"{'splitter':<14}" + "".join(f"{lv[:14]:>16}" for lv in levels))

        for name, results in all_results.items():
            groups = harness.by_level(results)
            print(
                f"{name:<14}"
                + "".join(
                    f"{_p(harness._rate([harness.is_exact(r) for r in groups.get(lv, [])])):>16}"
                    for lv in levels
                )
            )

    if args.failures:
        for name, results in all_results.items():
            print(f"\n== {name}: first {args.failures} failures ==")

            for f in harness.failures(results, args.failures):
                print(
                    f"[{f['id']}] input:    {f['input']!r}\n        expected: "
                    f"{f['expected']!r}\n        got:      {f['got']!r}"
                )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
