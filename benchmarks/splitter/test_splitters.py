"""Sanity checks for the case files, typo generators, splitters and scorers."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from benchmarks.splitter.cases import Case
    from benchmarks.splitter.simplify_gold_builders import (
        Simple,
    )

import random
import re
import unittest

from . import harness, typos
from . import simplify_report as sr
from .cases import CASES
from .cases_holdout import HOLDOUT
from .cases_typos import ID_TYPOS, SCRAMBLE_DEV, SCRAMBLE_HOLDOUT, TYPO_DEV, TYPO_HOLDOUT, level_of
from .simplify_gold import GOLD
from .simplify_report import not_renamed
from .typos import SIMPLE_TYPO_DEV, SIMPLE_TYPO_HOLDOUT, carry_simple_gold

ALL = CASES + HOLDOUT
GENERATED = TYPO_DEV + TYPO_HOLDOUT + ID_TYPOS + SCRAMBLE_DEV + SCRAMBLE_HOLDOUT
EVERYTHING = ALL + GENERATED
ORIGINALS = {c.id: c for c in ALL}


class CaseFileSanity(unittest.TestCase):
    """The case files are well formed."""
    def test_unique_ids(self) -> None:
        """Ensure each benchmark case can be addressed independently."""
        ids = [c.id for c in EVERYTHING]
        self.assertEqual(len(ids), len(set(ids)))

    def test_tiers_and_none_rule(self) -> None:
        """Enforce tier-specific expectations for unsplittable requests."""
        for c in EVERYTHING:
            with self.subTest(c.id):
                self.assertIn(c.tier, range(5))

                if c.tier == 4:
                    self.assertIsNone(c.expected)
                else:
                    self.assertIsInstance(c.expected, list)

    def test_expected_words_come_from_input(self) -> None:
        """Prevent expected splits from introducing words absent from the request."""
        for c in EVERYTHING:
            if c.expected is None:
                continue

            allowed = set(harness.words(c.text))

            for intent in c.expected:
                with self.subTest(c.id, intent=intent):
                    self.assertTrue(intent.strip())
                    self.assertTrue(set(harness.words(intent)) <= allowed)

    def test_sizes(self) -> None:
        """Maintain minimum sample sizes across clean and damaged datasets."""
        self.assertGreaterEqual(len(CASES), 160)
        self.assertGreaterEqual(len(HOLDOUT), 70)
        self.assertGreaterEqual(len(TYPO_DEV), 1000)
        self.assertGreaterEqual(len(TYPO_HOLDOUT), 500)
        self.assertGreaterEqual(len(ID_TYPOS), 40)
        self.assertGreaterEqual(len(SCRAMBLE_DEV), 300)
        self.assertGreaterEqual(len(SCRAMBLE_HOLDOUT), 120)


class TypoSets(unittest.TestCase):
    """The generated typo sets are well formed."""
    def test_level_in_id(self) -> None:
        """Keep the case identifier consistent with its difficulty level."""
        for cases, levels in (
            (TYPO_DEV, typos.LEVELS),
            (TYPO_HOLDOUT, typos.LEVELS),
            (ID_TYPOS, ("id",)),
            (SCRAMBLE_DEV, typos.SCRAMBLE_LEVELS),
            (SCRAMBLE_HOLDOUT, typos.SCRAMBLE_LEVELS),
        ):
            for c in cases:
                with self.subTest(c.id):
                    self.assertIn(level_of(c.id), levels)
                    self.assertIn(c.id.split("~")[0], ORIGINALS)

        self.assertEqual(level_of(CASES[0].id), "")

    def test_tier4_stays_none_and_others_keep_shape(self) -> None:
        """Preserve the original split structure and refusal labels after mutation."""
        for c in GENERATED:
            orig = ORIGINALS[c.id.split("~")[0]]

            with self.subTest(c.id):
                self.assertEqual(c.tier, orig.tier)
                self.assertEqual(c.expected is None, orig.expected is None)

                if orig.expected is not None:
                    assert c.expected is not None
                    self.assertLessEqual(len(c.expected), len(orig.expected))

                    if c.expected:
                        self.assertTrue(all(s.strip() for s in c.expected))

    def test_variants_differ_from_original(self) -> None:
        """Require generated variants to exercise genuinely different inputs."""
        for c in GENERATED:
            with self.subTest(c.id):
                self.assertNotEqual(c.text, ORIGINALS[c.id.split("~")[0]].text)

    def test_identifiers_never_damaged_in_main_sets(self) -> None:
        """Protect identifiers during ordinary typo generation."""
        kinds = re.compile(r"[A-Za-z]+_[A-Za-z0-9_]+|\bsh\d+\b|\bv\d+\b|\bORBIT\b|\bNOVA\b|\bPDF\b")

        for c in TYPO_DEV + TYPO_HOLDOUT + SCRAMBLE_DEV + SCRAMBLE_HOLDOUT:
            orig = ORIGINALS[c.id.split("~")[0]]

            with self.subTest(c.id):
                for ident in kinds.findall(orig.text):
                    self.assertIn(ident, c.text)

                for phrase in ("pending review", "in progress"):
                    if phrase in orig.text.lower():
                        self.assertIn(phrase, c.text.lower())

    def test_id_typos_damage_only_identifiers(self) -> None:
        """Limit identifier-specific mutations to the identifiers themselves."""
        for c in ID_TYPOS:
            orig = ORIGINALS[c.id.split("~")[0]]

            with self.subTest(c.id):
                before, after = orig.text.split(), c.text.split()
                self.assertEqual(len(before), len(after))
                changed = [(a, b) for a, b in zip(before, after, strict=False) if a != b]
                self.assertEqual(len(changed), 1)
                self.assertTrue(
                    any(ch.isdigit() or ch == "_" or ch.isupper() for ch in changed[0][0])
                )

    def test_generation_is_deterministic(self) -> None:
        """Reproduce the same damaged dataset across benchmark runs."""
        self.assertEqual(
            typos.make_variants(CASES[:60], seed=1, per_case=10),
            typos.make_variants(CASES[:60], seed=1, per_case=10),
        )
        self.assertEqual(typos.make_variants(CASES, seed=1, per_case=10), TYPO_DEV)
        self.assertEqual(typos.make_variants(HOLDOUT, seed=2, per_case=10), TYPO_HOLDOUT)
        self.assertEqual(typos.make_id_typos(CASES, seed=3), ID_TYPOS)
        self.assertEqual(typos.make_scrambles(CASES), SCRAMBLE_DEV)
        self.assertNotEqual(
            typos.make_variants(CASES[:60], seed=1), typos.make_variants(CASES[:60], seed=7)
        )

    def test_every_damage_function_changes_input_or_skips(self) -> None:
        """Require each mutation to change its input or explicitly skip it."""
        words = sorted(
            {w for c in ALL for w in c.text.replace(",", " ").split()} | set(typos.MISSPELLINGS)
        )
        gaps = [", ", " , ", ". ", "; ", ",", "!", "", " ", ".", ", then ", "?!"]

        for seed in range(6):
            rng = random.Random(seed)

            for name, (fn, _) in typos.WORD_DAMAGES.items():
                for w in words:
                    got = fn(w, rng)
                    self.assertTrue(got is None or got != w, (name, w, got))

            for name, (punct_fn, _) in typos.PUNCT_DAMAGES.items():
                for g in gaps:
                    got = punct_fn(g, rng)
                    self.assertTrue(got is None or got != g, (name, g, got))

            for name, stray_fn in typos.STRAY_DAMAGES.items():
                for g in gaps:
                    self.assertNotEqual(stray_fn(g, rng), g, name)

            for name, id_fn in typos.ID_DAMAGES.items():
                for w in ("sh0040", "ORBIT", "NOVA", "sh0100", "anim", "v002", "PDF"):
                    got = id_fn(w, rng)
                    self.assertTrue(got is None or got != w, (name, w, got))

    def test_damaged_words_are_not_other_meaningful_words(self) -> None:
        """Avoid substituting meaningful words that alter the intended command."""
        self.assertTrue(typos.rejected("so", "do"))
        self.assertTrue(typos.rejected("go", "to"))
        self.assertFalse(typos.rejected("don't", "dont"))
        self.assertFalse(typos.rejected("open", "OPEN"))
        self.assertFalse(typos.rejected("play", "plsy"))

    def test_qwerty_map_is_symmetric(self) -> None:
        """Model neighboring keyboard keys consistently in both directions."""
        for a, near in typos.QWERTY.items():
            self.assertNotIn(a, near)

            for b in near:
                self.assertIn(a, typos.QWERTY[b], (a, b))

        self.assertIn("s", typos.QWERTY["a"])
        self.assertIn("a", typos.QWERTY["q"])
        self.assertIn("w", typos.QWERTY["s"])
        self.assertEqual(set("".join(typos.QWERTY)), set("qwertyuiopasdfghjklzxcvbnm"))


class SplitterInvariants(unittest.TestCase):
    """Every splitter returns answers of the right shape."""
    def test_every_splitter(self) -> None:
        """Run every eligible splitter and validate the shape of its answers."""
        splitters = harness.discover()
        self.assertTrue(splitters)

        for name, fn in splitters.items():
            if harness.measured_only(name):
                continue

            results = harness.run(fn, ALL + TYPO_DEV)

            for r in results:
                with self.subTest(splitter=name, case=r.case.id):
                    self.assertIsNone(r.error, "raised")
                    self.assertTrue(harness.valid_shape(r.got), "must be list[str] or None")
                    self.assertTrue(r.deterministic, "not deterministic")
                    self.assertTrue(harness.words_from_input(r), "word not from input")


if __name__ == "__main__":
    unittest.main()


class SimplificationGold(unittest.TestCase):
    """Gold for the simplification stage (see "Simplification contract" in README.md)."""

    dev_gold: dict[str, Simple]
    holdout_gold: dict[str, Simple]
    gold: dict[str, Simple]

    @classmethod
    def setUpClass(cls) -> None:
        """Load the dev and holdout gold."""
        # NOTE: held-out data is loaded only on request, so development runs never see it.
        from .simplify_gold_holdout import HOLDOUT_GOLD

        cls.dev_gold, cls.holdout_gold = GOLD, HOLDOUT_GOLD
        cls.gold = {**GOLD, **HOLDOUT_GOLD}

    @staticmethod
    def _expected(cases: list[Case]) -> set[str]:
        return {e for c in cases for e in (c.expected or [])}

    def test_keys_are_real_expected_intents_and_complete(self) -> None:
        """Require one simplification label for every expected intent."""
        dev, hold = self._expected(CASES), self._expected(HOLDOUT)
        self.assertEqual(set(self.dev_gold), dev)
        self.assertEqual(set(self.holdout_gold), hold - dev)
        self.assertFalse(set(self.dev_gold) & set(self.holdout_gold))

    def test_verb_not_empty_and_lowercase(self) -> None:
        """Require a usable lowercase verb in each simplification label."""
        for key, s in self.gold.items():
            with self.subTest(key):
                self.assertTrue(s.verb.strip())
                self.assertEqual(s.verb, s.verb.lower())

    def test_words_and_ids_come_from_the_intent(self) -> None:
        """Keep simplified words and identifiers grounded in the original intent."""
        for key, s in self.gold.items():
            allowed = set(harness.words(key))

            with self.subTest(key):
                for field in (s.verb, s.object, s.value):
                    for w in harness.words(field):
                        self.assertIn(w, allowed)

                for i in s.ids:
                    self.assertIn(i, key)
                    self.assertIn(i.strip('"'), s.object)

                if s.value:
                    self.assertNotEqual(s.object, "")

                self.assertEqual(s.object, " ".join(s.object.split()))

                # object keeps typed case only for identifiers
                for w in s.object.split():
                    if w.strip('"') not in {i.strip('"') for i in s.ids}:
                        self.assertEqual(w, w.lower())

    def test_verb_is_in_the_intent_order(self) -> None:
        """Preserve the order of action words during simplification."""
        for key, s in self.gold.items():
            toks = harness.words(key)

            with self.subTest(key):
                v = [w for w in harness.words(s.verb)]
                it = iter(toks)
                self.assertTrue(all(w in it for w in v))

    def test_carried_typo_gold_is_deterministic_and_well_formed(self) -> None:
        """Generate reproducible labels for misspelled requests."""
        self.assertGreaterEqual(len(SIMPLE_TYPO_DEV), 500)
        self.assertGreaterEqual(len(SIMPLE_TYPO_HOLDOUT), 250)
        self.assertEqual(carry_simple_gold(CASES, TYPO_DEV, 1, self.dev_gold), SIMPLE_TYPO_DEV)
        self.assertEqual(
            carry_simple_gold(HOLDOUT, TYPO_HOLDOUT, 2, self.gold), SIMPLE_TYPO_HOLDOUT
        )
        clean_verbs = {s.verb for s in self.gold.values()}

        for text, s in SIMPLE_TYPO_DEV + SIMPLE_TYPO_HOLDOUT:
            with self.subTest(text):
                self.assertIn(s.verb, clean_verbs)  # verb stays the clean canonical verb
                allowed = set(harness.words(text))

                for w in harness.words(s.object + " " + s.value):
                    self.assertIn(w, allowed)

                for i in s.ids:
                    self.assertIn(i, text)

    def test_every_carried_intent_is_a_variant_intent(self) -> None:
        """Associate each transferred label with an actual variant intent."""
        dev = {e for c in TYPO_DEV for e in (c.expected or [])}
        hold = {e for c in TYPO_HOLDOUT for e in (c.expected or [])}
        self.assertTrue({t for t, _ in SIMPLE_TYPO_DEV} <= dev)
        self.assertTrue({t for t, _ in SIMPLE_TYPO_HOLDOUT} <= hold)


class SimplifierScorer(unittest.TestCase):
    """The simplifier scorer works and scores fairly."""
    def test_first_word_runs_and_scores(self) -> None:
        """Exercise the first-word baseline through the scoring pipeline."""
        fns = sr.discover()
        self.assertIn("first_word", fns)
        r = sr.run_set(fns["first_word"], sr.load_sets()["clean-dev"])
        self.assertEqual(r["errors"], 0)
        self.assertEqual(r["kept"], 1.0)
        self.assertGreater(r["verb"], 0.5)
        self.assertLess(r["exact"], 0.5)

    def test_gold_scores_perfectly_against_itself(self) -> None:
        """Calibrate scoring by comparing reference answers with themselves."""
        sr.all_gold()

        for text, g in sr.load_sets()["clean-dev"] + sr.load_sets()["clean-holdout"]:
            self.assertTrue(sr.score_pair(text, g, g.as_dict())["exact"], text)

    def test_not_renamed(self) -> None:
        """Allow spelling repairs without crediting a change of action."""
        self.assertTrue(not_renamed("print", "print", "Print the shot list"))
        self.assertTrue(not_renamed("play", "play", "paly it"))
        self.assertFalse(not_renamed("read", "print", "Print the shot list"))
        self.assertFalse(not_renamed("read", "display", "Display the shot list"))
