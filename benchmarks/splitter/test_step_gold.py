"""Check the step gold labels and near-miss cases."""

from __future__ import annotations

import os
import unittest
from pathlib import Path

from benchmarks.host_fixture import HOST_ROOT

from clew.loader import load_library

from . import harness
from .cases import CASES
from .cases_holdout import HOLDOUT
from .step_gold import GOLD, NEAR_MISS
from .step_gold_holdout import GOLD as HOLDOUT_GOLD
from .step_gold_holdout import NEAR_MISS_HOLDOUT

ALL_GOLD = {**GOLD, **HOLDOUT_GOLD}
NEAR = NEAR_MISS + NEAR_MISS_HOLDOUT


class StepGoldLabels(unittest.TestCase):
    """Every intent has a valid label."""
    def test_every_expected_intent_is_labelled(self) -> None:
        """Require a step or refusal label for every expected intent."""
        for c in CASES + NEAR_MISS:
            for intent in c.expected or []:
                with self.subTest(c.id, intent=intent):
                    self.assertIn(intent, GOLD)

        for c in HOLDOUT + NEAR_MISS_HOLDOUT:
            for intent in c.expected or []:
                with self.subTest(c.id, intent=intent):
                    self.assertIn(intent, ALL_GOLD)

    def test_no_label_for_unused_intent(self) -> None:
        """Reject stale labels for intents no longer used."""
        used = {i for c in CASES + HOLDOUT + NEAR for i in c.expected or []}

        for key in ALL_GOLD:
            with self.subTest(key):
                self.assertIn(key, used)

    def test_holdout_gold_does_not_repeat_dev_gold(self) -> None:
        """Keep development and evaluation intents disjoint."""
        self.assertFalse(set(GOLD) & set(HOLDOUT_GOLD))

    def test_accepted_steps_exist(self) -> None:
        """Resolve each accepted step ID against the current library."""
        path = _library_path()

        if not path.is_dir():
            self.skipTest(f"scenario library not found at {path}")

        ids = _step_ids()

        for key, gold in ALL_GOLD.items():
            for step in gold.accept:
                with self.subTest(key, step=step):
                    self.assertIn(step, ids)
                    self.assertEqual(len(set(gold.accept)), len(gold.accept))

    def test_every_refuse_has_a_note(self) -> None:
        """Require an explanation for each expected refusal."""
        for key, gold in ALL_GOLD.items():
            if not gold.accept:
                with self.subTest(key):
                    self.assertTrue(gold.note.strip())


class NearMissCases(unittest.TestCase):
    """The near-miss case sets are well formed."""
    def test_sizes(self) -> None:
        """Preserve the intended development and holdout sample sizes."""
        self.assertEqual(len(NEAR_MISS), 80)
        self.assertEqual(len(NEAR_MISS_HOLDOUT), 40)

    def test_ids_unique_and_do_not_clash(self) -> None:
        """Prevent near-miss IDs from colliding with other benchmark cases."""
        ids = [c.id for c in NEAR]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertFalse(set(ids) & {c.id for c in CASES + HOLDOUT})
        self.assertTrue(all(c.id.startswith("n0_") or c.id.startswith("n1_") for c in NEAR_MISS))
        self.assertTrue(
            all(c.id.startswith("nh0_") or c.id.startswith("nh1_") for c in NEAR_MISS_HOLDOUT)
        )

    def test_tiers_and_splits_follow_contract(self) -> None:
        """Validate difficulty tiers and expected splits for near misses."""
        for c in NEAR:
            with self.subTest(c.id):
                assert c.expected is not None
                self.assertIn(c.tier, (0, 1))

                if c.tier == 0:
                    self.assertEqual(len(c.expected), 1)

                if c.tier == 1:
                    self.assertGreaterEqual(len(c.expected), 2)

                allowed = set(harness.words(c.text))
                pos = 0

                for intent in c.expected:
                    self.assertTrue(intent.strip())
                    self.assertTrue(set(harness.words(intent)) <= allowed)
                    at = c.text.find(intent, pos)
                    self.assertGreaterEqual(at, 0, "intents appear in order in the text")
                    pos = at + len(intent)

    def test_near_miss_mix(self) -> None:
        """Keep enough mixed and unsupported requests to test refusal behavior."""
        refuse = [i for c in NEAR for i in (c.expected or []) if not ALL_GOLD[i].accept]
        self.assertGreater(len(refuse), 100)
        mixed = [
            c for c in NEAR if len({bool(ALL_GOLD[i].accept) for i in (c.expected or [])}) == 2
        ]
        self.assertGreaterEqual(len(mixed), 30)


def _library_path() -> Path:
    env = os.environ.get("CLEW_HOST_SCENARIOS")

    if env:
        return Path(env)

    return HOST_ROOT / "scenarios"


def _step_ids() -> set[str]:
    lib = load_library(str(_library_path()))

    return {f"{key}/{step.id}" for key, sc in lib.items() for step in sc.steps}


if __name__ == "__main__":
    unittest.main()
