"""Trivial simplifier: verb is the first word lowercased, object is the rest. Proves the scorer
works."""

from __future__ import annotations

from ..simplify_gold_builders import (
    Simplified,
)


def simplify(intent: str) -> Simplified:
    parts = intent.split()

    return {
        "verb": parts[0].lower() if parts else "",
        "object": " ".join(parts[1:]).lower(),
        "value": "",
        "ids": [],
    }
