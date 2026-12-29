"""Trivial simplifier that proves the scorer works.

The verb is the first word lowercased and the object is the rest.
"""

from __future__ import annotations

from ..simplify_gold_builders import (
    Simplified,
)


def simplify(intent: str) -> Simplified:
    """Split the intent into its first word and the rest."""
    parts = intent.split()

    return {
        "verb": parts[0].lower() if parts else "",
        "object": " ".join(parts[1:]).lower(),
        "value": "",
        "ids": [],
    }
