"""Score the intent simplifiers.

python -m benchmarks.splitter.simplify_report [--simplifier NAME] [--failures N]

Scores simplifier modules (simplifiers/*.py exposing simplify(intent) -> dict) against the gold in
simplify_gold*.py on four sets (clean-dev, clean-holdout, typo-dev, typo-holdout), then scores the
recorded Gemma baseline's implicit simplification (its verb) on the clean cases.
See "Simplification contract" in README.md.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from benchmarks.splitter.cases import Case


import argparse
import difflib
import importlib
import json
import pkgutil
import re
import time
from collections import Counter
from pathlib import Path

from . import simplifiers as _pkg
from . import typos
from .cases import CASES
from .cases_holdout import HOLDOUT
from .simplify_gold import (
    GOLD,
)
from .simplify_gold_builders import (
    Simple,
)
from .simplify_gold_holdout import HOLDOUT_GOLD

_WORD = re.compile(r"[A-Za-z0-9_]+(?:'[A-Za-z]+)*")
SET_ORDER = ("clean-dev", "clean-holdout", "typo-dev", "typo-holdout")
SKIPPED: dict[str, str] = {}
BASELINE = Path(__file__).resolve().parent / "baseline_cache" / "gemma4_e4b.json"


class SimplificationResult(TypedDict):
    """A simplifier's scores on one set, with its failures."""
    exact: float
    verb: float
    object: float
    value: float
    ids: float
    kept: float
    n: int
    p50: float
    errors: int
    bad: list[tuple[str, Simple, object]]


class GemmaResult(TypedDict):
    """How often the recorded Gemma verbs matched the gold."""
    total: int
    hits: int
    skipped: int
    renamed: Counter[tuple[str, str]]


def all_gold() -> dict[str, Simple]:
    """Return the dev and holdout gold together."""
    return {**GOLD, **HOLDOUT_GOLD}


def _clean(cases: list[Case]) -> list[tuple[str, Simple]]:
    gold = all_gold()
    seen: list[str] = []

    for c in cases:
        for e in c.expected or []:
            if e not in seen:
                seen.append(e)

    return [(e, gold[e]) for e in seen]


def load_sets() -> dict[str, list[tuple[str, Simple]]]:
    """Load the four (text, gold) sets."""
    return {
        "clean-dev": _clean(CASES),
        "clean-holdout": _clean(HOLDOUT),
        "typo-dev": list(typos.SIMPLE_TYPO_DEV),
        "typo-holdout": list(typos.SIMPLE_TYPO_HOLDOUT),
    }


def discover() -> dict[str, Callable[[str], object]]:
    """Import the simplifier modules, noting the skipped ones."""
    out: dict[str, Callable[[str], object]] = {}

    for info in pkgutil.iter_modules(_pkg.__path__):
        mod = importlib.import_module(f"{_pkg.__name__}.{info.name}")

        if getattr(mod, "SKIP_REASON", None):
            SKIPPED[info.name] = mod.SKIP_REASON

            continue

        if callable(getattr(mod, "simplify", None)):
            out[info.name] = mod.simplify

    return out


def as_simple(got: object) -> Simple | None:
    """Convert a simplifier's output to `Simple`, or None if malformed."""
    if isinstance(got, Simple):
        return got

    if not isinstance(got, dict):
        return None

    try:
        values = cast(dict[str, object], got)

        return Simple(
            str(values["verb"]).strip().lower(),
            " ".join(str(values.get("object", "")).split()),
            " ".join(str(values.get("value", "")).split()),
            tuple(str(i) for i in cast("Iterable[object]", values.get("ids", []))),
        )
    except (KeyError, TypeError):
        return None


def not_renamed(pred_verb: str, gold_verb: str, text: str) -> bool:
    """The predicted verb is the gold verb, a word the user typed, or a close spelling of one."""
    first = pred_verb.split(" ")[0] if pred_verb else ""

    if not first:
        return False

    if first == gold_verb.split(" ")[0]:
        return True

    typed = [w.lower() for w in _WORD.findall(text)]

    return any(first == w or difflib.SequenceMatcher(None, first, w).ratio() >= 0.75 for w in typed)


def score_pair(text: str, gold: Simple, got: object) -> dict[str, bool]:
    """Score each field of one output against the gold."""
    s = as_simple(got)

    if s is None:
        return dict.fromkeys(("exact", "verb", "object", "value", "ids", "kept"), False)

    flags = {
        "verb": s.verb == gold.verb,
        "object": s.object == gold.object,
        "value": s.value == gold.value,
        "ids": list(s.ids) == list(gold.ids),
        "kept": not_renamed(s.verb, gold.verb, text),
    }
    flags["exact"] = all(flags[k] for k in ("verb", "object", "value", "ids"))

    return flags


