"""The record and helpers that step_gold.py and step_gold_holdout.py are written with."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .cases import Case, build

R: tuple[str, ...] = ()
Part = tuple[str, tuple[str, ...], str]
NearRow = (
    tuple[int, list[Part]]
    | tuple[int, list[Part], str]
    | tuple[int, list[Part], str, str]
    | tuple[int, list[Part], str, str, str]
)


@dataclass(frozen=True)
class StepGold:
    """The steps an intent may match; none means refuse."""
    accept: tuple[str, ...]
    note: str = ""

    @property
    def refuse(self) -> bool:
        """Whether the intent should match no step."""
        return not self.accept


def label(table: dict[str, StepGold], key: str, accept: tuple[str, ...], note: str = "") -> None:
    """Register one label, refusing a conflicting one."""
    new = StepGold(tuple(accept), note)

    if key in table:
        if table[key].accept != new.accept:
            raise ValueError(f"Conflicting labels for {key!r}.")

        return

    table[key] = new


# --------------------------------------------------------------------- near-miss builder
def r(intent: str, note: str) -> Part:
    """An intent no step carries out (REFUSE); the note says why."""
    return (intent, R, note)


def s(intent: str, steps: tuple[str, ...], note: str = "") -> Part:
    """An intent a step carries out."""
    return (intent, steps, note)


def _joined_rows(
    rows: Sequence[NearRow], table: dict[str, StepGold]
) -> list[tuple[int, str, list[str]]]:
    """Label each row's parts in `table` and join their intents into one text."""
    built: list[tuple[int, str, list[str]]] = []

    for row in rows:
        tier, parts = row[0], row[1]
        sep = row[2] if len(row) > 2 else " and then "
        pre = row[3] if len(row) > 3 else ""
        post = row[4] if len(row) > 4 else ""
        intents = [p[0] for p in parts]

        # wanna-split: ignore[WS208]  # two lines that register the row's labels
        for intent, steps, note in parts:
            label(table, intent, steps, note)

        built.append((tier, pre + sep.join(intents) + post, intents))

    return built


def build_near(prefix: str, table: dict[str, StepGold], rows: Sequence[NearRow]) -> list[Case]:
    """Join rows into labelled cases.

    Rows are (tier, parts[, sep[, pre[, post]]]). Text = pre + intents joined by sep + post; the
    expected split is the intents as typed. Labels are registered in `table`.
    """
    built = _joined_rows(rows, table)

    return build(prefix, built)
