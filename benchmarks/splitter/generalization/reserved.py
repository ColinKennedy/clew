"""Recover earlier machine rewrites, without seeing their source labels or scores.

The study froze its candidate before printing the requests. See the separate
labels file for the human-readable answer key. No model runs as part of this.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator


import json
from pathlib import Path

from ..e2e.pipeline import EvalCase, load_set
from .fixtures import reference_cases

HERE = Path(__file__).parent
CACHE = HERE.parent / "baseline_cache" / "gemma4_e4b.json"


def normalized(text: str) -> str:
    """Casefold, collapse spaces and strip end punctuation."""
    return " ".join(text.casefold().split()).strip(".!?")


def phrases() -> list[str]:
    """Return the cached rewrites not found in any earlier request set."""
    cache = json.loads(CACHE.read_text(encoding="utf-8"))["rows"]
    known = {normalized(f.case.request) for f in reference_cases()}

    for name in (
        "dev",
        "near-miss",
        "paraphrase",
        "holdout",
        "paraphrase-holdout",
        "near-miss-holdout",
    ):
        known.update(normalized(c.text) for c in load_set(name))

    known.update(normalized(k) for k in cache)
    result: list[str] = []

    for row in cache.values():
        for text in row["intents"] or []:
            key = normalized(text)

            if key not in known:
                known.add(key)
                result.append(text)

    return result


def cases() -> Iterator[EvalCase]:
    """Yield the reserved rewrites with their accepted steps from `reserved.tsv`."""
    labels = (HERE / "reserved.tsv").read_text(encoding="utf-8").splitlines()

    for i, (text, line) in enumerate(zip(phrases(), labels, strict=True), 1):
        number, answer, original = line.split("\t", 2)

        if not (int(number) == i and text == original):
            raise ValueError(f"reserved.tsv does not match the phrase list at line {i}.")

        allowed = tuple(
            tuple(group.split("|")) if group != "stop" else () for group in answer.split()
        )

        if not allowed:
            raise ValueError(f"reserved.tsv line {i} has no allowed answers.")

        yield EvalCase(f"rewrite-{i:03}", text, (), allowed)


if __name__ == "__main__":
    for i, text in enumerate(phrases(), 1):
        print(i, text)
