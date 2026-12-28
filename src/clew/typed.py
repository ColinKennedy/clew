"""Keeps the names a person typed when a plan comes from ranked search.

Ranked search matches words, so a step written for one record can match a request about another.
A *name* here is a token with letters and digits (``sh0060``, ``v003``), or an all-capitals code
(``ORBIT``) used as its kind ("the ORBIT project", "from ORBIT"). Names are compared with others
of the same form, so ``sh0060`` rules out a step written for ``sh0040`` but not one for ``v003``.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence

from clew._quotes import BACKTICKS
from clew.binding import step_texts
from clew.model import Step

__all__ = ["contradicts", "fixed_names", "typed_names"]

_NAME = re.compile(r"[^\W_]+(?:[_.-][^\W_]+)*")
_PART = re.compile(r"[^\W_]+")
_SLOT = re.compile(r"<[^<>]*>")
# A quoted message may mention another record.
_QUOTED = re.compile(
    BACKTICKS.pattern + r"""|"[^"]*"|“[^”]*”|\u2018[^\u2019]*\u2019|(?<!\w)'[^']*'(?!\w)"""
)


def _form(name: str) -> str | None:
    """``sh0060`` -> ``sh0``. None for ordinary words and plain numbers."""
    if any(c.isdigit() for c in name) and any(c.isalpha() for c in name):
        return re.sub(r"\d+", "0", name).casefold()

    return None


def _is_code(name: str) -> bool:
    return len(name) > 1 and name.isalpha() and name.isupper()


def _outside_messages(text: str, kind: str) -> str:
    """Keep named records and alternatives, excluding quoted message contents."""
    last_record: int | None = None

    def replacement(match: re.Match[str]) -> str:
        nonlocal last_record
        value = match["content"] if match["fence"] else match[0][1:-1]

        if not _NAME.fullmatch(value):
            return " "

        before = text[:match.start()]

        if kind and re.search(rf"\b{re.escape(kind)}\s+$", before, re.I):
            last_record = match.end()

            return value

        # In "album ROCK or `JAZZ`" the second code inherits the first kind.
        alternative = r"\s*(?:,|\bor\b|\band\b)\s*"

        if (
            last_record is not None and re.fullmatch(alternative, before[last_record:], re.I)
        ) or (
            kind and re.search(
                rf"\b{re.escape(kind)}\s+{_NAME.pattern}{alternative}$", before, re.I
            )
        ):
            last_record = match.end()

            return f"{kind} {value}"

        if match["fence"] and (
            (kind and re.match(rf"\s+{re.escape(kind)}\b", text[match.end():], re.I))
            or re.search(
                r"\b(?:open|select|choose|pick|read|show|view|play|inspect|from|for|of)\s+$",
                before, re.I,
            )
        ):
            last_record = match.end()

            return value

        return " "

    return _QUOTED.sub(replacement, text)


# wanna-split: ignore[WS201] # this is already the helper for one text
def _names_in(text: str, form: str | None, kind: str) -> list[str]:
    """Find the names shaped like ``form``, or else capital codes written next to ``kind``."""
    text = _outside_messages(text, kind)

    if form is not None:  # colint: ignore[API-006] - "" is not None
        found = [n for n in _NAME.findall(text) if _form(n) == form]
    else:
        word = re.escape(kind)
        code = r"([A-Z]{2,})\b"
        near = rf"\b{word}\s+{code}|\b{code}\s+{word}\b|\bfrom\s+{code}"
        found = [a or b or c for a, b, c in re.findall(near, text)]

    return found


def typed_names(intents: Sequence[str], sample: str, kind: str) -> tuple[str, ...]:
    """The names like ``sample`` in the latest of ``intents`` that has one.

    ``kind`` is what the name identifies, such as ``project``. Several names mean the text does
    not say which one to use.
    """
    form = _form(sample)

    if form is None and not _is_code(sample):
        return ()

    for text in reversed(intents):
        found = _names_in(text, form, kind)

        if found:
            return tuple(dict.fromkeys(found))

    return ()


def contradicts(name: str, kind: str, before: Sequence[str], after: Sequence[str] = ()) -> bool:
    """Would using ``name`` go against what the user typed?

    ``before`` are the intents up to this point. If only a later one names such a record, it is
    too early to use any.
    """
    parts = [name] if _is_code(name) else _PART.findall(name)

    for part in parts:
        typed = _parts_like(before, part, kind) or _parts_like(after, part, kind)

        if typed and typed != {part.casefold()}:
            return True

    return False


def _parts_like(intents: Sequence[str], part: str, kind: str) -> set[str]:
    form = _form(part)

    if form is None:
        return {n.casefold() for n in typed_names(intents, part, kind)}

    for text in reversed(intents):
        words = _PART.findall(_outside_messages(text, kind))
        found = {p.casefold() for p in words if _form(p) == form}

        if found:
            return found

    return set()


def fixed_names(step: Step) -> Iterator[tuple[str, str]]:
    """``(name, kind)`` for every record the step was written for. Slots are not fixed."""
    for fact in (*step.requires, *step.results_in):
        for kind, value in fact.args:
            if not _SLOT.search(value) and (_form(value) or _is_code(value)):
                yield value, kind

    for text in step_texts(step):
        for part in _PART.findall(_SLOT.sub(" ", text)):
            if _form(part):
                yield part, ""
