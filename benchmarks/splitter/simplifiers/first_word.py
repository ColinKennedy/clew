"""Trivial simplifier: verb is the first word lowercased, object is the rest. Proves the scorer
works."""


def simplify(intent: str) -> dict:
    parts = intent.split()
    return {
        "verb": parts[0].lower() if parts else "",
        "object": " ".join(parts[1:]).lower(),
        "value": "",
        "ids": [],
    }
