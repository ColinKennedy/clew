"""Trivial simplifier: verb is the first word lowercased, object is the rest. Proves the scorer
works."""

from __future__ import annotations

from ..simplify_gold import Simplified


def simplify(intent: str) -> Simplified:  # colint: ignore[API-002]  # noqa: E501 - parsing the raw text is this function's job
    parts = intent.split()
    return {
        "verb": parts[0].lower() if parts else "",
        "object": " ".join(parts[1:]).lower(),
        "value": "",
        "ids": [],
    }
