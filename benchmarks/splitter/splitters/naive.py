"""Deliberately naive splitter: split on ' and ', ' then ', commas and newlines."""
import re

_SEP = re.compile(r"\s+and\s+|\s+then\s+|,|\n", re.IGNORECASE)


def split(text: str) -> list[str] | None:
    """Split the text on the separator pattern."""
    parts = [p.strip() for p in _SEP.split(text)]
    parts = [p for p in parts if p]

    return parts or None
