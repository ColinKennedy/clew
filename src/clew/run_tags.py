"""Sort the optional tag attached to an evaluation batch."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date

__all__ = ["ordered_tags"]

_VERSION = re.compile(
    r"[vV]?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_NUMBER = re.compile(r"([0-9]+)")


def _parts(values: Iterable[str]) -> tuple[tuple[int, int | str], ...]:
    return tuple(
        (0, int(value)) if value.isascii() and value.isdecimal() else (1, value)
        for value in values
    )


def _sort_key(tag: str | None) -> tuple[object, ...]:
    if tag is None:  # noqa: API-006 - an empty string differs from None
        return (3,)
    if _DATE.fullmatch(tag):
        try:
            return (0, date.fromisoformat(tag))
        except ValueError:
            # NOTE: An impossible date such as 2026-02-30 is sorted like any other text tag.
            pass
    version = _VERSION.fullmatch(tag)
    if version is not None:
        major, minor, patch, prerelease = version.groups()
        identifiers = prerelease.split(".") if prerelease is not None else []
        if not any(
            part.isdecimal() and len(part) > 1 and part.startswith("0") for part in identifiers
        ):
            return (
                1, int(major), int(minor), int(patch), prerelease is None,
                _parts(identifiers), tag,
            )
    return (2, _parts(_NUMBER.split(tag.casefold())), tag)


def ordered_tags(tags: Iterable[str | None]) -> list[str | None]:
    """Return unique tags by date, SemVer precedence, natural text, then untagged."""
    return sorted(set(tags), key=_sort_key)
