# Do not read this file while building a splitter.
"""Typo and noise sets generated at import from the clean cases (see typos.py).

TYPO_DEV       from CASES, seed 1, ~10 variants per case: light/medium/heavy/punct.
TYPO_HOLDOUT   from HOLDOUT, seed 2, same mix.
ID_TYPOS       from CASES, seed 3: one identifier typo per case (sh040, ORBTI); scored separately.
SCRAMBLE_DEV, SCRAMBLE_HOLDOUT   pig-latin and flat whole-sentence stress; scored separately.

Ids are `<orig id>~<level>~<n>`; use `level_of(case.id)` to get the level.
"""

from __future__ import annotations

from .cases import CASES
from .cases_holdout import HOLDOUT
from .typos import level_of, make_id_typos, make_scrambles, make_variants

TYPO_DEV = make_variants(CASES, seed=1, per_case=10)
TYPO_HOLDOUT = make_variants(HOLDOUT, seed=2, per_case=10)
ID_TYPOS = make_id_typos(CASES, seed=3)
SCRAMBLE_DEV = make_scrambles(CASES)
SCRAMBLE_HOLDOUT = make_scrambles(HOLDOUT)

__all__ = ["ID_TYPOS", "SCRAMBLE_DEV", "SCRAMBLE_HOLDOUT", "TYPO_DEV", "TYPO_HOLDOUT", "level_of"]
