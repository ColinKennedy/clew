"""Compile plain example comments into unambiguous, step-local alternatives.

No application words, regular expressions or UI dependencies. All evidence is
authored. Inferred phrases are never evidence for more substitutions.
"""

from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations


def words(text):
    return " ".join(text.casefold().split()).rstrip(".?!")


def examples(feature):
    """Read the existing convention. Historical '=> ...' annotations are optional."""
    step = None
    for line in feature.splitlines():
        tag, _, value = line.strip().partition(": ")
        if tag == "# step":
            step = value
        elif tag == "# example" and step:
            yield step, words(value.partition(" => ")[0])


@dataclass(frozen=True)
class Evidence:
    step: str
    first: str
    second: str
    source: str
    result: str


# A short leading verb, optionally with particles. Do not turn a difference in
# scope, negation or record selection into a difference in action wording.
PARTICLES = {"me", "up", "to", "into", "at", "on", "off", "over", "out", "back", "through"}
PROTECTED = set(
    [
        "a",
        "an",
        "the",
        "my",
        "our",
        "this",
        "that",
        "their",
        "its",
        "all",
        "each",
        "both",
        "any",
        "other",
        "new",
        "latest",
        "newest",
        "last",
        "first",
        "current",
        "selected",
        "previous",
        "next",
        "every",
        "only",
        "either",
        "also",
        "always",
        "no",
        "never",
        "not",
        "do",
        "dont",
        "stop",
        "cancel",
        "without",
        "except",
        "after",
        "before",
        "then",
        "and",
        "or",
        "if",
        "unless",
        "please",
        "now",
        "immediately",
        "temporarily",
    ]
)


def _beginning(tokens):
    return (
        1 <= len(tokens) <= 3
        and tokens[0].isalpha()
        and tokens[0] not in PROTECTED
        and all(token in PARTICLES for token in tokens[1:])
    )


def _pairs(left, right):
    a, b = left.split(), right.split()
    common = 0
    while common < min(len(a), len(b)) and a[-common - 1] == b[-common - 1]:
        common += 1
    if not common:
        return
    if common == 1 and not a[-1].startswith("<"):
        return
    p, q = a[:-common], b[:-common]
    if _beginning(p) and _beginning(q):
        yield " ".join(p), " ".join(q)
        yield " ".join(q), " ".join(p)


def unique(entries):
    buckets = defaultdict(set)
    for step, phrase in entries:
        buckets[phrase].add(step)
    return {p: next(iter(steps)) for p, steps in buckets.items() if len(steps) == 1}


def infer(entries, permitted):
    """Retain the original two lines and the third line used to make a new one."""
    groups = defaultdict(set)
    authored = {text for _, text in entries}
    distinct = unique(entries)
    for phrase, step in distinct.items():
        if step in permitted:
            groups[step].add(phrase)
    found = defaultdict(dict)
    for step, phrases in sorted(groups.items()):
        for left, right in combinations(sorted(phrases), 2):
            for old, new in _pairs(left, right):
                for source in sorted(phrases):
                    if not source.startswith(old + " "):
                        continue
                    tail = source[len(old) :]
                    if tail.split()[0] in PARTICLES:
                        continue
                    result = new + tail
                    if result not in authored:
                        evidence = Evidence(step, left, right, source, result)
                        found[result].setdefault(step, evidence)
    return [next(iter(items.values())) for items in found.values() if len(items) == 1]


def replace_beginning(phrase, replacement, beginnings):
    for old in beginnings:
        if phrase.startswith(old + " "):
            return replacement + phrase[len(old) :]
    return None


def pad_trim(text):
    """Conservative edge edits. Keep the original case and all interior characters."""
    prefix = (
        "if you have a moment",
        "when you get a chance",
        "when you get a sec",
        "when you have a moment",
        "real quick",
        "quick question",
        "hey there",
    )
    endings = (
        "when you get a sec",
        "when you get a second",
        "when you have a sec",
        "when you get a chance",
        "when you have a chance",
        "when you have a moment",
        "if you have a moment",
        "if you have time",
        "if you can",
        "real quick",
        "for me please",
        "please and thank you",
        "thanks",
        "thank you",
    )
    raw = text.strip().rstrip(".?!")
    for pre in prefix:
        if raw.lower().startswith((pre + " ", pre + ", ")):
            raw = raw[len(pre) :].lstrip(" ,")
            break
    for post in endings:
        if raw.lower().endswith(" " + post):
            return raw[: -len(post)].rstrip(" ,")
    return raw
