"""Shared wording and token boundaries for literal and outcome matching."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator

from clew._quotes import BACKTICKS
from clew.model import Step

# Substitute a leading verb only in the presence of an entire matching example.
# A reading verb can never enable a write. Do not exchange nouns or modifiers.
OPEN = (
    "open",
    "go to",
    "take me to",
    "bring up",
    "pull up",
    "navigate to",
    "load",
    "load up",
    "jump to",
    "jump into",
    "dive into",
    "open up",
    "grab",
    "fetch",
)
READ = (
    "read",
    "display",
    "show",
    "show me",
    "check",
    "view",
    "let me see",
    "can i see",
    "tell me",
    "read me",
    "look at",
    "peek at",
    "scan",
    "inspect",
    "bring up",
    "pull up",
    "gimme",
    "fetch up",
)


PROTECTED = frozenset(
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
PREFIXES = (
    "please",
    "could you",
    "can you",
    "would you",
    "will you",
    "let's",
    "i'd like to",
    "i want to",
    "i want you to",
    "i need to",
    "if you have a moment",
    "when you get a chance",
    "when you get a sec",
    "when you have a moment",
    "real quick",
    "quick question",
    "hey there",
)
ENDINGS = (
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
    "thank you",
    "thanks",
    "please",
    "for me",
)
QUOTES = {'"': '"', "'": "'", "“": "”", "\u2018": "\u2019", "`": "`"}


RankSteps = Callable[[str], Collection[str]]


def normal(text: str) -> str:  # colint: ignore[API-002] - normalizing is this function's job
    words = text.strip().rstrip(".?!").split()

    return " ".join(word if slot(word) else word.casefold() for word in words)


def read_only(step: Step) -> bool:
    return bool(step.look and not step.action and not step.action_target and not step.user_input)


def tokens(text: str) -> list[str]:
    """Keep quoted text, including its original spaces and conjunctions, in one token."""
    tokens: list[str] = []
    i = 0

    while i < len(text):
        c = text[i]

        if c in "\r\n":
            if tokens and tokens[-1] != ";":
                tokens.append(";")

            i += 1
        elif c.isspace():
            i += 1
        elif c in QUOTES:
            if c == "`":
                if not (match := BACKTICKS.match(text, i)):
                    return []

                end = match.end()

                if text[end:end + 2].casefold() in ("'s", "\u2019s"):
                    end += 2
            else:
                end = text.find(QUOTES[c], i + 1) + 1

                if not end:
                    return []

            tokens.append(text[i:end])
            i = end

            if i < len(text) and not text[i].isspace() and text[i] not in ",.;?!":
                return []
        else:
            start = i

            while i < len(text) and not text[i].isspace():
                if text[i] in '"“”\u2018`':
                    return []

                i += 1

            tokens.append(text[start:i])

    return tokens


def _lowercase_without_end_punctuation(request: str) -> str:
    """So that " Never mind! " and "never mind" read the same."""
    return request.strip().rstrip(".!").casefold()


def withdrawn(request: str) -> bool:
    """A standalone stop or a final retraction, outside quoted data.

    A verb with an object can be an app command. An earlier retraction
    followed by new words may be a correction. Leave both for matching.
    """
    text = _lowercase_without_end_punctuation(request)

    if text in {"cancel", "stop"}:
        return True

    if not text.endswith(("mind", "that", "stop", "cancel")):
        return False

    words = tokens(text)
    # Keep punctuation inside literal values. A final "then never mind"
    # can follow a quoted value, even after the normal clause limit.
    tail: list[str] = []

    for word in reversed(words):
        if word.endswith((",", ".", ";", "!", "?")) or word == "then":
            if tail in (["stop"], ["cancel"]) and (
                word.endswith((".", ";", "!", "?")) or word == "actually,"
            ):
                return True

            break

        tail.append(word)

        if len(tail) > 5:
            return False

    clause = " ".join(reversed(tail)).replace("\u2019", "'")

    return clause in {"actually stop", "actually cancel"} or clause.removeprefix("actually ") in {
        "never mind", "never mind that", "cancel that", "don't do that", "do not do that",
    }


def literals(words: list[str]) -> tuple[str, ...]:
    """Approximate wording may never introduce, drop, or correct a typed identifier."""
    return tuple(
        w.casefold() for w in words
        if any(c.isdigit() for c in w) or "_" in w or (len(w) > 1 and w.isupper())
    )


def trim(tokens: list[str], phrases: tuple[str, ...], *, start: bool) -> list[str]:
    for phrase in phrases:
        size = len(phrase.split())

        if len(tokens) <= size:
            continue

        edge = tokens[:size] if start else tokens[-size:]

        if " ".join(edge).casefold().rstrip(",") == phrase:
            if start:
                return tokens[size:]

            if (
                len(tokens) > size + 1 and tokens[-size - 1] == ","
                and tokens[-size - 2].startswith("`")
            ):
                return tokens[:-size - 1]

            return [*tokens[: -size - 1], tokens[-size - 1].rstrip(",")]

    return tokens


def slot(token: str) -> str | None:
    return token[1:-1] if token.startswith("<") and token.endswith(">") else None


def instructions(step: Step) -> Iterator[str]:
    """Read only the explicit action or look target. Tips and titles are not commands."""
    if read_only(step):
        target = normal(step.look or "").removeprefix("the user looks at ")

        if target:
            for verb in READ:
                yield f"{verb} {target}"

        return

    action = normal(step.action or "").removeprefix("the user ")
    verb, _, tail = action.partition(" ")

    if not tail:
        return

    # Convert only an evidenced verb, never stem arbitrary request words.
    heads = {p.casefold().split()[0] for p in step.phrases if p.strip()} or set(OPEN + READ)

    if verb.endswith("s") and verb[:-1] in (heads | {"click", "select", "pick", "choose"}):
        verb = verb[:-1]

    tail = " ".join(t[1:-1] if t.startswith('"') and t.endswith('"') else t for t in tail.split())

    if verb in heads:
        yield f"{verb} {tail}"

    if verb not in {"click", "pick", "select", "choose", "open"}:
        return

    if len(step.results_in) != 1:
        return

    result = next(iter(step.results_in))

    if result.name != "selected" or len(result.args) != 1:
        return

    kind, value = result.args[0]

    if value != f"<{kind}>" or value not in tail.split():
        return

    # A selection needs an explicit noun or the entire authored location.
    # Do not turn an unqualified name into an action.
    target = f"{kind} {value}"

    if tail != target and not tail.startswith((target + " in ", value + " in ")):
        return

    for head in ("click", "click on", "choose", "select", "pick", "go to", "grab"):
        yield f"{head} {tail}"

        if tail.startswith(target + " in "):
            yield f"{head} {target}"
