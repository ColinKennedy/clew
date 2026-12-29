"""Score the spelling fixer against the typo generator's own record of what it damaged (no AI).

    uv run --with wordfreq python -m benchmarks.splitter.spelling.report [--failures] [--holdout]

Gold is free: every damaged word's original comes from replaying typos.py's damage (the same
approach as `typos.carry_simple_gold`). Per damaged word the outcome is one of
  fixed      the fixer's output for that word equals the original
  benign     only the case was damaged and the word was left alone
  ambiguous  left alone and flagged (ambiguous / suspect_id)
  missed     damaged, left alone, not flagged
  wrong      changed to something other than the original
Undamaged words that the fixer changes are `wrong` too (reported separately as "undamaged").
Clean CASES: any change is a false fix. TYPO_HOLDOUT is only touched with --holdout.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from ..cases import Case
    from ..typos import Doc


import argparse
import random
import re
import time
from collections import defaultdict

from .. import typos
from ..cases import CASES
from ..typos import level_of, make_id_typos, make_variants, parse
from .fixer import Fixed, Fixer

_TOKEN = re.compile(r"[A-Za-z0-9_]+(?:'[A-Za-z]+)*")

_FIXER: Fixer | None = None

Region = tuple[int, int, str, str, bool]


class Tally:
    """Counts and failure examples for one difficulty level."""
    FIELDS = (
        "damaged",
        "fixed",
        "benign",
        "ambiguous",
        "missed",
        "wrong",
        "undamaged",
        "undamaged_changed",
        "punct",
        "punct_restored",
        "texts",
    )

    def __init__(self) -> None:
        """Start with empty counts."""
        self.n: defaultdict[str, int] = defaultdict(int)
        self.wrong: list[str] = []
        self.missed: list[str] = []
        self.realword: list[str] = []
        self.ambiguous: list[str] = []


def _region_result(text: str, fixed: Fixed, s: int, e: int) -> tuple[str, bool]:
    res, pos, cross = [], s, False

    for a, b, _, new in fixed.changes:
        if b <= s or a >= e:
            continue

        if a < s or b > e:
            cross = True

        res.append(text[pos : max(a, s)])
        res.append(new)
        pos = min(b, e)

    res.append(text[pos:e])

    return "".join(res), cross


def _flag_in(fixed: Fixed, s: int, e: int) -> list[tuple[int, int, str, str, tuple[str, ...]]]:
    return [f for f in fixed.flags if f[1] > s and f[0] < e]


def _score_text(
    tally: Tally,
    case_id: str,
    clean: str | None,
    damaged: str,
    regions: Sequence[Region],
    fixed: Fixed,
) -> None:
    """Return every region of the damaged text.

    Regions are (start, end, original, kind) with kind 'word' or 'gap'.
    """
    tally.n["texts"] += 1

    for s, e, original, kind, was_damaged in regions:
        got, cross = _region_result(damaged, fixed, s, e)
        before = damaged[s:e]

        if kind == "gap":
            if was_damaged:
                tally.n["punct"] += 1
                tally.n["punct_restored"] += got == original
            elif got != before:
                tally.n["undamaged_changed"] += 1
                tally.wrong.append(f"{case_id}: punctuation {before!r} -> {got!r} in {damaged!r}")

            continue

        if not was_damaged:
            tally.n["undamaged"] += 1

            if got != before or cross:
                tally.n["undamaged_changed"] += 1
                tally.wrong.append(f"{case_id}: undamaged {before!r} -> {got!r} in {damaged!r}")

            continue

        tally.n["damaged"] += 1
        flags = _flag_in(fixed, s, e)

        if got == before and not cross:
            if before.lower() == original.lower():
                tally.n["benign"] += 1
            elif flags:
                tally.n["ambiguous"] += 1
                tally.ambiguous.append(
                    f"{case_id}: {before!r} (was {original!r}) {flags[0][3]} {list(flags[0][4])}"
                )
            elif _FIXER and before.isalpha() and _FIXER.is_real(before.lower()):
                tally.n["realword"] += 1  # the damage produced another real word: nothing to detect
                tally.realword.append(f"{case_id}: {before!r} (was {original!r})")
            else:
                tally.n["missed"] += 1
                tally.missed.append(f"{case_id}: {before!r} (was {original!r}) in {damaged!r}")
        elif got.lower() == original.lower() and not cross:
            tally.n["fixed"] += 1
        else:
            tally.n["wrong"] += 1
            tally.wrong.append(
                f"{case_id}: {before!r} (was {original!r}) -> {got!r} in {damaged!r}"
            )


def _regions_from_replay(doc: Doc, out: list[str]) -> list[Region]:
    """Regions of the damaged text with the original each came from."""
    regions: list[Region] = []
    pos, k = 0, 0
    pieces = doc.pieces

    while k < len(pieces):
        p, o = pieces[k], out[k]

        if p.word and o == "" and k > 0:  # swallowed by a merge
            k += 1

            continue

        merge = (
            p.word
            and k + 2 < len(pieces)
            and out[k + 1] == ""
            and out[k + 2] == ""
            and pieces[k + 1].text == " "
        )

        if merge:
            original = p.text + " " + pieces[k + 2].text
            regions.append((pos, pos + len(o), original, "word", True))
            pos += len(o)
            k += 3

            continue

        if o:
            kind = "word" if p.word else "gap"
            regions.append((pos, pos + len(o), p.text, kind, o != p.text))

        pos += len(o)
        k += 1

    return regions


def _replay(
    originals: Sequence[Case], variants: Sequence[Case], seed: int
) -> Iterator[tuple[Case, list[Region] | None]]:
    by_id = {c.id: c for c in originals}
    docs = {}

    for v in variants:
        orig = by_id[v.id.split("~")[0]]

        if orig.id not in docs:
            docs[orig.id] = parse(orig)

        doc = docs[orig.id]

        if doc is None:
            raise RuntimeError("No document for the case.")

        level = level_of(v.id)
        out = None

        for attempt in range(200):
            got, pieces = typos._replay_damage(
                doc, level, random.Random(f"{seed}|{orig.id}|{level}|{attempt}")
            )

            if got is not None and got[0] == v.text and got[1] == v.expected:
                out = pieces

                break

        if out is None:
            yield v, None
        else:
            yield v, _regions_from_replay(doc, out)


def _id_regions(clean: str, damaged: str) -> list[Region] | None:
    a = list(_TOKEN.finditer(clean))
    b = list(_TOKEN.finditer(damaged))

    if len(a) != len(b):
        return None

    return [
        (y.start(), y.end(), x.group(), "word", x.group() != y.group())
        for x, y in zip(a, b, strict=False)
    ]


def run(
    fixer: Fixer, originals: Sequence[Case], variants: Sequence[Case], seed: int, ids: bool = False
) -> tuple[dict[str, Tally], float, int, int]:
    """Run the fixer on the variants and tally results per level."""
    tallies: dict[str, Tally] = defaultdict(Tally)
    elapsed, calls, skipped = 0.0, 0, 0

    if ids:
        by_id = {c.id: c for c in originals}
        work: Iterator[tuple[Case, list[Region] | None]] = (
            (v, _id_regions(by_id[v.id.split("~")[0]].text, v.text)) for v in variants
        )
    else:
        work = _replay(originals, variants, seed)

    for v, regions in work:
        if regions is None:
            skipped += 1

            continue

        t0 = time.perf_counter()
        fixed = fixer.fix(v.text)
        elapsed += time.perf_counter() - t0
        calls += 1

        for key in (level_of(v.id), "all"):
            _score_text(tallies[key], v.id, None, v.text, regions, fixed)

    return tallies, elapsed, calls, skipped


def _pct(a: int, b: int) -> str:
    return f"{100 * a / b:5.1f}%" if b else "   -  "


def _print_levels(tallies: Mapping[str, Tally]) -> None:
    """Print one table row for each damage level that was measured."""
    order = [lv for lv in (*typos.LEVELS, "id", "all") if lv in tallies]

    # wanna-split: ignore[WS208] # the helper is already just this table
    for lv in order:
        n = tallies[lv].n
        wrong = n["wrong"] + n["undamaged_changed"]
        print(
            f"{lv:8}{n['damaged']:8}{n['fixed']:8} "
            f"{_pct(n['fixed'], n['damaged'])}{n['benign']:8}{n['ambiguous']:8}"
            f"{n['realword']:8}{n['missed']:8}{n['wrong']:7}{n['undamaged']:8}{n['undamaged_changed']:10}"
            f"{_pct(wrong, n['damaged']):>10}{n['punct_restored']:6}/{n['punct']:<5}"
        )


def _print_words(tallies: Mapping[str, Tally], *, verbose: bool) -> None:
    """List the wrong changes, and with `verbose` the other unfixed words."""
    t = tallies["all"]
    print(f"WRONG changes ({len(t.wrong)}):")

    for line in t.wrong:
        print("  ", line)

    if verbose:
        print(f"REAL-WORD ({len(t.realword)}):")

        for line in t.realword:
            print("  ", line)

        print(f"MISSED ({len(t.missed)}):")

        for line in t.missed:
            print("  ", line)

        print(f"AMBIGUOUS/FLAGGED ({len(t.ambiguous)}):")

        for line in t.ambiguous:
            print("  ", line)


def show(
    name: str, tallies: dict[str, Tally], elapsed: float, calls: int, skipped: int, verbose: bool
) -> None:
    """Print the tallies of one variant set."""
    print(
        f"\n== {name}: {calls} texts ({skipped} not replayable),"
        f" {1000 * elapsed / max(calls, 1):.2f} ms/text"
    )
    head = (
        f"{'level':8}{'damaged':>8}{'fixed':>16}{'benign':>8}{'ambig.':>8}{'realwd':>8}"
        f"{'missed':>8}{'wrong':>7}{'undam.':>8}{'undam.chg':>10}{'wrong/dmg':>10}{'punct ok':>12}"
    )
    print(head)
    _print_levels(tallies)

    _print_words(tallies, verbose=verbose)


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--failures", action="store_true", help="also list missed and flagged words")
    ap.add_argument(
        "--holdout", action="store_true", help="score TYPO_HOLDOUT as well (do not tune on it)"
    )

    return ap.parse_args()


def main() -> None:
    """Build the fixer and score it on the typo sets."""
    args = _parse_args()

    t0 = time.perf_counter()
    global _FIXER
    fixer = _FIXER = Fixer()
    print(
        f"fixer built in {time.perf_counter() - t0:.2f}s: {len(fixer.library)} library/name words, "
        f"{len(fixer.ids)} known ids, {len(fixer._pool_b.words)} common words"
    )

    typo_dev = make_variants(
        CASES, seed=1, per_case=10
    )  # = cases_typos.TYPO_DEV, without loading the holdout
    id_typos = make_id_typos(CASES, seed=3)  # = cases_typos.ID_TYPOS
    show("TYPO_DEV", *run(fixer, CASES, typo_dev, 1), args.failures)
    show("ID_TYPOS", *run(fixer, CASES, id_typos, 3, ids=True), args.failures)

    false = []

    for c in CASES:
        r = fixer.fix(c.text)

        if r.changes:
            false.append(f"{c.id}: {c.text!r} -> {r.text!r}")

    print(f"\n== clean CASES: {len(CASES)} texts, false fixes: {len(false)}")

    for line in false:
        print("  ", line)

    if args.holdout:
        # NOTE: held-out data is loaded only on request, so development runs never see it.
        from ..cases_holdout import HOLDOUT

        variants = make_variants(HOLDOUT, seed=2, per_case=10)  # = TYPO_HOLDOUT
        show("TYPO_HOLDOUT", *run(fixer, HOLDOUT, variants, 2), args.failures)
        false = [
            f"{c.id}: {c.text!r} -> {fixer.fix(c.text).text!r}"
            for c in HOLDOUT
            if fixer.fix(c.text).changes
        ]
        print(f"\n== clean HOLDOUT: {len(HOLDOUT)} texts, false fixes: {len(false)}")

        for line in false:
            print("  ", line)


if __name__ == "__main__":
    main()