def run_set(
    simplify: Callable[[str], object], pairs: list[tuple[str, Simple]]
) -> SimplificationResult:
    """Run a simplifier on a set and score it."""
    rows: list[dict[str, bool]] = []
    ms: list[float] = []
    errors = 0
    bad: list[tuple[str, Simple, object]] = []

    for text, gold in pairs:
        got, t0 = None, time.perf_counter()

        try:
            got = simplify(text)
        except Exception:
            errors += 1

        ms.append((time.perf_counter() - t0) * 1000)
        flags = score_pair(text, gold, got)
        rows.append(flags)

        if not flags["exact"]:
            bad.append((text, gold, got))

    n = len(rows) or 1

    return {
        "exact": sum(r["exact"] for r in rows) / n,
        "verb": sum(r["verb"] for r in rows) / n,
        "object": sum(r["object"] for r in rows) / n,
        "value": sum(r["value"] for r in rows) / n,
        "ids": sum(r["ids"] for r in rows) / n,
        "kept": sum(r["kept"] for r in rows) / n,
        "n": len(rows),
        "p50": sorted(ms)[len(ms) // 2] if ms else 0.0,
        "errors": errors,
        "bad": bad,
    }


def gemma_verbs(cases: Sequence[Case], gold: dict[str, Simple]) -> GemmaResult | None:
    """Gemma's verb match on cases where its split count equals the expected count."""
    if not BASELINE.exists():
        return None

    rows = json.loads(BASELINE.read_text(encoding="utf-8"))["rows"]
    total = hits = skipped = 0
    renamed: Counter[tuple[str, str]] = Counter()

    for c in cases:
        row = rows.get(c.text)

        if (
            c.expected is None
            or row is None
            or row["failed"]
            or len(row["intents"]) != len(c.expected)
        ):
            skipped += 1

            continue

        for mine, exp in zip(row["intents"], c.expected, strict=False):
            want = gold[exp].verb
            n = len(want.split(" "))
            got = " ".join(w.lower() for w in _WORD.findall(mine)[:n])
            total += 1

            if got == want:
                hits += 1
            else:
                renamed[(want, got.split(" ")[0])] += 1

    return {"total": total, "hits": hits, "skipped": skipped, "renamed": renamed}


def _pct(v: float) -> str:
    return f"{v * 100:5.1f}"


def _print_scores(argv: list[str] | None) -> None:
    """Parse the command line, then score and print each simplifier on each set."""
    ap = argparse.ArgumentParser(prog="benchmarks.splitter.simplify_report")
    ap.add_argument("--simplifier", help="only this simplifier module name")
    ap.add_argument(
        "--failures", type=int, default=0, metavar="N", help="show first N misses per row"
    )
    args = ap.parse_args(argv)

    sets = load_sets()
    simplifiers = discover()

    if args.simplifier:
        simplifiers = {k: v for k, v in simplifiers.items() if k == args.simplifier}

        if not simplifiers:
            ap.error(f"no simplifier named {args.simplifier!r}")

    print("simplification (values are percent; 'kept' = verb not renamed)")
    print("sizes: " + ", ".join(f"{k} {len(v)}" for k, v in sets.items()))
    print(
        f"{'simplifier':<14}{'set':<15}{'exact':>7}{'verb':>7}{'object':>7}{'value':>7}{'ids':>7}{'kept':>7}{'p50ms':>8}{'err':>5}"
    )

    for name, fn in sorted(simplifiers.items()):
        for set_name in SET_ORDER:
            r = run_set(fn, sets[set_name])
            print(
                f"{name:<14}{set_name:<15}{_pct(r['exact']):>7}{_pct(r['verb']):>7}{_pct(r['object']):>7}"
                f"{_pct(r['value']):>7}{_pct(r['ids']):>7}{_pct(r['kept']):>7}{r['p50']:8.3f}{r['errors']:5d}"
            )

            for text, gold, got in r["bad"][: args.failures]:
                print(f"    {text!r}\n      want {gold}\n      got  {got}")


def _print_gemma_verbs() -> None:
    """Print how often the saved Gemma baseline kept the gold verb."""
    print(
        "\nGemma baseline verbs (clean cases where its split count matches; "
        "first word(s) vs gold verb)"
    )
    gold_table = all_gold()

    for label, cases in (("clean-dev", CASES), ("clean-holdout", HOLDOUT)):
        g = gemma_verbs(cases, gold_table)

        if g is None:
            print(f"  {label}: no baseline cache")

            continue

        rate = g["hits"] / g["total"] if g["total"] else 0.0
        print(
            f"  {label}: verb match {g['hits']}/{g['total']} = {_pct(rate).strip()}% "
            f"({g['skipped']} cases skipped for split count)"
        )
        by_count = sorted(g["renamed"].items(), key=lambda kv: (-kv[1], kv[0]))

        # wanna-split: ignore[WS208] # a two-line print loop
        for (want, got), n in by_count:
            print(f"    {n:3d}x  {want} -> {got or '(none)'}")


def main(argv: list[str] | None = None) -> int:
    """Print the simplifier scores and the recorded Gemma verb scores."""
    _print_scores(argv)

    # wanna-split: ignore[WS208] # a two-line print loop
    for name, why in sorted(SKIPPED.items()):
        print(f"skipped {name}: {why}")

    _print_gemma_verbs()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
