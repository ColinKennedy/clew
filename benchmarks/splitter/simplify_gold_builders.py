"""The records and helper that simplify_gold.py and simplify_gold_holdout.py are written with."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypedDict


class Simplified(TypedDict):
    verb: str
    object: str
    value: str
    ids: list[str]


@dataclass(frozen=True)
class Simple:
    verb: str
    object: str = ""
    value: str = ""
    ids: tuple[str, ...] = ()

    def as_dict(self) -> Simplified:
        return {
            "verb": self.verb,
            "object": self.object,
            "value": self.value,
            "ids": list(self.ids),
        }


def add_simple(
    table: dict[str, Simple],
    key: str,
    verb: str,
    obj: str = "",
    value: str = "",
    ids: tuple[str, ...] | list[str] = (),
) -> None:
    if key in table:
        raise ValueError(f"Duplicate gold label for {key!r}.")

    table[key] = Simple(verb, obj, value, tuple(ids))
